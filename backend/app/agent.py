"""The agent: plan -> explore (read-only) -> propose -> explicit approval -> execute.

Hard rules enforced here (not by the LLM):
  * `execute` tools never run unless an approval row with status "approved" exists for the
    active plan and the step + args are exactly the ones the user saw in the summary.
  * Every step and every tool call is written to the audit log.
  * Pause/resume is honoured between steps.
"""
import json
import re
import threading

from . import db, llm, tools  # noqa: F401  (tools import registers them)
from .config import settings
from .security import PolicyError
from .tools import registry

NOTES_TOKEN = "@notes_markdown"
_mu = threading.RLock()
_running: set[str] = set()


class PlanError(Exception):
    pass


class StateError(Exception):
    pass


# ---------------------------------------------------------------- plan
GEO_WORDS = ("خريطة", "موقع", "مكان", "مطعم", "مطاعم", "فرع", "حي ", "مدينة", "قريب", "map", "where", "location", "near")
WRITE_WORDS = ("اكتب", "احفظ", "ملف", "تقرير", "write", "save", "report")


def mock_plan(request: str) -> dict:
    steps = [{"title": "البحث في الويب عن الموضوع", "tool": "web_search", "args": {"query": request}, "depends_on": []},
             {"title": "قراءة أول نتيجة وتسجيل ما فيها", "tool": "read_page", "args": {}, "depends_on": [1]}]
    if any(w in request.lower() for w in GEO_WORDS):
        steps.append({"title": "تحديد الموقع على الخريطة", "tool": "geo_lookup", "args": {"query": request}, "depends_on": []})
    steps.append({"title": "حفظ تقرير الملاحظات كملف", "tool": "write_file",
                  "args": {"path": "report.md", "content": NOTES_TOKEN}, "depends_on": list(range(1, len(steps) + 1))})
    return {"title": request[:60], "steps": steps}


PLAN_SYSTEM = """أنت وكيل تخطيط. أعد JSON فقط بهذا الشكل:
{{"title": "...", "steps": [{{"title": "...", "description": "...", "tool": "<اسم أداة>", "args": {{...}}, "depends_on": [<أرقام خطوات سابقة>]}}]}}
الأدوات المتاحة (استخدم هذه الأسماء فقط):
{tools}
قواعد: خطوات الاستكشاف (mode=read) تأتي أولا. أي خطوة mode=execute تغيّر شيئا ولن تنفذ إلا بعد موافقة المستخدم.
خطوات الأرقام تبدأ من 1 بالترتيب. استخدم قيمة "@notes_markdown" في content لملف يحتوي كل الملاحظات.
اكتب العناوين بالعربية."""


def _tool_catalog() -> str:
    return "\n".join(f"- {t.name} (mode={t.mode}): {t.description} params={json.dumps(t.parameters['properties'], ensure_ascii=False)}"
                     for t in registry.REGISTRY.values())


def normalize_steps(raw: list, previous: list | None = None) -> list[dict]:
    if not isinstance(raw, list) or not raw:
        raise PlanError("الخطة فارغة")
    if len(raw) > 30:
        raise PlanError("الخطة طويلة جدا (الحد 30 خطوة)")
    prev = {s["id"]: s for s in (previous or [])}
    steps = []
    for i, s in enumerate(raw, start=1):
        if not isinstance(s, dict):
            raise PlanError(f"الخطوة {i} غير صالحة")
        name = s.get("tool")
        if name not in registry.REGISTRY:
            raise PlanError(f"الخطوة {i}: أداة غير معروفة «{name}»")
        t = registry.REGISTRY[name]
        args = s.get("args") or {}
        if not isinstance(args, dict):
            raise PlanError(f"الخطوة {i}: args يجب أن تكون كائنا")
        deps = [int(d) for d in (s.get("depends_on") or [])]
        for d in deps:
            if d < 1 or d > len(raw) or d == i:
                raise PlanError(f"الخطوة {i}: اعتماد غير صالح على {d}")
        step = {"id": i, "title": str(s.get("title") or name)[:200], "description": str(s.get("description") or "")[:1000],
                "kind": "explore" if t.mode == "read" else "execute", "tool": name, "args": args,
                "depends_on": deps, "status": "pending"}
        p = prev.get(i)
        if p and p["status"] == "done" and p["kind"] == "explore" and p["tool"] == name and p["args"] == args:
            step["status"] = "done"
        steps.append(step)
    _check_acyclic(steps)
    return steps


