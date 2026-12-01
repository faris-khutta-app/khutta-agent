const BASE = import.meta.env.VITE_API_BASE || "";

export const getPassword = () => localStorage.getItem("khutta_pw") || "";
export const setPassword = (p) => localStorage.setItem("khutta_pw", p);

async function call(method, path, body) {
  const res = await fetch(BASE + path, {
    method,
    headers: { "Content-Type": "application/json", "X-Access-Password": getPassword() },
    body: body ? JSON.stringify(body) : undefined,
  });
  if (res.status === 401) throw Object.assign(new Error("كلمة المرور مطلوبة أو غير صحيحة"), { auth: true });
  if (!res.ok) {
    let msg = res.statusText;
    try { const j = await res.json(); msg = typeof j.detail === "string" ? j.detail : JSON.stringify(j.detail); } catch {}
    throw new Error(msg);
  }
  if (res.status === 204) return null;
  const ct = res.headers.get("content-type") || "";
  return ct.includes("json") ? res.json() : res.text();
}

export const api = {
  models: (refresh) => call("GET", "/api/models" + (refresh ? "?refresh=1" : "")),
  health: () => call("GET", "/api/health"),
  sessions: () => call("GET", "/api/sessions"),
  chat: (message, history, model, attachments) => call("POST", "/api/chat", { message, history, model, attachments }),
  create: (request, model, autoExecute) => call("POST", "/api/sessions", { request, model, auto_execute: autoExecute }),
  attach: async (file) => {
    const fd = new FormData();
    fd.append("file", file);
    const res = await fetch(BASE + "/api/attachments", { method: "POST", headers: { "X-Access-Password": getPassword() }, body: fd });
    if (res.status === 401) throw Object.assign(new Error("كلمة المرور مطلوبة أو غير صحيحة"), { auth: true });
    if (!res.ok) {
      let msg = res.statusText;
      try { const j = await res.json(); msg = typeof j.detail === "string" ? j.detail : JSON.stringify(j.detail); } catch {}
      throw new Error(msg);
    }
    return res.json();
  },
  setAuto: (id, enabled) => call("POST", `/api/sessions/${id}/auto`, { enabled }),
  get: (id) => call("GET", `/api/sessions/${id}`),
  editPlan: (id, steps, title) => call("PUT", `/api/sessions/${id}/plan`, { steps, title }),
  regenerate: (id, feedback) => call("POST", `/api/sessions/${id}/plan/regenerate`, { feedback }),
  rejectPlan: (id) => call("POST", `/api/sessions/${id}/plan/reject`),
  explore: (id) => call("POST", `/api/sessions/${id}/explore`),
  pause: (id) => call("POST", `/api/sessions/${id}/pause`),
  resume: (id) => call("POST", `/api/sessions/${id}/resume`),
  approve: (aid) => call("POST", `/api/approvals/${aid}/approve`),
  rejectApproval: (aid) => call("POST", `/api/approvals/${aid}/reject`),
  addNote: (id, note) => call("POST", `/api/sessions/${id}/notes`, note),
  editNote: (nid, patch) => call("PATCH", `/api/notes/${nid}`, patch),
  deleteNote: (nid) => call("DELETE", `/api/notes/${nid}`),
  exportNotes: (id, format) => call("GET", `/api/sessions/${id}/notes/export?format=${format}`),
};
