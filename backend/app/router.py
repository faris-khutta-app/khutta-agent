"""Front-door chat: the model reads each message first and decides chat vs task."""
import re

from . import llm

ROUTER_SYSTEM = (
    "أنت مساعد عربي ودود داخل تطبيق «خطة». اقرأ رسالة المستخدم وقرر:\n"
    "- chat: سؤال أو حديث أو طلب شرح أو معلومة عامة. أجب أنت مباشرة بالعربية بإيجاز ووضوح.\n"
    "- task: طلب يحتاج تخطيطا أو بحثا أو استكشافا أو تنفيذ عدة خطوات (مثل تخطيط رحلة، تجميع معلومات، "
    "إعداد خطة عمل). في هذه الحالة اكتب جملة قصيرة تقول إنك ستحوله إلى وكيل التخطيط ليجهز خطة للموافقة.\n"
    'أعد JSON فقط بهذا الشكل: {"intent":"chat" أو "task","reply":"النص"}'
)

TASK_WORDS = ("خطط", "خطة", "جهز", "رتب", "ابحث", "استكشف", "حلل", "اعمل", "أعد", "نظم", "احجز", "جدول", "سوّ", "سو ")


def heuristic(message: str) -> str:
    m = message.strip()
    if any(w in m for w in TASK_WORDS) and not m.endswith(("?", "؟")):
        return "task"
    return "chat"


def route(message: str, history: list[dict], model: str | None = None, images: list[dict] | None = None) -> dict:
    """Return {"intent","reply","fallback"}. Never raises; falls back to a keyword rule.
    `images` are {"media": mime, "b64": base64 data} passed to a vision-capable model."""
    msgs = [{"role": "system", "content": ROUTER_SYSTEM}]
    for h in history[-8:]:
        if h.get("role") in ("user", "assistant") and isinstance(h.get("content"), str):
            msgs.append({"role": h["role"], "content": h["content"][:2000]})
    if images:
        parts = [{"type": "text", "text": message}]
        for im in images:
            parts.append({"type": "image_url", "image_url": {"url": f"data:{im['media']};base64,{im['b64']}"}})
        msgs.append({"role": "user", "content": parts})
    else:
        msgs.append({"role": "user", "content": message})
    try:
        kw = {"model": model} if model else {}
        data = llm.extract_json(llm.chat(msgs, json_mode=True, **kw)["content"])
        intent = data.get("intent")
        reply = str(data.get("reply") or "").strip()
        if intent not in ("chat", "task") or not reply:
            raise llm.LLMError("رد غير صالح")
        return {"intent": intent, "reply": reply, "fallback": False}
    except Exception as exc:
        why = str(exc)[:140]
        intent = heuristic(message)
        reply = (f"النموذج اللغوي غير متاح الآن ({why}). سأحولك إلى وكيل التخطيط بخطة احتياطية." if intent == "task"
                 else f"النموذج اللغوي غير متاح الآن أو في الوضع التجريبي ({why}). لا أستطيع الإجابة عن الأسئلة. "
                      "إن أردت خطة اكتب طلبك مثل: خطط لي رحلة.")
        return {"intent": intent, "reply": reply, "fallback": True}