def _check_acyclic(steps):
    deps = {s["id"]: s["depends_on"] for s in steps}
    state = {}

    def visit(n):
        if state.get(n) == 1:
            raise PlanError("يوجد اعتماد دائري في الخطة")
        if state.get(n) == 2:
            return
        state[n] = 1
        for d in deps[n]:
            visit(d)
        state[n] = 2
    for n in deps:
        visit(n)


def generate_plan(sid: str, feedback: str | None = None) -> dict:
    session = db.get_session(sid)
    db.audit(sid, "plan_generation_started", provider=settings.llm_provider, feedback=feedback)
    if settings.llm_provider == "mock":
        data = mock_plan(session["request"])
    else:
        msgs = [{"role": "system", "content": PLAN_SYSTEM.format(tools=_tool_catalog())},
                {"role": "user", "content": session["request"]}]
        old = db.active_plan(sid)
        if feedback and old:
            msgs.append({"role": "assistant", "content": json.dumps({"title": old["title"], "steps": old["steps"]}, ensure_ascii=False)})
            msgs.append({"role": "user", "content": "عدّل الخطة حسب هذه الملاحظة: " + feedback})
        data = None
        last_err = None
        for attempt in range(2):
            try:
                kw = {"model": session.get("model")} if session.get("model") else {}
                data = llm.extract_json(llm.chat(msgs, json_mode=True, **kw)["content"])
                normalize_steps(data.get("steps"))
                break
            except llm.LLMError as e:  # network, rate limit, bad JSON: do not hammer the provider
                last_err = e
                data = None
                break
            except (PlanError, AttributeError) as e:
                last_err = e
                data = None
                msgs.append({"role": "user", "content": f"الرد السابق غير صالح ({e}). أعد JSON صالحا فقط."})
        if data is None:
            # fall back to the built-in template plan so the user is never stuck
            db.audit(sid, "llm_fallback", error=str(last_err))
            data = mock_plan(session["request"])
            data["title"] = "(خطة احتياطية: النموذج غير متاح) " + data["title"]
    steps = normalize_steps(data["steps"])
    plan = db.add_plan(sid, data.get("title") or session["request"][:60], steps)
    db.audit(sid, "plan_generated", plan_id=plan["id"], version=plan["version"], steps=len(steps))
    return plan


# ---------------------------------------------------------------- helpers
def notes_markdown(sid: str) -> str:
    s = db.get_session(sid)
    out = [f"# {s['request']}", ""]
    for n in db.list_notes(sid):
        out.append(f"## {n['title']}")
        if n["content"]:
            out.append(n["content"])
        if n["source"]:
            out.append(f"المصدر: {n['source']}")
        out.append("")
    return "\n".join(out)


def _resolve_args(sid: str, step: dict) -> dict:
    args = dict(step["args"])
    if step["tool"] == "read_page" and not args.get("url"):
        for n in reversed(db.list_notes(sid)):
            if n["kind"] == "search" and isinstance(n["output"], dict) and n["output"].get("results"):
                args["url"] = n["output"]["results"][0]["url"]
                break
        else:
            raise ValueError("لا توجد نتائج بحث لقراءة أول رابط")
    return args


def _alt_urls(sid: str, tried: str, limit: int = 3) -> list[str]:
    for n in reversed(db.list_notes(sid)):
        if n["kind"] == "search" and isinstance(n["output"], dict):
            return [r["url"] for r in n["output"].get("results", []) if r["url"] != tried][:limit]
    return []


def _freeze_args(sid: str, step: dict) -> dict:
    args = dict(step["args"])
    for k, v in args.items():
        if v == NOTES_TOKEN:
            args[k] = notes_markdown(sid)
    return args


NOTE_KIND = {"web_search": "search", "read_page": "page", "analyze_document": "document", "geo_lookup": "place"}


def _record_note(sid, step, result, args):
    kind = NOTE_KIND.get(step["tool"], "result")
    content = result.get("summary", "")
    output = result
    if step["tool"] == "web_search":
        content = "\n".join(f"- {r['title']}: {r['url']}" for r in result.get("results", []))
    elif step["tool"] == "read_page":
        content = result.get("text", "")[:1500]
    elif step["tool"] == "analyze_document":
        content = result.get("summary", "") + "\n" + result.get("excerpt", "")[:800]
    lat = result.get("lat")
    lon = result.get("lon")
    return db.add_note(sid, kind, f"{step['id']}. {step['title']}", content, result.get("source"),
                       output, lat, lon, step["id"])


