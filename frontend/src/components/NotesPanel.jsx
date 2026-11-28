import React, { useState } from "react";
import { api } from "../api.js";

const KIND_AR = { search: "بحث", page: "صفحة", document: "مستند", place: "مكان", result: "نتيجة تنفيذ", error: "خطأ", manual: "يدوية" };

function Note({ n, onChange }) {
  const [edit, setEdit] = useState(false);
  const [title, setTitle] = useState(n.title);
  const [content, setContent] = useState(n.content);
  const [source, setSource] = useState(n.source || "");
  const save = async () => { await api.editNote(n.id, { title, content, source }); setEdit(false); onChange(); };
  const del = async () => { await api.deleteNote(n.id); onChange(); };
  if (edit) {
    return (
      <li>
        <label>العنوان<input value={title} onChange={(e) => setTitle(e.target.value)} /></label>
        <label>المحتوى<textarea rows={5} value={content} onChange={(e) => setContent(e.target.value)} /></label>
        <label>المصدر<input dir="ltr" value={source} onChange={(e) => setSource(e.target.value)} /></label>
        <button onClick={save}>احفظ</button><button onClick={() => setEdit(false)}>إلغاء</button>
      </li>
    );
  }
  return (
    <li>
      <h3>{n.title} <small>({KIND_AR[n.kind] || n.kind})</small></h3>
      <pre className="note">{n.content}</pre>
      {n.source && <p>المصدر: <span dir="ltr">{n.source}</span></p>}
      <button onClick={() => setEdit(true)} aria-label={`عدّل الملاحظة ${n.title}`}>عدّل</button>
      <button onClick={del} aria-label={`احذف الملاحظة ${n.title}`}>احذف</button>
    </li>
  );
}

export default function NotesPanel({ session, onChange }) {
  const [title, setTitle] = useState("");
  const [content, setContent] = useState("");
  const add = async (e) => {
    e.preventDefault();
    if (!title.trim()) return;
    await api.addNote(session.id, { title, content });
    setTitle(""); setContent(""); onChange();
  };
  const download = async (format) => {
    const data = await api.exportNotes(session.id, format);
    const text = format === "json" ? JSON.stringify(data, null, 2) : data;
    const url = URL.createObjectURL(new Blob([text], { type: format === "json" ? "application/json" : "text/markdown" }));
    const a = document.createElement("a");
    a.href = url; a.download = `notes-${session.id}.${format === "json" ? "json" : "md"}`; a.click();
    URL.revokeObjectURL(url);
  };
  return (
    <section aria-label="لوحة الملاحظات">
      <h2>الملاحظات ({session.notes.length})</h2>
      <div className="row">
        <button onClick={() => download("md")}>صدّر الملاحظات (Markdown)</button>
        <button onClick={() => download("json")}>صدّر الملاحظات (JSON)</button>
      </div>
      <ul className="notes" role="list" aria-label="قائمة الملاحظات">{session.notes.map((n) => <Note key={n.id + n.updated_at} n={n} onChange={onChange} />)}</ul>
      <form onSubmit={add}>
        <h3>أضف ملاحظة</h3>
        <label>العنوان<input value={title} onChange={(e) => setTitle(e.target.value)} /></label>
        <label>المحتوى<textarea rows={3} value={content} onChange={(e) => setContent(e.target.value)} /></label>
        <button type="submit">أضف</button>
      </form>
    </section>
  );
}
