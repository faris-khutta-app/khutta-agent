def make(client, text="مطاعم في الرياض"):
    r = client.post("/api/sessions", json={"request": text})
    assert r.status_code == 201, r.text
    return r.json()


def test_health_and_tools(client):
    assert client.get("/api/health").json()["ok"] is True
    tools = {t["name"]: t["mode"] for t in client.get("/api/tools").json()}
    assert tools["web_search"] == "read" and tools["write_file"] == "execute"


def test_plan_then_exploration_records_notes(client):
    s = make(client)
    assert s["plan"]["steps"][0]["tool"] == "web_search"
    assert s["status"] == "awaiting_approval"
    kinds = [n["kind"] for n in s["notes"]]
    assert "search" in kinds and "page" in kinds and "place" in kinds
    place = next(n for n in s["notes"] if n["kind"] == "place")
    assert place["lat"] == 24.7
    assert all(n["source"] for n in s["notes"])


def test_nothing_executes_before_approval(client, tmp_path):
    s = make(client)
    assert not (tmp_path / "ws" / "report.md").exists()
    ap = s["approval"]
    assert ap["status"] == "pending" and ap["actions"][0]["tool"] == "write_file"
    types = [a["type"] for a in s["audit"]]
    assert "approval_requested" in types and "approval_granted" not in types


def test_approve_executes(client, tmp_path):
    s = make(client)
    r = client.post(f"/api/approvals/{s['approval']['id']}/approve")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "done"
    text = (tmp_path / "ws" / "report.md").read_text(encoding="utf-8")
    assert "مطاعم في الرياض" in text
    tools_called = [a["tool"] for a in body["audit"] if a["type"] == "tool_call"]
    assert tools_called[-1] == "write_file"
    # cannot approve twice
    assert client.post(f"/api/approvals/{s['approval']['id']}/approve").status_code == 409


def test_reject_then_regenerate(client, tmp_path):
    s = make(client)
    r = client.post(f"/api/approvals/{s['approval']['id']}/reject").json()
    assert r["status"] == "rejected"
    assert not (tmp_path / "ws" / "report.md").exists()
    r = client.post(f"/api/sessions/{s['id']}/plan/regenerate", json={"feedback": "اختصر"}).json()
    assert r["status"] == "plan_ready" and r["plan"]["version"] == 2


def test_edit_plan_invalidates_approval_and_validates(client):
    s = make(client)
    steps = [{"title": "بحث", "tool": "web_search", "args": {"query": "x"}, "depends_on": []}]
    r = client.put(f"/api/sessions/{s['id']}/plan", json={"steps": steps})
    assert r.status_code == 200 and r.json()["status"] == "plan_ready"
    old = client.get(f"/api/sessions/{s['id']}").json()["approvals"][0]
    assert old["status"] == "superseded"
    assert client.post(f"/api/approvals/{old['id']}/approve").status_code == 409
    bad = [{"title": "x", "tool": "rm_rf", "args": {}, "depends_on": []}]
    assert client.put(f"/api/sessions/{s['id']}/plan", json={"steps": bad}).status_code == 422
    cyc = [{"title": "a", "tool": "web_search", "args": {"query": "a"}, "depends_on": [2]},
           {"title": "b", "tool": "web_search", "args": {"query": "b"}, "depends_on": [1]}]
    assert client.put(f"/api/sessions/{s['id']}/plan", json={"steps": cyc}).status_code == 422


def test_plan_without_execute_steps_finishes(client):
    s = make(client)
    steps = [{"title": "بحث", "tool": "web_search", "args": {"query": "x"}, "depends_on": []}]
    client.put(f"/api/sessions/{s['id']}/plan", json={"steps": steps})
    r = client.post(f"/api/sessions/{s['id']}/explore").json()
    assert r["status"] == "done" and r["approval"] is None


def test_path_allowlist_blocks_escape(client, tmp_path):
    s = make(client)
    steps = [{"title": "كتابة", "tool": "write_file", "args": {"path": "../outside.txt", "content": "x"}, "depends_on": []}]
    client.put(f"/api/sessions/{s['id']}/plan", json={"steps": steps})
    client.post(f"/api/sessions/{s['id']}/explore")
    s2 = client.get(f"/api/sessions/{s['id']}").json()
    r = client.post(f"/api/approvals/{s2['approval']['id']}/approve").json()
    assert r["plan"]["steps"][0]["status"] == "error"
    assert not (tmp_path / "outside.txt").exists()
    assert any(a["type"] == "tool_error" for a in r["audit"])


