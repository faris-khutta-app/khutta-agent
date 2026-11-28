import React from "react";

export default function ApprovalBar({ session, busy, onApprove, onReject }) {
  const ap = session.approval;
  if (!ap || session.status !== "awaiting_approval") return null;
  return (
    <section className="approval" aria-labelledby="approval-heading">
      <h2 id="approval-heading" tabIndex={-1}>موافقتك مطلوبة قبل التنفيذ</h2>
      <ol className="steps" aria-label="ما سيتم تنفيذه">{ap.actions.map((x) => <li key={x.step_id}>{x.title}. الأداة {x.tool}. {Object.entries(x.args).map(([k, v]) => `${k}: ${String(v).slice(0, 120)}`).join("، ")}</li>)}</ol>
      <p>لن يُنفَّذ أي شيء إلا إذا ضغطت «موافق، نفّذ». يمكنك أيضا تعديل الخطة أو رفضها أو إعادة توليدها من لوحة الخطة.</p>
      <div className="row">
        <button className="primary" disabled={busy} onClick={() => onApprove(ap.id)} aria-label="موافق، نفّذ الخطوات الموضحة في الملخص أعلاه">موافق، نفّذ</button>
        <button disabled={busy} onClick={() => onReject(ap.id)} aria-label="ارفض التنفيذ ولا تنفذ أي شيء">ارفض</button>
      </div>
    </section>
  );
}
