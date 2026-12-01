"""FastAPI backend. All routes live under /api. The frontend is a separate app."""
import base64
import hmac
import io
import os
import tempfile
import time
import uuid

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
def models(refresh: int = 0):
    """Selectable models from the provider. Non-standard models never reach this list.
    ?refresh=1 bypasses the short cache and asks the provider right now."""
    try:
        return {"models": llm.list_models(force=bool(refresh)), "default": settings.llm_model}
    except llm.LLMError as e:
        raise HTTPException(502, str(e))


class ChatMsg(BaseModel):
    message: str = Field(min_length=1, max_length=4000)
    history: list[dict] = []
    model: str | None = None
    attachments: list[str] = []


# ---------------------------------------------------------------- attachments
ATTACH_DIR = os.path.join(tempfile.gettempdir(), "khutta_attach")
MAX_FILE = 4 * 1024 * 1024  # 4MB keeps the free tier comfortable
MAX_TEXT = 20000            # chars of extracted text passed to the model
MAX_ATTACH = 3
ATTACH_TTL = 3600           # seconds; orphans are swept on each upload
TEXT_EXT = {".txt", ".md", ".csv", ".json", ".log"}
IMAGE_EXT = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
             ".gif": "image/gif", ".webp": "image/webp"}
DOC_EXT = {".pdf", ".docx"}


def _attach_dir() -> str:
    os.makedirs(ATTACH_DIR, exist_ok=True)
    cutoff = time.time() - ATTACH_TTL
    for f in os.listdir(ATTACH_DIR):
        p = os.path.join(ATTACH_DIR, f)
        try:
            if os.path.getmtime(p) < cutoff:
                os.remove(p)
        except OSError:
            pass
    return ATTACH_DIR


def _extract_pdf(data: bytes) -> str:
    from pypdf import PdfReader
    return "\n".join((p.extract_text() or "") for p in PdfReader(io.BytesIO(data)).pages)


def _extract_docx(data: bytes) -> str:
    import docx
    return "\n".join(p.text for p in docx.Document(io.BytesIO(data)).paragraphs)


@app.post("/api/attachments", status_code=201, dependencies=[Depends(auth)])
async def upload_attachment(file: UploadFile):
    """Store one attachment in the temp folder. Text-ish files are extracted now;
    images are kept as bytes for a vision model. Nothing is written to the workspace."""
    name = os.path.basename(file.filename or "ملف")
    ext = os.path.splitext(name)[1].lower()
    if ext not in TEXT_EXT and ext not in IMAGE_EXT and ext not in DOC_EXT:
        raise HTTPException(415, "نوع الملف غير مدعوم. المسموح: ملفات نصية، PDF، Word (docx)، وصور.")
    data = await file.read(MAX_FILE + 1)
    if len(data) > MAX_FILE:
        raise HTTPException(413, "الملف أكبر من الحد المسموح (4 ميجابايت).")
    aid = uuid.uuid4().hex[:16]
    if ext in IMAGE_EXT:
        with open(os.path.join(_attach_dir(), aid + ext), "wb") as f:
            f.write(data)
        return {"id": aid, "filename": name, "kind": "image", "chars": 0}
    try:
        if ext in TEXT_EXT:
            text = data.decode("utf-8", errors="replace")
        elif ext == ".pdf":
            text = _extract_pdf(data)
        else:
            text = _extract_docx(data)
    except Exception:
        raise HTTPException(422, "تعذر استخراج النص من هذا الملف. جرب ملفا آخر أو حوّله إلى نص.")
    text = text.strip()
    if not text:
        raise HTTPException(422, "لم أجد نصا قابلا للقراءة في هذا الملف.")
    truncated = len(text) > MAX_TEXT
    if truncated:
        text = text[:MAX_TEXT]
    with open(os.path.join(_attach_dir(), aid + ".txt"), "w", encoding="utf-8") as f:
        f.write(text)
    return {"id": aid, "filename": name, "kind": "text", "chars": len(text),
            "truncated": truncated}


def _load_attachments(ids: list[str]) -> tuple[list[tuple[str, str]], list[dict], list[str]]:
    """Read attachment files. Returns (texts [(name, text)], images [{media,b64}], paths)."""
    texts, images, paths = [], [], []
    for aid in ids[:MAX_ATTACH]:
        aid = "".join(c for c in aid if c.isalnum())[:16]
        if not aid:
            continue
        d = _attach_dir()
        match = [f for f in os.listdir(d) if f.startswith(aid + ".")]
        if not match:
            continue
        p = os.path.join(d, match[0])
        paths.append(p)
        ext = os.path.splitext(p)[1].lower()
        if ext in IMAGE_EXT:
            with open(p, "rb") as f:
                images.append({"media": IMAGE_EXT[ext], "b64": base64.b64encode(f.read()).decode()})
        else:
            with open(p, "r", encoding="utf-8", errors="replace") as f:
                texts.append((match[0], f.read()))
    return texts, images, paths


@app.post("/api/chat", dependencies=[Depends(auth)])
def chat(body: ChatMsg):
    """The model answers first. Questions get a direct reply; tasks are handed to the planning agent."""
    message = body.message
    images: list[dict] = []
    paths: list[str] = []
    if body.attachments:
        texts, images, paths = _load_attachments(body.attachments)
        for name, text in texts:
            message += f"\n\nمحتوى الملف المرفق «{name}»:\n{text}"
    try:
        model = None
        if body.model:
            try:
                model = llm.resolve_model(body.model)
            except llm.LLMError:
                model = None  # chat stays usable on the default; session create validates strictly
        note = None
        if images:
            try:
                model, note = llm.pick_vision_model(model)
            except llm.LLMError as e:
                raise HTTPException(502, str(e))
        r = router.route(message, body.history, model=model, images=images or None)
        if note and not r["fallback"]:
            r["reply"] = r["reply"] + "\n\n(" + note + ")"
        if r["intent"] == "task":
            s = _guard(agent.create, body.message, model)
            r["session_id"] = s["id"]
        return r
    finally:
        for p in paths:  # attachments live only until this chat finishes
            try:
                os.remove(p)
            except OSError:
                pass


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
