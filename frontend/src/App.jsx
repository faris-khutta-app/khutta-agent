import React, { useCallback, useEffect, useRef, useState } from "react";
import { api, getPassword, setPassword } from "./api.js";
import PlanPanel from "./components/PlanPanel.jsx";
import NotesPanel from "./components/NotesPanel.jsx";
import MapPanel from "./components/MapPanel.jsx";
import ApprovalBar from "./components/ApprovalBar.jsx";
import AuditPanel from "./components/AuditPanel.jsx";

function modelLabel(h) {
  if (h.provider === "mock") return "النموذج: وضع تجريبي بدون نموذج لغوي حقيقي";
  const name = String(h.model || "").split("/").pop();
  const ep = String(h.endpoint || "");
  const via = h.provider === "ollama" ? "عبر Ollama" : ep.includes("venice") ? "عبر Venice" : ep.includes("groq") ? "عبر Groq" : ep ? `عبر ${ep}` : "";
  return `النموذج: ${name} ${via}`;
}

const STATUS_AR = {
  planning: "جاري توليد الخطة", plan_ready: "الخطة جاهزة", exploring: "جاري الاستكشاف", paused: "موقوفة",
  awaiting_approval: "بانتظار موافقتك", executing: "جاري التنفيذ", done: "اكتملت", rejected: "مرفوضة", failed: "فشلت",
};