def _call_tool(sid, step, args):
    t = registry.get(step["tool"])
    db.audit(sid, "tool_call", step["tool"], step_id=step["id"], mode=t.mode, args=args)
    try:
        result = t.func(args)
    except Exception as e:  # noqa: BLE001 - every failure must be recorded
        db.audit(sid, "tool_error", step["tool"], step_id=step["id"], error=str(e))
        raise
    db.audit(sid, "tool_result", step["tool"], step_id=step["id"], summary=str(result.get("summary", ""))[:500])
    return result


def _save_steps(plan, steps):
    db.save_plan_steps(plan["id"], steps)
    plan["steps"] = steps


# ---------------------------------------------------------------- run control
def start_phase(sid: str):
    """Run (or continue) the session's current phase in the background (or inline when RUN_SYNC)."""
    with _mu:
        if sid in _running:
            return
        _running.add(sid)
    if settings.run_sync:
        _run_phase(sid)
    else:
        threading.Thread(target=_run_phase, args=(sid,), daemon=True).start()


def _run_phase(sid: str):
    try:
        while True:
            with _mu:
                s = db.get_session(sid)
                if s["paused"]:
                    db.update_session(sid, status="paused")
                    db.audit(sid, "paused", phase=s["phase"])
                    _running.discard(sid)
                    return
            if s["phase"] == "explore":
                if not _explore_step(sid):
                    if not _finish_explore(sid):  # True when auto-execute continued into the execute phase
                        break
            elif s["phase"] == "execute":
                if not _execute_step(sid):
                    _finish_execute(sid)
                    break
            else:
                break
    except Exception as e:  # noqa: BLE001
        db.update_session(sid, status="failed", error=str(e))
        db.audit(sid, "session_failed", error=str(e))
    finally:
        with _mu:
            _running.discard(sid)


def _next_step(plan, kind):
    by_id = {s["id"]: s for s in plan["steps"]}
    for s in plan["steps"]:
        if s["kind"] != kind or s["status"] != "pending":
            continue
        dep_status = [by_id[d]["status"] for d in s["depends_on"] if by_id[d]["kind"] == kind]
        if any(x in ("error", "skipped") for x in dep_status):
            s["status"] = "skipped"
            _save_steps(plan, plan["steps"])
            db.audit(plan["session_id"], "step_skipped", step_id=s["id"], reason="اعتماد فشل")
            return _next_step(plan, kind)
        if all(x == "done" for x in dep_status):
            return s
    return None


def _explore_step(sid) -> bool:
    plan = db.active_plan(sid)
    step = _next_step(plan, "explore")
    if not step:
        return False
    db.audit(sid, "step_started", step_id=step["id"], title=step["title"])
    try:
        args = _resolve_args(sid, step)
        try:
            result = _call_tool(sid, step, args)
        except Exception:  # noqa: BLE001 - when the URL was auto-picked, try the next search results
            if step["args"].get("url") or step["tool"] != "read_page":
                raise
            result = None
            for alt in _alt_urls(sid, args["url"]):
                try:
                    args = {**args, "url": alt}
                    result = _call_tool(sid, step, args)
                    break
                except Exception:  # noqa: BLE001
                    continue
            if result is None:
                raise
        _record_note(sid, step, result, args)
        step["status"] = "done"
    except Exception as e:  # noqa: BLE001
        step["status"] = "error"
        step["error"] = str(e)
        db.add_note(sid, "error", f"{step['id']}. {step['title']} (فشلت)", str(e), None, None, step_id=step["id"])
    _save_steps(plan, plan["steps"])
    db.audit(sid, "step_finished", step_id=step["id"], status=step["status"])
    return True


def _finish_explore(sid) -> bool:
    """Wrap up exploration. Returns True when auto-execute approved and moved the run into the
    execute phase (the caller continues the loop), False when it is awaiting approval or done."""
    plan = db.active_plan(sid)
    actions = []
    for s in plan["steps"]:
        if s["kind"] == "execute" and s["status"] == "pending":
            actions.append({"step_id": s["id"], "title": s["title"], "tool": s["tool"], "args": _freeze_args(sid, s)})
    if not actions:
        db.update_session(sid, status="done", phase="done")
        db.audit(sid, "session_done", note="لا توجد خطوات تنفيذية")
        return False
    summary = build_summary(actions)
    ap = db.add_approval(sid, plan["id"], summary, actions)
    if db.get_session(sid).get("auto_execute"):
        # Auto-execute: the user opted in for this session; server limits (single folder,
        # allowed commands, no real email) still apply to every action.
        db.set_approval_status(ap["id"], "approved")
        db.update_session(sid, status="executing", phase="execute")
        db.audit(sid, "auto_execute_approval", approval_id=ap["id"], actions=[a["step_id"] for a in actions])
        return True
    db.update_session(sid, status="awaiting_approval", phase="approval")
    db.audit(sid, "approval_requested", approval_id=ap["id"], actions=[a["step_id"] for a in actions])
    return False


