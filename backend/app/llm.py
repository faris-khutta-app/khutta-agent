"""Swappable LLM layer. Choose the provider with LLM_PROVIDER: mock | ollama | openai.

The `openai` provider talks to any OpenAI-compatible endpoint (default: Venice).
The API key is read ONLY from the VENICE_API_KEY environment variable, server-side;
it is never sent to the frontend.
"""
import json
import re
import time

import httpx

from .config import settings

MSG_TIMEOUT = ("انتهت مهلة الاتصال بالنموذج. قد يكون الخادم نائما (الخطة المجانية تنام بعد فترة خمول)، "
               "انتظر دقيقة ثم حاول مجددا.")
MSG_RATE_LIMIT = "طلبات كثيرة خلال وقت قصير. انتظر قليلا ثم أعد المحاولة."
MSG_BALANCE = ("رصيد النموذج لا يكفي لإتمام الطلب. حد هذا المفتاح دولار واحد في الشهر، "
               "فيتوقف عند بلوغ الحد حتى بداية الشهر التالي أو حتى يُرفع الحد من لوحة Venice.")
MSG_AUTH = "مفتاح الاتصال بالنموذج غير صالح أو غير موجود."
MSG_UNAVAILABLE = "تعذر الاتصال بالنموذج حاليا."


class LLMError(Exception):
    def __init__(self, message: str, kind: str = "unavailable"):
        super().__init__(message)
        self.kind = kind


def chat(messages: list[dict], tools: list[dict] | None = None, json_mode: bool = False,
         model: str | None = None) -> dict:
    """Return {"content": str, "tool_calls": [{"name": str, "arguments": dict}]}.
    `tools` uses the OpenAI function-calling schema. `model` overrides LLM_MODEL for this call."""
    p = settings.llm_provider
    if p == "ollama":
        return _ollama(messages, tools, json_mode)
    if p == "openai":
        return _openai(messages, tools, json_mode, model or settings.llm_model)
    if p == "mock":
        return {"content": "", "tool_calls": []}
    raise LLMError(f"LLM_PROVIDER غير معروف: {p}")


def _http_error(e: httpx.HTTPStatusError) -> LLMError:
    code = e.response.status_code
    body = (e.response.text or "")[:300].lower()
    if code == 402 or "insufficient" in body or "balance" in body:
        return LLMError(MSG_BALANCE, "balance")
    if code == 429:
        return LLMError(MSG_RATE_LIMIT, "rate_limit")
    if code in (401, 403):
        return LLMError(MSG_AUTH, "auth")
    return LLMError(f"{MSG_UNAVAILABLE} (رمز {code})", "unavailable")


def _ollama(messages, tools, json_mode):
    body = {"model": settings.llm_model, "messages": messages, "stream": False}
    if tools:
        body["tools"] = tools
    if json_mode:
        body["format"] = "json"
    try:
        r = httpx.post(f"{settings.ollama_base_url}/api/chat", json=body, timeout=300)
        r.raise_for_status()
    except httpx.TimeoutException:
        raise LLMError(MSG_TIMEOUT, "timeout")
    except httpx.HTTPError as e:
        raise LLMError(f"تعذر الاتصال بـ Ollama: {e}")
    msg = r.json().get("message", {})
    calls = [{"name": c["function"]["name"], "arguments": c["function"].get("arguments") or {}}
             for c in msg.get("tool_calls", []) or []]
    return {"content": msg.get("content", ""), "tool_calls": calls}


def _openai(messages, tools, json_mode, model):
    body = {"model": model, "messages": messages}
    if tools:
        body["tools"] = tools
    if json_mode:
        body["response_format"] = {"type": "json_object"}
    key = settings.venice_api_key
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    try:
        r = httpx.post(f"{settings.openai_base_url}/chat/completions", json=body, headers=headers, timeout=300)
        r.raise_for_status()
    except httpx.HTTPStatusError as e:
        raise _http_error(e)
    except httpx.TimeoutException:
        raise LLMError(MSG_TIMEOUT, "timeout")
    except httpx.HTTPError:
        raise LLMError(MSG_UNAVAILABLE, "unavailable")
    msg = r.json()["choices"][0]["message"]
    calls = []
    for c in msg.get("tool_calls") or []:
        args = c["function"].get("arguments") or "{}"
        try:
            args = json.loads(args) if isinstance(args, str) else args
        except ValueError:
            args = {}
        calls.append({"name": c["function"]["name"], "arguments": args})
    return {"content": strip_reasoning(msg.get("content") or ""), "tool_calls": calls}


def strip_reasoning(text: str) -> str:
    """Remove <think>...</think> blocks some reasoning models (Qwen, DeepSeek) put in the content."""
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.S | re.I)
    text = re.sub(r"^.*?</think>", "", text, flags=re.S | re.I)  # opening tag missing
    return text.strip()


def extract_json(text: str):
    """Pull the first JSON object out of a model reply (handles ``` fences)."""
    text = text.strip()
    fence = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    if fence:
        text = fence.group(1).strip()
    start = text.find("{")
    end = text.rfind("}")
    if start == -1 or end == -1:
        raise LLMError("الرد ليس JSON")
    try:
        return json.loads(text[start:end + 1])
    except ValueError as e:
        raise LLMError(f"JSON غير صالح: {e}")