export default function App() {
  const [health, setHealth] = useState(null);
  const [needPw, setNeedPw] = useState(false);
  const [pw, setPw] = useState(getPassword());
  const [text, setText] = useState("");
  const [session, setSession] = useState(null);
  const [sessions, setSessions] = useState([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [log, setLog] = useState([]);
  const [lastReply, setLastReply] = useState(null);
  const [note, setNote] = useState("");
  const [chatSay, setChatSay] = useState("");
  const replyRef = useRef(null);
  const inputRef = useRef(null);
  const timer = useRef(null);
  const [announce, setAnnounce] = useState("");
  const [modelList, setModelList] = useState([]);
  const [model, setModel] = useState("");
  const [modelErr, setModelErr] = useState("");
  const [modelOpen, setModelOpen] = useState(false);
  const [modelsBusy, setModelsBusy] = useState(false);
  const [attachments, setAttachments] = useState([]);
  const [autoOn, setAutoOn] = useState(false);
  const modelBtnRef = useRef(null);
  const fileRef = useRef(null);
  const statusRef = useRef(null);
  const prev = useRef({ status: null, done: 0 });

  const handle = (e) => { if (e.auth) setNeedPw(true); setError(e.message); };

  const loadList = useCallback(() => api.sessions().then(setSessions).catch(handle), []);
  const refresh = useCallback((id) => api.get(id).then(setSession).catch(handle), []);

  useEffect(() => { api.health().catch((e) => { setError("تعذر الاتصال بالخادم. قد يكون نائما، انتظر دقيقة وأعد المحاولة."); return null; }).then((h) => { if (!h) return; setHealth(h); if (h.password_required && !getPassword()) setNeedPw(true); else { loadList(); loadModels(); } }); }, []);

  // poll while the agent is working
  useEffect(() => {
    clearInterval(timer.current);
    if (session && ["planning", "exploring", "executing"].includes(session.status)) {
      timer.current = setInterval(() => refresh(session.id), 1500);
    }
    return () => clearInterval(timer.current);
  }, [session?.id, session?.status]);

  // selectable models from the server. Runs only once the user is in (the endpoint needs the
  // password); a failure is shown and announced instead of hiding the picker silently.
  const loadModels = useCallback((opts) => {
    const ann = Boolean(opts && opts.announce);
    if (ann) { setModelsBusy(true); setAnnounce("جارٍ تحديث القائمة."); }
    setModelErr("");
    api.models(ann).then((r) => {
      const list = (r && r.models) || [];
      if (!list.length) { setModelErr("قائمة النماذج فارغة حاليا. سيُستخدم النموذج الافتراضي."); if (ann) setAnnounce("تعذر تحديث القائمة: القائمة فارغة حاليا."); return; }
      setModelList(list);
      const saved = localStorage.getItem("khutta_model") || "";
      const def = (r && r.default) || "";
      setModel(list.some((m) => m.id === saved) ? saved : list.some((m) => m.id === def) ? def : (list[0] ? list[0].id : def));
      if (ann) setAnnounce("تم تحديث القائمة، عدد النماذج " + list.length + ".");
    }).catch((e) => {
      const msg = "تعذر تحميل قائمة النماذج: " + (e && e.message ? e.message : "خطأ غير معروف");
      setModelErr(msg + " سيُستخدم النموذج الافتراضي.");
      if (ann) setAnnounce(msg + ".");
    }).finally(() => { if (ann) setModelsBusy(false); });
  }, []);

  // the toggle is per-session: keep it in sync with the open session
  useEffect(() => { setAutoOn(Boolean(session && session.auto_execute)); }, [session?.id, session?.auto_execute]);

  // Screen-reader announcements + focus management + document title
  useEffect(() => {
    if (!session) { document.title = "خطة - وكيل التخطيط والاستكشاف"; return; }
    const st = STATUS_AR[session.status] || session.status;
    document.title = `${st} - خطة`;
    const steps = session.plan ? session.plan.steps : [];
    const done = steps.filter((s) => s.status === "done").length;
    const msgs = [];
    if (prev.current.sid !== session.id) { prev.current = { sid: session.id, status: null, done }; }
    if (prev.current.status !== session.status) {
      msgs.push(`حالة الجلسة: ${st}.`);
      if (session.status === "plan_ready") msgs.push(`الخطة جاهزة وفيها ${steps.length} خطوات.`);
      if (session.status === "awaiting_approval") msgs.push("موافقتك مطلوبة قبل التنفيذ. الانتقال إلى طلب الموافقة.");
      if (session.status === "done") msgs.push("اكتملت الجلسة.");
    }
    if (done !== prev.current.done && steps.length) msgs.push(`اكتملت ${done} من ${steps.length} خطوات.`);
    prev.current.status = session.status; prev.current.done = done;
    if (msgs.length) setAnnounce(msgs.join(" "));
    if (session.status === "awaiting_approval") setTimeout(() => document.getElementById("approval-heading")?.focus(), 50);
  }, [session?.id, session?.status, session?.plan?.steps.map((s) => s.status).join(",")]);

  const act = (fn) => async (...a) => {
    setBusy(true); setError("");
    try { const r = await fn(...a); if (r && r.id) setSession(r); else if (session) await refresh(session.id); loadList(); }
    catch (e) { handle(e); } finally { setBusy(false); }
  };

  const chatText = () => log.map((m) => (m.role === "user" ? "أنت: " : "المساعد: ") + m.text).join("\n\n");
  const say = (t) => { setNote(t); setTimeout(() => setNote(""), 6000); };
  const copyChat = async () => { try { await navigator.clipboard.writeText(chatText()); say("تم نسخ المحادثة."); } catch { say("تعذر النسخ."); } };
  const exportChat = () => {
    const url = URL.createObjectURL(new Blob([chatText()], { type: "text/plain;charset=utf-8" }));
    const l = document.createElement("a"); l.href = url; l.download = "chat.txt"; document.body.appendChild(l); l.click(); l.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000); say("تم تصدير المحادثة كملف نصي.");
  };
  const shareChat = async () => {
    if (navigator.share) { try { await navigator.share({ title: "محادثة من خطة", text: chatText() }); return; } catch (e) { if (e.name === "AbortError") return; } }
    copyChat();
  };

  const modelLabelOf = (id) => { const m = modelList.find((x) => x.id === id); return m ? `${m.name} (${m.id})` : id; };

  const closeModels = () => { setModelOpen(false); setTimeout(() => modelBtnRef.current && modelBtnRef.current.focus(), 50); };

  const pickModel = (v) => {
    setModel(v);
    localStorage.setItem("khutta_model", v);
    setAnnounce("تم اختيار النموذج: " + modelLabelOf(v));
    closeModels();
  };

  const openModels = () => {
    loadModels();
    setModelOpen(true);
    setTimeout(() => document.getElementById("modeldlg-first")?.focus(), 60);
  };

  const addFiles = async (files) => {
    for (const f of files) {
      if (attachments.length >= 3) { setAnnounce("الحد الأقصى ثلاثة مرفقات في الرسالة الواحدة."); break; }
      try {
        const a = await api.attach(f);
        setAttachments((list) => [...list, a]);
        setAnnounce(a.kind === "image" ? `أُرفقت الصورة ${a.filename}.` : `أُرفق الملف ${a.filename} واستُخرج نصه (${a.chars} حرفا)${a.truncated ? " واقتُطع لأنه طويل" : ""}.`);
      } catch (err) {
        handle(err);
        setAnnounce("تعذر إرفاق الملف: " + (err && err.message ? err.message : "خطأ غير معروف"));
      }
    }
    if (fileRef.current) fileRef.current.value = "";
  };

  const removeAttachment = (id) => {
    const a = attachments.find((x) => x.id === id);
    setAttachments((list) => list.filter((x) => x.id !== id));
    if (a) setAnnounce("أُزيل المرفق " + a.filename);
  };

  const toggleAuto = async () => {
    const next = !autoOn;
    setAutoOn(next);
    setAnnounce(next
      ? "التنفيذ التلقائي مفعّل. الخطوات التي تغيّر شيئا ستنفذ مباشرة دون ضغطة موافقة، ضمن حدود الأمان نفسها."
      : "التنفيذ التلقائي متوقف. أي خطوة تغيّر شيئا تحتاج موافقتك.");
    if (session) {
      try { const r = await api.setAuto(session.id, next); if (r && r.id) setSession(r); }
      catch (err) { handle(err); }
    }
  };

  const submit = async (e) => {
    if (e && e.preventDefault) e.preventDefault();
    // read the real field value: dictation / VoiceOver typing may not trigger React onChange
    const msg = ((inputRef.current && inputRef.current.value) || text || "").trim();
    if (!msg) {
      setLastReply({ text: "الرسالة فارغة. اكتب رسالتك في المربع ثم اضغط أرسل.", error: true });
      setChatSay("الرسالة فارغة. اكتب رسالتك في المربع ثم اضغط أرسل.");
      inputRef.current && inputRef.current.focus();
      return;
    }
    if (busy) return;
    const history = log.filter((m) => !m.error).map((m) => ({ role: m.role, content: m.text }));
    setLog((l) => [...l, { role: "user", text: msg }]);
    setText(""); if (inputRef.current) inputRef.current.value = "";
    setBusy(true); setError("");
    setChatSay(`تم إرسال رسالتك: ${msg}. بانتظار رد المساعد.`);
    let reply, task = false, isErr = false;
    try {
      const r = await api.chat(msg, history, model || undefined, attachments.map((a) => a.id));
      reply = (r && r.reply) || "لم يرجع المساعد أي نص. حاول مرة أخرى.";
      task = r && r.intent === "task";
      if (r && r.session_id) { try { if (autoOn) await api.setAuto(r.session_id, true); await refresh(r.session_id); loadList(); } catch (err2) { handle(err2); } }
    } catch (err) {
      isErr = true; handle(err);
      reply = "تعذر الحصول على رد: " + (err && err.message ? err.message : "خطأ غير معروف");
    }
    setLog((l) => [...l, { role: "assistant", text: reply, error: isErr }]);
    setAttachments([]);
    setLastReply({ text: reply, task, error: isErr, n: Date.now() });
    setChatSay("رد المساعد: " + reply);
    setBusy(false);
    setTimeout(() => replyRef.current && replyRef.current.focus(), 200);
  };

  if (!health && !error) {
    return <main><p role="status">جاري التحميل...</p></main>;
  }

  if (needPw) {
    return (
      <main>
        <h1>خطة</h1>
        <form onSubmit={(e) => { e.preventDefault(); setPassword(pw); setNeedPw(false); setError(""); loadList(); loadModels(); }}>
          <label>كلمة المرور<input type="password" value={pw} onChange={(e) => setPw(e.target.value)} /></label>
          <button type="submit">دخول</button>
        </form>
        {error && <p role="alert" className="err">{error}</p>}
      </main>
    );
  }

  const working = session && ["planning", "exploring", "executing"].includes(session.status);

  return (
    <>
    <a className="skip" href="#req">انتقل إلى صندوق الطلب</a>
    <div className="sr-only" aria-live="polite" aria-atomic="true" role="status">{announce}</div>
    <div className="sr-only" aria-live="assertive" aria-atomic="true" role="alert">{chatSay}</div>
    <main id="main">
      <header>
        <h1>خطة: وكيل تخطيط واستكشاف بموافقتك</h1>
        {health && <p role="status" aria-live="polite" className="modelline"><strong>{modelLabel(health)}</strong></p>}
      </header>
      <section aria-labelledby="chat-h" className="chatbox">
        <h2 id="chat-h">المحادثة</h2>
        <form onSubmit={submit} className="chat">
          <label htmlFor="req">اكتب رسالتك</label>
          <textarea id="req" ref={inputRef} rows={3} value={text} onChange={(e) => setText(e.target.value)}
            onKeyDown={(e) => { if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) submit(e); }} />
          <button type="submit" disabled={busy}>أرسل</button>
          <div className="row controlsrow" role="group" aria-label="خيارات الرسالة">
            <button type="button" aria-label="أرفق ملفا أو صورة" onClick={() => fileRef.current && fileRef.current.click()} disabled={busy}>
              إرفاق ملف أو صورة
            </button>
            <input type="file" ref={fileRef} multiple accept=".txt,.md,.csv,.json,.log,.pdf,.docx,image/*"
              style={{ display: "none" }} onChange={(e) => addFiles(Array.from(e.target.files || []))} aria-hidden="true" tabIndex={-1} />
            <button type="button" ref={modelBtnRef} aria-haspopup="dialog" aria-expanded={modelOpen}
              aria-label={model ? `النموذج: ${modelLabelOf(model)}. اضغط لتغيير النموذج` : "اختيار النموذج"}
              onClick={openModels} disabled={busy || modelList.length === 0}>
              النموذج{model ? `: ${modelLabelOf(model)}` : ""}
            </button>
            <button type="button" className={autoOn ? "auto on" : "auto"} aria-pressed={autoOn}
              aria-label={autoOn ? "تنفيذ تلقائي: مفعّل" : "تنفيذ تلقائي: متوقف"} onClick={toggleAuto} disabled={busy}>
              تنفيذ تلقائي
            </button>
          </div>
        </form>
        {modelErr && <p role="alert" className="err">{modelErr} <button type="button" onClick={loadModels}>إعادة المحاولة</button></p>}
        {attachments.length > 0 && (
          <ul className="chips" aria-label="المرفقات الحالية">
            {attachments.map((a) => (
              <li key={a.id}>{a.kind === "image" ? "صورة" : "ملف"}: {a.filename}{a.kind === "text" ? ` (${a.chars} حرفا)` : ""}
                <button type="button" aria-label={`أزل المرفق ${a.filename}`} onClick={() => removeAttachment(a.id)}>إزالة</button>
              </li>
            ))}
          </ul>
        )}
        {busy && <p role="status">المساعد يفكر...</p>}
        {lastReply && (
          <div className="lastreply">
            <p ref={replyRef} tabIndex={-1} id="last-reply">رد المساعد: {lastReply.text}{lastReply.task ? " (تم التحويل إلى وكيل التخطيط، الخطة في الأسفل)" : ""}</p>
          </div>
        )}
        <div className="row">
          <button type="button" onClick={copyChat} disabled={!log.length}>انسخ المحادثة</button>
          <button type="button" onClick={exportChat} disabled={!log.length}>تصدير المحادثة كملف نصي</button>
          <button type="button" onClick={shareChat} disabled={!log.length}>شارك المحادثة</button>
        </div>
        {note && <p role="status">{note}</p>}
        <h3>سجل المحادثة</h3>
        {log.length === 0 && <p>لا توجد رسائل بعد. اسألني أي سؤال وأجيبك، أو اطلب خطة وسأحولها إلى وكيل التخطيط.</p>}
        <ol className="chatlog">
          {log.map((m, i) => (
            <li key={i}>{m.role === "user" ? "أنت: " : "المساعد: "}{m.text}</li>
          ))}
        </ol>
      </section>
      {error && <p role="alert" className="err">{error}</p>}
      <div className="status">
        {session && <p ref={statusRef}>حالة الجلسة: {STATUS_AR[session.status] || session.status}{session.error ? ` — ${session.error}` : ""}</p>}
        {session && session.auto_execute && <p role="status" className="autobadge">التنفيذ التلقائي مفعّل لهذه الجلسة.</p>}
      </div>
      {session && (
        <div className="controls row">
          {["exploring", "executing"].includes(session.status) && <button disabled={busy} onClick={act(() => api.pause(session.id))} aria-label="أوقف الجلسة مؤقتا">أوقف الجلسة</button>}
          {session.status === "paused" && <button disabled={busy} onClick={act(() => api.resume(session.id))} aria-label="استأنف الجلسة الموقوفة">استأنف الجلسة</button>}
        </div>
      )}
      {session && <ApprovalBar session={session} busy={busy} onApprove={act(api.approve)} onReject={act(api.rejectApproval)} />}
      {session ? (
        <div className="layout">
          <div className="side"><PlanPanel modelText={health ? modelLabel(health) : ""} session={session} busy={busy || working}
            onEdit={(steps) => act(() => api.editPlan(session.id, steps))()}
            onRegenerate={(f) => act(() => api.regenerate(session.id, f))()}
            onReject={act(() => api.rejectPlan(session.id))}
            onExplore={act(() => api.explore(session.id))} /></div>
          <div className="main-col">
            <NotesPanel session={session} onChange={() => refresh(session.id)} />
            <MapPanel notes={session.notes} />
            <AuditPanel audit={session.audit} />
          </div>
        </div>
      ) : (
        <section>
          <h2>جلسات سابقة</h2>
          <ul role="list">{sessions.map((s) => <li key={s.id}><button onClick={() => refresh(s.id)}>{s.request.slice(0, 60)} ({STATUS_AR[s.status] || s.status})</button></li>)}</ul>
        </section>
      )}
      {session && <button onClick={() => setSession(null)}>جلسة جديدة / السجل</button>}
      {modelOpen && (
        <div className="backdrop" onClick={closeModels}>
          <div role="dialog" aria-modal="true" aria-label="اختيار النموذج" className="modeldlg"
            onClick={(e) => e.stopPropagation()}
            onKeyDown={(e) => { if (e.key === "Escape") closeModels(); }}>
            <h2 id="modeldlg-h">اختر النموذج</h2>
            <ul role="listbox" aria-label="النماذج المتاحة" className="modellist">
              {modelList.map((m, i) => (
                <li key={m.id}>
                  <button type="button" id={i === 0 ? "modeldlg-first" : undefined} role="option"
                    aria-selected={m.id === model} onClick={() => pickModel(m.id)}>
                    {m.name} ({m.id}){m.vision ? " — يقرأ الصور" : ""}{m.id === model ? " — المختار حاليا" : ""}
                  </button>
                </li>
              ))}
            </ul>
            <div className="modeldlg-actions">
              <button type="button" aria-label="تحديث قائمة النماذج" aria-disabled={modelsBusy}
                className={modelsBusy ? "is-disabled" : undefined}
                onClick={() => { if (modelsBusy) return; loadModels({ announce: true }); }}>تحديث</button>
              <button type="button" onClick={closeModels}>إغلاق</button>
            </div>
          </div>
        </div>
      )}
    </main>
    </>
  );
}
