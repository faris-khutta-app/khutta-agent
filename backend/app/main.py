"""FastAPI backend. All routes live under /api. The frontend is a separate app."""
import hmac
import os

from fastapi import Depends, FastAPI, Header, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field

from . import agent, db, llm, router
from .config import settings
from .security import PolicyError, resolve_allowed_path
from .tools import registry

_docs = not os.getenv("DISABLE_DOCS")
app = FastAPI(title="Khutta Agent API", version="1.0.0",
              docs_url="/docs" if _docs else None, redoc_url=None, openapi_url="/openapi.json" if _docs else None)
app.add_middleware(CORSMiddleware, allow_origins=settings.cors_origins, allow_methods=["*"], allow_headers=["*"])


def auth(x_access_password: str | None = Header(default=None)):
    """Optional shared password. Set ACCESS_PASSWORD to protect a public deployment."""
    required = os.getenv("ACCESS_PASSWORD", "")
    if required and not hmac.compare_digest(x_access_password or "", required):
        raise HTTPException(401, "كلمة المرور مطلوبة")


class NewSession(BaseModel):
    request: str = Field(min_length=1, max_length=4000)
    model: str | None = None
    auto_execute: bool = False


class StepIn(BaseModel):
    title: str = ""
    description: str = ""
    tool: str
    args: dict = {}
    depends_on: list[int] = []


class PlanEdit(BaseModel):
    title: str | None = None
    steps: list[StepIn]


class Feedback(BaseModel):
    feedback: str | None = None


class NoteIn(BaseModel):
    title: str = Field(min_length=1)
    content: str = ""
    source: str | None = None
    kind: str = "manual"
    lat: float | None = None
    lon: float | None = None


class NoteEdit(BaseModel):
    title: str | None = None
    content: str | None = None
    source: str | None = None
    lat: float | None = None
    lon: float | None = None


def _session_or_404(sid):
    s = db.get_session(sid)
    if not s:
        raise HTTPException(404, "الجلسة غير موجودة")
    return s


def _guard(fn, *a, **kw):
    try:
        return fn(*a, **kw)
    except agent.StateError as e:
        raise HTTPException(409, str(e))
    except agent.PlanError as e:
        raise HTTPException(422, str(e))
    except llm.LLMError as e:
        raise HTTPException(502, str(e))


@app.get("/api/health")
def health():
    return {"ok": True, "provider": settings.llm_provider, "model": settings.llm_model,
            "endpoint": settings.openai_base_url.split("//")[-1].split("/")[0] if settings.llm_provider == "openai" else "",
            "password_required": bool(os.getenv("ACCESS_PASSWORD"))}


@app.get("/api/tools", dependencies=[Depends(auth)])
def list_tools():
    return [{"name": t.name, "description": t.description, "mode": t.mode, "schema": t.schema()}
            for t in registry.REGISTRY.values()]


@app.get("/api/sessions", dependencies=[Depends(auth)])
def sessions():
    return db.list_sessions()


@app.get("/api/models", dependencies=[Depends(auth)])
def models():
    """Selectable models from the provider. Non-standard models never reach this list."""
    try:
        return {"models": llm.list_models(), "default": settings.llm_model}
    except llm.LLMError as e:
        raise HTTPException(502, str(e))


class ChatMsg(BaseModel):
    message: str = Field(min_length=1, max_length=4000)
    history: list[dict] = []
    model: str | None = None


@app.post("/api/chat", dependencies=[Depends(auth)])
def chat(body: ChatMsg):
    """The model answers first. Questions get a direct reply; tasks are handed to the planning agent."""
    model = None
    if body.model:
        try:
            model = llm.resolve_model(body.model)
        except llm.LLMError:
            model = None  # chat stays usable on the default; session create validates strictly
    r = router.route(body.message, body.history, model=model)
    if r["intent"] == "task":
        s = _guard(agent.create, body.message, model)
        r["session_id"] = s["id"]
    return r


@app.post("/api/sessions", status_code=201, dependencies=[Depends(auth)])
def create_session(body: NewSession):
    s = _guard(agent.create, body.request, body.model, body.auto_execute)
    return _full(s["id"])


class AutoIn(BaseModel):
    enabled: bool


@app.post("/api/sessions/{sid}/auto", dependencies=[Depends(auth)])
def set_auto(sid: str, body: AutoIn):
    """Toggle auto-execute for one session. The change is audited."""
    _session_or_404(sid)
    _guard(agent.set_auto, sid, body.enabled)
    return _full(sid)


def _full(sid):
    s = _session_or_404(sid)
    return {**s, "plan": db.active_plan(sid), "notes": db.list_notes(sid),
            "approval": db.pending_approval(sid), "approvals": db.list_approvals(sid),
            "audit": db.list_audit(sid)}


@app.get("/api/sessions/{sid}", dependencies=[Depends(auth)])
def get_session(sid: str):
    return _full(sid)