def build_summary(actions: list[dict]) -> str:
    lines = ["سأنفّذ الخطوات التالية فقط إذا وافقت:"]
    for i, a in enumerate(actions, 1):
        d = {k: (v if len(str(v)) < 200 else str(v)[:200] + "…") for k, v in a["args"].items()}
        lines.append(f"{i}. {a['title']} — الأداة: {a['tool']} — المعطيات: {json.dumps(d, ensure_ascii=False)}")
    return "\n".join(lines)


def _execute_step(sid) -> bool:
    ap = db.one("SELECT * FROM approvals WHERE session_id=? AND status='approved' ORDER BY decided_at DESC LIMIT 1", (sid,))
    plan = db.active_plan(sid)
    if not ap or ap["plan_id"] != plan["id"]:
        raise StateError("لا توجد موافقة سارية على هذه الخطة")
    step = _next_step(plan, "execute")
    if not step:
        return False
    action = next((a for a in ap["actions"] if a["step_id"] == step["id"]), None)
    if action is None or action["tool"] != step["tool"]:
        step["status"] = "skipped"
        _save_steps(plan, plan["steps"])
        db.audit(sid, "execution_blocked", step["tool"], step_id=step["id"], reason="الخطوة غير موجودة في ما وافق عليه المستخدم")
        return True
    db.audit(sid, "step_started", step_id=step["id"], title=step["title"], approval_id=ap["id"])
    try:
        result = _call_tool(sid, step, action["args"])  # the args the user approved, frozen
        db.add_note(sid, "result", f"{step['id']}. {step['title']} (نُفّذت)", result.get("summary", ""), result.get("path"),
                    result, step_id=step["id"])
        step["status"] = "done"
    except (PolicyError, Exception) as e:  # noqa: BLE001
        step["status"] = "error"
        step["error"] = str(e)
        db.add_note(sid, "error", f"{step['id']}. {step['title']} (فشلت)", str(e), None, None, step_id=step["id"])
    _save_steps(plan, plan["steps"])
    db.audit(sid, "step_finished", step_id=step["id"], status=step["status"])
    return True


def _finish_execute(sid):
    plan = db.active_plan(sid)
    failed = [s for s in plan["steps"] if s["status"] in ("error", "skipped")]
    db.update_session(sid, status="done", phase="done", error=None)
    db.audit(sid, "session_done", failed=[s["id"] for s in failed])


# ---------------------------------------------------------------- public actions
def create(request: str, model: str | None = None, auto_execute: bool = False) -> dict:
    request = request.strip()
    if not request:
        raise StateError("الطلب فارغ")
    resolved = llm.resolve_model(model)  # raises an Arabic LLMError for an unknown model
    s = db.create_session(request, resolved, auto_execute)
    db.audit(s["id"], "session_created", request=request, model=resolved, auto_execute=bool(auto_execute))
    try:
        generate_plan(s["id"])
    except Exception as e:  # noqa: BLE001
        db.update_session(s["id"], status="failed", error=str(e))
        db.audit(s["id"], "session_failed", error=str(e))
        return db.get_session(s["id"])
    db.update_session(s["id"], status="plan_ready", phase="plan")
    if settings.auto_explore:
        begin_explore(s["id"])
    return db.get_session(s["id"])


EDITABLE = ("plan_ready", "awaiting_approval", "rejected", "failed", "done")


def begin_explore(sid: str):
    s = db.get_session(sid)
    if s["status"] not in ("plan_ready",):
        raise StateError("لا يمكن بدء الاستكشاف في هذه الحالة")
    db.update_session(sid, status="exploring", phase="explore")
    db.audit(sid, "exploration_started")
    start_phase(sid)


def _invalidate_approval(sid):
    ap = db.pending_approval(sid)
    if ap:
        db.set_approval_status(ap["id"], "superseded")
        db.audit(sid, "approval_superseded", approval_id=ap["id"])