# ---------------------------------------------------------------- model catalog
_MODELS_TTL = 60  # seconds; short cache so the picker sees provider changes quickly
_models_cache = {"ts": 0.0, "data": None}
# name/id markers of non-standard (unrestricted) models
_BLOCKED_WORDS = ("uncensored", "abliterated", "abliteration", "no-safety", "nosafety",
                  "heretic", "unfiltered", "unrestricted", "nsfw", "dolphin")
# providers/orgs whose catalog line is unrestricted fine-tunes or roleplay systems
_BLOCKED_ORGS = ("olafangensan", "aion-labs", "abliteration", "cognitivecomputations",
                 "thedrummer", "sao10k")
# same markers anywhere in the provider's own description text
_BLOCKED_DESC = ("uncensored", "unfiltered", "no safety")


def _blocked(m: dict) -> bool:
    """Non-standard models never leave the server: filtered here and in resolve_model.
    Uses the provider metadata flag, traits, org, name and description."""
    spec = m.get("model_spec") or {}
    mid = str(m.get("id", ""))
    name = str(spec.get("name") or "")
    hay = f"{mid} {name}".lower()
    if any(w in hay for w in _BLOCKED_WORDS):
        return True
    if any(mid.lower().startswith(org) for org in _BLOCKED_ORGS):
        return True
    traits = " ".join(str(t) for t in (spec.get("traits") or [])).lower()
    if "uncensored" in traits:
        return True
    desc = str(spec.get("description") or "").lower()
    if any(w in desc for w in _BLOCKED_DESC):
        return True
    raw = json.dumps(m).lower()
    return bool(re.search(r'"uncensored"\s*:\s*true', raw))


def _vision(m: dict) -> bool:
    """Whether a model can see images, from provider metadata with name fallbacks."""
    spec = m.get("model_spec") or {}
    caps = spec.get("capabilities") or {}
    for k in ("vision", "supportsVision", "supports_vision", "multimodal"):
        if caps.get(k) is True:
            return True
    mid = str(m.get("id", "")).lower()
    name = str(spec.get("name") or "").lower()
    hay = mid + " " + name
    return any(w in hay for w in ("vision", "pixtral", "gemma-3", "gpt-4o", "-vl-", " vl ")) or mid.endswith("-vl")


def list_models(force: bool = False) -> list[dict]:
    """Text/chat models from the provider as [{id, name, vision}], lightly cached."""
    now = time.time()
    if not force and _models_cache["data"] is not None and now - _models_cache["ts"] < _MODELS_TTL:
        return _models_cache["data"]
    try:
        r = httpx.get(f"{settings.openai_base_url}/models", params={"type": "text"},
                      headers={"Authorization": f"Bearer {settings.venice_api_key}"}, timeout=30)
        r.raise_for_status()
    except httpx.HTTPStatusError as e:
        raise _http_error(e)
    except httpx.TimeoutException:
        raise LLMError(MSG_TIMEOUT, "timeout")
    except httpx.HTTPError:
        raise LLMError(MSG_UNAVAILABLE, "unavailable")
    out = []
    for m in r.json().get("data", []):
        if _blocked(m):
            continue
        mid = str(m.get("id", "")).strip()
        if not mid:
            continue
        name = str((m.get("model_spec") or {}).get("name") or mid)
        out.append({"id": mid, "name": name, "vision": _vision(m)})
    out.sort(key=lambda x: x["name"].lower())
    _models_cache["ts"] = now
    _models_cache["data"] = out
    return out


def pick_vision_model(requested: str | None) -> tuple[str, str | None]:
    """The model to answer an image message: the requested one when it can see, otherwise the
    default when it can see, otherwise any vision-capable model. Returns (model_id, note)."""
    models = list_models()
    by_id = {m["id"]: m for m in models}
    requested = (requested or "").strip()
    if requested and requested in by_id:
        if by_id[requested].get("vision"):
            return requested, None
    elif not requested:
        requested = settings.llm_model
        if requested in by_id and by_id[requested].get("vision"):
            return requested, None
    visions = [m for m in models if m.get("vision")]
    if not visions:
        raise LLMError("لا يوجد نموذج يدعم قراءة الصور حاليا. أرفق النص فقط أو حاول لاحقا.", "unavailable")
    # prefer light vision models first: the key has a $1/month cap
    LIGHT = ("llama", "qwen", "gemma", "mistral", "pixtral", "gemini", "gpt-4o-mini", "deepseek")
    chosen = next((m for w in LIGHT for m in visions if w in m["id"].lower()), visions[0])
    return chosen["id"], f"النموذج المختار لا يقرأ الصور، فأجاب عنها نموذج {chosen['name']}."


def resolve_model(requested: str | None) -> str:
    """The model a session may use: the default, or a requested id that is on the allowed list."""
    if not requested or not str(requested).strip():
        return settings.llm_model
    requested = str(requested).strip()[:120]
    if any(w in requested.lower() for w in _BLOCKED_WORDS):
        raise LLMError("النموذج المطلوب غير متاح.", "unavailable")
    if requested in {m["id"] for m in list_models()}:
        return requested
    raise LLMError("النموذج المطلوب غير متاح.", "unavailable")
