import React from "react";

const TYPE_AR = {
  session_created: "إنشاء الجلسة", plan_generation_started: "بدء توليد الخطة", plan_generated: "تم توليد الخطة",
  plan_edited: "تعديل الخطة", plan_rejected: "رفض الخطة", exploration_started: "بدء الاستكشاف",
  step_started: "بدء خطوة", step_finished: "انتهاء خطوة", step_skipped: "تخطي خطوة", tool_call: "استدعاء أداة",
  tool_result: "نتيجة أداة", tool_error: "خطأ أداة", approval_requested: "طلب موافقة", approval_granted: "تمت الموافقة",
  approval_rejected: "رُفضت الموافقة", approval_superseded: "أُلغيت الموافقة", pause_requested: "طلب إيقاف", paused: "أُوقفت الجلسة",
  resumed: "استُؤنفت الجلسة", session_done: "اكتملت الجلسة", session_failed: "فشلت الجلسة", execution_blocked: "تنفيذ محجوب",
  note_added: "إضافة ملاحظة", note_edited: "تعديل ملاحظة", note_deleted: "حذف ملاحظة",
};

export default function AuditPanel({ audit }) {
  return (
    <details>
      <summary>سجل التدقيق ({audit.length})</summary>
      <ol className="audit" aria-label="سجل التدقيق">
        {audit.map((a) => (
          <li key={a.id}>
            <time dateTime={a.ts}>{new Date(a.ts).toLocaleTimeString("ar")}</time> — {TYPE_AR[a.type] || a.type}
            {a.tool ? ` — ${a.tool}` : ""}
            <code dir="ltr"> {JSON.stringify(a.detail)}</code>
          </li>
        ))}
      </ol>
    </details>
  );
}