def edit_plan(sid: str, raw_steps: list, title: str | None = None):
    s = db.get_session(sid)
    if s["status"] not in EDITABLE:
        raise StateError("لا يمكن تعديل الخطة أثناء التشغيل. أوقف الجلسة أولا.")
    plan = db.active_plan(sid)
    steps = normalize_steps(raw_steps, plan["steps"] if plan else None)
    _invalidate_approval(sid)
    new = db.add_plan(sid, title or (plan["title"] if plan else s["request"][:60]), steps)
    db.update_session(sid, status="plan_ready", phase="plan", error=None)
    db.audit(sid, "plan_edited", plan_id=new["id"], version=new["version"])
    return new


def regenerate(sid: str, feedback: str | None = None):
    s = db.get_session(sid)
    if s["status"] not in EDITABLE:
        raise StateError("لا يمكن إعادة توليد الخطة أثناء التشغيل. أوقف الجلسة أولا.")
    _invalidate_approval(sid)
    plan = generate_plan(sid, feedback)
    db.update_session(sid, status="plan_ready", phase="plan", error=None)
    return plan


def reject_plan(sid: str):
    s = db.get_session(sid)
    if s["status"] not in ("plan_ready", "awaiting_approval"):
        raise StateError("لا توجد خطة قابلة للرفض الآن")
    _invalidate_approval(sid)
    plan = db.active_plan(sid)
    db.set_plan_status(plan["id"], "rejected")
    db.update_session(sid, status="rejected", phase="plan")
    db.audit(sid, "plan_rejected", plan_id=plan["id"])


def approve(aid: str):
    ap = db.get_approval(aid)
    if not ap:
        raise StateError("الموافقة غير موجودة")
    s = db.get_session(ap["session_id"])
    plan = db.active_plan(s["id"])
    if ap["status"] != "pending" or s["status"] != "awaiting_approval" or not plan or plan["id"] != ap["plan_id"]:
        raise StateError("هذه الموافقة لم تعد سارية")
    db.set_approval_status(aid, "approved")
    db.update_session(s["id"], status="executing", phase="execute")
    db.audit(s["id"], "approval_granted", approval_id=aid, actions=[a["step_id"] for a in ap["actions"]])
    start_phase(s["id"])


def set_auto(sid: str, enabled: bool):
    """Toggle auto-execute for one session. Enabling it while a change is waiting for approval
    approves that pending change and continues the run; disabling never interrupts running work."""
    s = db.get_session(sid)
    if not s:
        raise StateError("الجلسة غير موجودة")
    enabled = bool(enabled)
    if bool(s.get("auto_execute")) == enabled:
        return
    db.update_session(sid, auto_execute=enabled)
    db.audit(sid, "auto_execute_enabled" if enabled else "auto_execute_disabled")
    ap = db.pending_approval(sid)
    if enabled and ap and s["status"] == "awaiting_approval":
        db.set_approval_status(ap["id"], "approved")
        db.update_session(sid, status="executing", phase="execute")
        db.audit(sid, "auto_execute_approval", approval_id=ap["id"], actions=[a["step_id"] for a in ap["actions"]])
        start_phase(sid)


def reject_approval(aid: str):
    ap = db.get_approval(aid)
    if not ap:
        raise StateError("الموافقة غير موجودة")
    if ap["status"] != "pending":
        raise StateError("تم البت في هذه الموافقة مسبقا")
    db.set_approval_status(aid, "rejected")
    plan = db.active_plan(ap["session_id"])
    db.set_plan_status(plan["id"], "rejected")
    db.update_session(ap["session_id"], status="rejected", phase="plan")
    db.audit(ap["session_id"], "approval_rejected", approval_id=aid)


def pause(sid: str):
    with _mu:
        s = db.get_session(sid)
        if s["status"] not in ("exploring", "executing"):
            raise StateError("لا يمكن الإيقاف إلا أثناء الاستكشاف أو التنفيذ")
        db.update_session(sid, paused=1)
        db.audit(sid, "pause_requested")
    if not _is_running(sid):  # nothing alive to observe the flag
        db.update_session(sid, status="paused")


def _is_running(sid):
    with _mu:
        return sid in _running


def resume(sid: str):
    with _mu:
        s = db.get_session(sid)
        if not s["paused"]:
            raise StateError("الجلسة غير موقوفة")
        status = "exploring" if s["phase"] == "explore" else "executing"
        db.update_session(sid, paused=0, status=status)
        db.audit(sid, "resumed", phase=s["phase"])
    start_phase(sid)