@app.put("/api/sessions/{sid}/plan", dependencies=[Depends(auth)])
def edit_plan(sid: str, body: PlanEdit):
    _session_or_404(sid)
    _guard(agent.edit_plan, sid, [s.model_dump() for s in body.steps], body.title)
    return _full(sid)


@app.post("/api/sessions/{sid}/plan/regenerate", dependencies=[Depends(auth)])
def regenerate(sid: str, body: Feedback = Feedback()):
    _session_or_404(sid)
    _guard(agent.regenerate, sid, body.feedback)
    return _full(sid)


@app.post("/api/sessions/{sid}/plan/reject", dependencies=[Depends(auth)])
def reject_plan(sid: str):
    _session_or_404(sid)
    _guard(agent.reject_plan, sid)
    return _full(sid)


@app.post("/api/sessions/{sid}/explore", dependencies=[Depends(auth)])
def explore(sid: str):
    _session_or_404(sid)
    _guard(agent.begin_explore, sid)
    return _full(sid)


@app.post("/api/sessions/{sid}/pause", dependencies=[Depends(auth)])
def pause(sid: str):
    _session_or_404(sid)
    _guard(agent.pause, sid)
    return _full(sid)


@app.post("/api/sessions/{sid}/resume", dependencies=[Depends(auth)])
def resume(sid: str):
    _session_or_404(sid)
    _guard(agent.resume, sid)
    return _full(sid)


@app.post("/api/approvals/{aid}/approve", dependencies=[Depends(auth)])
def approve(aid: str):
    ap = db.get_approval(aid)
    if not ap:
        raise HTTPException(404, "الموافقة غير موجودة")
    _guard(agent.approve, aid)
    return _full(ap["session_id"])


@app.post("/api/approvals/{aid}/reject", dependencies=[Depends(auth)])
def reject_approval(aid: str):
    ap = db.get_approval(aid)
    if not ap:
        raise HTTPException(404, "الموافقة غير موجودة")
    _guard(agent.reject_approval, aid)
    return _full(ap["session_id"])


# ---- notes (editable, exportable) ----
@app.get("/api/sessions/{sid}/notes", dependencies=[Depends(auth)])
def notes(sid: str):
    _session_or_404(sid)
    return db.list_notes(sid)


@app.post("/api/sessions/{sid}/notes", status_code=201, dependencies=[Depends(auth)])
def add_note(sid: str, body: NoteIn):
    _session_or_404(sid)
    n = db.add_note(sid, body.kind, body.title, body.content, body.source, None, body.lat, body.lon)
    db.audit(sid, "note_added", note_id=n["id"])
    return n


@app.patch("/api/notes/{nid}", dependencies=[Depends(auth)])
def edit_note(nid: str, body: NoteEdit):
    n = db.get_note(nid)
    if not n:
        raise HTTPException(404, "الملاحظة غير موجودة")
    out = db.update_note(nid, **body.model_dump())
    db.audit(n["session_id"], "note_edited", note_id=nid)
    return out


@app.delete("/api/notes/{nid}", status_code=204, dependencies=[Depends(auth)])
def remove_note(nid: str):
    n = db.get_note(nid)
    if not n:
        raise HTTPException(404, "الملاحظة غير موجودة")
    db.delete_note(nid)
    db.audit(n["session_id"], "note_deleted", note_id=nid)


@app.get("/api/sessions/{sid}/notes/export", dependencies=[Depends(auth)])
def export_notes(sid: str, format: str = "md"):
    _session_or_404(sid)
    if format == "json":
        return db.list_notes(sid)
    if format != "md":
        raise HTTPException(400, "الصيغ المدعومة: md, json")
    return PlainTextResponse(agent.notes_markdown(sid), media_type="text/markdown; charset=utf-8")


@app.get("/api/sessions/{sid}/audit", dependencies=[Depends(auth)])
def audit_log(sid: str):
    _session_or_404(sid)
    return db.list_audit(sid)


# ---- workspace upload (for analyze_document) ----
@app.post("/api/workspace/upload", status_code=201, dependencies=[Depends(auth)])
async def upload(file: UploadFile):
    name = os.path.basename(file.filename or "upload.txt")
    try:
        path = resolve_allowed_path(os.path.join("uploads", name))
    except PolicyError as e:
        raise HTTPException(400, str(e))
    data = await file.read()
    if len(data) > 2_000_000:
        raise HTTPException(413, "الملف كبير (الحد 2MB)")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(data)
    return {"path": os.path.join("uploads", name)}


# ---- optional: serve the built frontend from the same process (single-container deploys) ----
_static = os.getenv("STATIC_DIR", "")
if _static and os.path.isdir(_static):
    from fastapi.staticfiles import StaticFiles
    app.mount("/", StaticFiles(directory=_static, html=True), name="static")