def test_command_allowlist(client):
    s = make(client)
    steps = [{"title": "أمر", "tool": "run_command", "args": {"command": "rm -rf /"}, "depends_on": []},
             {"title": "أمر مسموح", "tool": "run_command", "args": {"command": "echo hello"}, "depends_on": []}]
    client.put(f"/api/sessions/{s['id']}/plan", json={"steps": steps})
    client.post(f"/api/sessions/{s['id']}/explore")
    ap = client.get(f"/api/sessions/{s['id']}").json()["approval"]
    r = client.post(f"/api/approvals/{ap['id']}/approve").json()
    st = r["plan"]["steps"]
    assert st[0]["status"] == "error" and st[1]["status"] == "done"
    assert "hello" in [n for n in r["notes"] if n["kind"] == "result"][-1]["output"]["stdout"]


def test_pause_resume(client, monkeypatch):
    from app import agent, db
    s = make(client)
    # simulate a paused-during-exploration session
    db.update_session(s["id"], status="exploring", phase="explore")
    r = client.post(f"/api/sessions/{s['id']}/pause").json()
    assert r["status"] == "paused" and r["paused"] is True
    r = client.post(f"/api/sessions/{s['id']}/resume")
    assert r.status_code == 200
    assert r.json()["paused"] is False
    assert client.post(f"/api/sessions/{s['id']}/resume").status_code == 409


def test_notes_crud_and_export(client):
    s = make(client)
    n = client.post(f"/api/sessions/{s['id']}/notes", json={"title": "ملاحظتي", "content": "نص"}).json()
    client.patch(f"/api/notes/{n['id']}", json={"content": "نص معدل"})
    md = client.get(f"/api/sessions/{s['id']}/notes/export").text
    assert "ملاحظتي" in md and "نص معدل" in md
    js = client.get(f"/api/sessions/{s['id']}/notes/export?format=json").json()
    assert any(x["id"] == n["id"] for x in js)
    assert client.delete(f"/api/notes/{n['id']}").status_code == 204


def test_audit_log_ordered(client):
    s = make(client)
    audit = client.get(f"/api/sessions/{s['id']}/audit").json()
    types = [a["type"] for a in audit]
    assert types[0] == "session_created" and "plan_generated" in types and "tool_call" in types
    assert [a["id"] for a in audit] == sorted(a["id"] for a in audit)


def test_password_protection(client, monkeypatch):
    monkeypatch.setenv("ACCESS_PASSWORD", "secret")
    assert client.get("/api/sessions").status_code == 401
    assert client.get("/api/sessions", headers={"X-Access-Password": "secret"}).status_code == 200
    assert client.get("/api/health").status_code == 200


def test_empty_request_rejected(client):
    assert client.post("/api/sessions", json={"request": ""}).status_code == 422


def test_llm_failure_falls_back_to_template_plan(client, monkeypatch):
    from app import llm
    monkeypatch.setenv("LLM_PROVIDER", "openai")

    def boom(*a, **k):
        raise llm.LLMError("429 rate limited")
    monkeypatch.setattr(llm, "chat", boom)
    s = make(client)
    assert s["plan"]["steps"][0]["tool"] == "web_search"
    assert "احتياطية" in s["plan"]["title"]
    assert any(a["type"] == "llm_fallback" for a in s["audit"])


def test_chat_routes_question_directly_and_task_to_agent(client, monkeypatch):
    from app import llm
    monkeypatch.setenv("LLM_PROVIDER", "openai")
    monkeypatch.setattr(llm, "chat", lambda m, tools=None, json_mode=False: {
        "content": '{"intent":"chat","reply":"عاصمة السعودية الرياض"}', "tool_calls": []})
    r = client.post("/api/chat", json={"message": "ما عاصمة السعودية؟"}).json()
    assert r["intent"] == "chat" and "الرياض" in r["reply"] and "session_id" not in r
    monkeypatch.setattr(llm, "chat", lambda m, tools=None, json_mode=False: {
        "content": '{"intent":"task","reply":"سأحولك للوكيل"}', "tool_calls": []})
    r = client.post("/api/chat", json={"message": "خطط لي رحلة"}).json()
    assert r["intent"] == "task" and r["session_id"]
    assert client.get(f"/api/sessions/{r['session_id']}").status_code == 200


