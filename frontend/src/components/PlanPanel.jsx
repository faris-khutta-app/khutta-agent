import React, { useMemo, useState } from "react";
import ReactFlow, { Background, Controls, MarkerType } from "reactflow";

const STATUS_AR = { pending: "قيد الانتظار", done: "تمت", error: "فشلت", skipped: "تم تخطيها" };
const COLORS = { pending: "#e2e8f0", done: "#bbf7d0", error: "#fecaca", skipped: "#fde68a" };

function layout(steps) {
  const depth = {};
  const byId = Object.fromEntries(steps.map((s) => [s.id, s]));
  const d = (s) => {
    if (depth[s.id] !== undefined) return depth[s.id];
    depth[s.id] = 0;
    depth[s.id] = s.depends_on.length ? 1 + Math.max(...s.depends_on.map((x) => d(byId[x]))) : 0;
    return depth[s.id];
  };
  steps.forEach(d);
  const perLevel = {};
  const nodes = steps.map((s) => {
    const lvl = depth[s.id];
    const idx = (perLevel[lvl] = (perLevel[lvl] || 0) + 1) - 1;
    return {
      id: String(s.id),
      position: { x: idx * 240, y: lvl * 110 },
      data: { label: `${s.id}. ${s.title}\n${s.kind === "execute" ? "تنفيذ" : "استكشاف"} · ${STATUS_AR[s.status] || s.status}` },
      style: { background: COLORS[s.status] || "#fff", border: s.kind === "execute" ? "2px solid #b45309" : "1px solid #64748b",
               borderRadius: 8, padding: 8, width: 210, whiteSpace: "pre-line", fontSize: 13, direction: "rtl" },
    };
  });
  const edges = steps.flatMap((s) => s.depends_on.map((p) => ({
    id: `${p}-${s.id}`, source: String(p), target: String(s.id), markerEnd: { type: MarkerType.ArrowClosed },
  })));
  return { nodes, edges };
}

export default function PlanPanel({ modelText, session, busy, onEdit, onRegenerate, onReject, onExplore }) {
  const plan = session.plan;
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState("");
  const [feedback, setFeedback] = useState("");
  const [err, setErr] = useState("");
  const graph = useMemo(() => (plan ? layout(plan.steps) : { nodes: [], edges: [] }), [plan]);
  const editable = ["plan_ready", "awaiting_approval", "rejected", "failed", "done"].includes(session.status);

  if (!plan) return <section aria-label="الخطة"><h2>الخطة</h2><p>لا توجد خطة بعد.</p></section>;

  const removeStep = (id) => {
    const keep = plan.steps.filter((s) => s.id !== id);
    const remap = (old) => keep.findIndex((s) => s.id === old) + 1;
    const raw = keep.map(({ title, description, tool, args, depends_on }) => ({
      title, description, tool, args, depends_on: depends_on.filter((d) => d !== id).map(remap),
    }));
    return onEdit(raw);
  };
  const startEdit = () => {
    setDraft(JSON.stringify(plan.steps.map(({ title, description, tool, args, depends_on }) => ({ title, description, tool, args, depends_on })), null, 2));
    setEditing(true); setErr("");
  };
  const saveEdit = async () => {
    try { await onEdit(JSON.parse(draft)); setEditing(false); setErr(""); } catch (e) { setErr(e.message); }
  };

  return (
    <section aria-label="الخطة">
      <h2>الخطة (الإصدار {plan.version}){plan.status === "rejected" ? " - مرفوضة" : ""}</h2>
      {modelText && <p role="status">{modelText}</p>}
      <ol className="steps" aria-label="خطوات الخطة">
        {plan.steps.map((s) => (
          <li key={s.id}>
            <strong>{s.title}</strong> — {s.kind === "execute" ? "تنفيذية (تحتاج موافقتك)" : "استكشافية"} — الأداة {s.tool} — {STATUS_AR[s.status] || s.status}
            {s.depends_on.length ? ` — تعتمد على: ${s.depends_on.join("، ")}` : ""}
            {s.error ? ` — خطأ: ${s.error}` : ""}
            {editable && plan.steps.length > 1 && (
              <button disabled={busy} onClick={() => removeStep(s.id)} aria-label={`احذف الخطوة ${s.id}: ${s.title}`}>احذف الخطوة</button>
            )}
          </li>
        ))}
      </ol>
      <div className="flow" aria-hidden="true" inert="" data-note="المخطط للمبصرين فقط؛ القائمة المرقمة أعلاه تحتوي نفس المعلومات نصيا">
        <ReactFlow nodes={graph.nodes} edges={graph.edges} fitView nodesFocusable={false} edgesFocusable={false} elementsSelectable={false} nodesDraggable={false} nodesConnectable={false} proOptions={{ hideAttribution: true }}>
          <Background /><Controls showInteractive={false} />
        </ReactFlow>
      </div>
      {session.status === "plan_ready" && <button disabled={busy} onClick={onExplore} aria-label="ابدأ مرحلة الاستكشاف (قراءة وبحث فقط، بدون تنفيذ)">ابدأ الاستكشاف</button>}
      {editable && !editing && (
        <div className="row">
          <button disabled={busy} onClick={startEdit} aria-label="عدّل الخطة يدويا (متقدم)">عدّل الخطة (متقدم)</button>
          <button disabled={busy} onClick={onReject} aria-label="ارفض هذه الخطة">ارفض الخطة</button>
          <label>ملاحظة لإعادة التوليد
            <input value={feedback} onChange={(e) => setFeedback(e.target.value)} />
          </label>
          <button disabled={busy} onClick={() => onRegenerate(feedback)} aria-label="أعد توليد الخطة مع الملاحظة المكتوبة">أعد توليد الخطة</button>
        </div>
      )}
      {editing && (
        <div>
          <label>عدّل خطوات الخطة (JSON)
            <textarea dir="ltr" rows={12} value={draft} onChange={(e) => setDraft(e.target.value)} />
          </label>
          {err && <p role="alert" className="err">{err}</p>}
          <button onClick={saveEdit}>احفظ الخطة</button>
          <button onClick={() => setEditing(false)}>إلغاء</button>
        </div>
      )}
    </section>
  );
}