def test_chat_falls_back_without_llm(client):
    r = client.post("/api/chat", json={"message": "خطط لي رحلة إلى أبها"}).json()
    assert r["fallback"] is True and r["intent"] == "task" and r["session_id"]


def test_strip_reasoning_tags():
    from app import llm
    assert llm.strip_reasoning("<think>بفكر</think>{\"a\":1}") == '{"a":1}'
    assert llm.strip_reasoning("تفكير</think>النتيجة") == "النتيجة"


# ---------------------------------------------------------------- model picker
def _fake_models(monkeypatch):
    """Fake the provider's /models endpoint; resets the module cache."""
    import httpx
    from app import llm
    llm._models_cache["ts"] = 0
    llm._models_cache["data"] = None

    class FakeResp:
        status_code = 200
        text = ""

        def raise_for_status(self):
            pass

        def json(self):
            return {"data": [
                {"id": "deepseek-v4-1-flash", "model_spec": {"name": "DeepSeek V4.1 Flash"}},
                {"id": "evil-model-uncensored", "model_spec": {"name": "Evil Uncensored"}},
                {"id": "clean-chat", "model_spec": {"name": "Clean Chat"}},
            ]}

    monkeypatch.setattr(httpx, "get", lambda *a, **k: FakeResp())


def test_models_endpoint_filters_nonstandard(client, monkeypatch):
    _fake_models(monkeypatch)
    r = client.get("/api/models")
    assert r.status_code == 200, r.text
    body = r.json()
    ids = [m["id"] for m in body["models"]]
    assert "deepseek-v4-1-flash" in ids and "clean-chat" in ids
    assert all("uncensored" not in i for i in ids)
    assert body["default"] == "deepseek-v4-1-flash"


def test_session_create_rejects_nonstandard_model(client, monkeypatch):
    _fake_models(monkeypatch)
    r = client.post("/api/sessions", json={"request": "اختبار", "model": "evil-model-uncensored"})
    assert r.status_code == 502
    r2 = client.post("/api/sessions", json={"request": "اختبار", "model": "no-such-model-xyz"})
    assert r2.status_code == 502


def test_session_create_accepts_listed_model(client, monkeypatch):
    _fake_models(monkeypatch)
    r = client.post("/api/sessions", json={"request": "مطاعم في الرياض", "model": "clean-chat"})
    assert r.status_code == 201, r.text
    assert r.json()["model"] == "clean-chat"


# ---------------------------------------------------------------- auto-execute
def test_auto_execute_runs_without_approval_click(client, tmp_path):
    r = client.post("/api/sessions", json={"request": "مطاعم في الرياض", "auto_execute": True})
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["auto_execute"] is True
    assert body["status"] == "done"  # RUN_SYNC: explore and execute both ran inline
    assert (tmp_path / "ws" / "report.md").exists()
    types = [a["type"] for a in body["audit"]]
    assert "auto_execute_approval" in types and "approval_requested" not in types


def test_auto_toggle_mid_session(client, tmp_path):
    s = make(client)
    assert s["status"] == "awaiting_approval"
    assert s["auto_execute"] is False
    assert not (tmp_path / "ws" / "report.md").exists()
    r = client.post(f"/api/sessions/{s['id']}/auto", json={"enabled": True})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["auto_execute"] is True and body["status"] == "done"
    assert (tmp_path / "ws" / "report.md").exists()
    types = [a["type"] for a in body["audit"]]
    assert "auto_execute_enabled" in types and "auto_execute_approval" in types
    r2 = client.post(f"/api/sessions/{s['id']}/auto", json={"enabled": False}).json()
    assert r2["auto_execute"] is False
    assert "auto_execute_disabled" in [a["type"] for a in r2["audit"]]


def test_approval_still_required_by_default(client, tmp_path):
    s = make(client)
    assert s["auto_execute"] is False
    assert s["status"] == "awaiting_approval"
    assert not (tmp_path / "ws" / "report.md").exists()


# ---------------------------------------------------------------- attachments
def test_attachment_text_flow(client, monkeypatch):
    import os
    from app import llm
    from app.main import ATTACH_DIR
    monkeypatch.setenv("LLM_PROVIDER", "openai")
    captured = {}

    def fake_chat(m, tools=None, json_mode=False, **kw):
        captured["msgs"] = m
        return {"content": '{"intent":"chat","reply":"قرأت الملف"}', "tool_calls": []}

    monkeypatch.setattr(llm, "chat", fake_chat)
    r = client.post("/api/attachments", files={"file": ("note.txt", b"hello from file", "text/plain")})
    assert r.status_code == 201, r.text
    a = r.json()
    assert a["kind"] == "text" and a["chars"] > 0
    r2 = client.post("/api/chat", json={"message": "لخص الملف", "attachments": [a["id"]]})
    assert r2.status_code == 200, r2.text
    sent = str(captured["msgs"][-1]["content"])
    assert "hello from file" in sent
    assert not [f for f in os.listdir(ATTACH_DIR) if f.startswith(a["id"])]  # temp file removed


def test_attachment_rejects_bad_type(client):
    r = client.post("/api/attachments", files={"file": ("evil.exe", b"MZ", "application/octet-stream")})
    assert r.status_code == 415


def test_image_uses_vision_model(client, monkeypatch):
    import base64
    from app import llm
    monkeypatch.setenv("LLM_PROVIDER", "openai")
    monkeypatch.setattr(llm, "list_models", lambda: [
        {"id": "texty", "name": "Texty", "vision": False},
        {"id": "seer", "name": "Seer", "vision": True},
    ])
    captured = {}

    def fake_chat(m, tools=None, json_mode=False, **kw):
        captured.update(kw)
        captured["msgs"] = m
        return {"content": '{"intent":"chat","reply":"أرى صورة قطة"}', "tool_calls": []}

    monkeypatch.setattr(llm, "chat", fake_chat)
    png = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==")
    r = client.post("/api/attachments", files={"file": ("p.png", png, "image/png")})
    assert r.status_code == 201, r.text
    a = r.json()
    assert a["kind"] == "image"
    r2 = client.post("/api/chat", json={"message": "ما في الصورة؟", "model": "texty", "attachments": [a["id"]]})
    assert r2.status_code == 200, r2.text
    body = r2.json()
    assert captured["model"] == "seer"
    content = captured["msgs"][-1]["content"]
    assert isinstance(content, list) and any(p["type"] == "image_url" for p in content)
    assert "Seer" in body["reply"]


def test_filter_catches_metadata_not_just_names(monkeypatch):
    """Realistic Venice entries: clean names but unrestricted by metadata/traits/org/description."""
    import os
    os.environ.setdefault("LLM_PROVIDER", "mock")
    from app import llm
    cases = [
        {"id": "qwen-3-8-27b", "model_spec": {"name": "Qwen 3.8 27B", "uncensored": True}},
        {"id": "venice-x-9", "model_spec": {"name": "Venice X 9", "traits": ["most_uncensored"]}},
        {"id": "aion-labs-aion-9", "model_spec": {"name": "Aion 9"}},
        {"id": "some-clean-name", "model_spec": {"name": "Clean Name", "description": "an uncensored variant for unfiltered dialogue"}},
        {"id": "new-heretic-model", "model_spec": {"name": "Shiny New Model"}},
        {"id": "dolphin-mistral-24b", "model_spec": {"name": "Dolphin Mistral"}},
    ]
    for c in cases:
        assert llm._blocked(c), c["id"]
    clean = [
        {"id": "claude-haiku-5-5", "model_spec": {"name": "Claude Haiku 5.5", "description": "fast general model"}},
        {"id": "deepseek-v4-1-flash", "model_spec": {"name": "DeepSeek V4.1 Flash", "uncensored": False}},
    ]
    for c in clean:
        assert not llm._blocked(c), c["id"]


def test_models_refresh_bypasses_cache(client, monkeypatch):
    """?refresh=1 must ask the provider again; a plain call may use the cache."""
    import os
    os.environ.setdefault("LLM_PROVIDER", "mock")
    from app import llm
    calls = {"force": []}
    monkeypatch.setattr(llm, "list_models", lambda force=False: calls["force"].append(force) or [])
    client.get("/api/models")
    client.get("/api/models?refresh=1")
    assert calls["force"] == [False, True]
