"""Swappable LLM layer. Choose the provider with LLM_PROVIDER: mock | ollama | openai."""
import json
import re

import httpx

from .config import settings


class LLMError(Exception):
    pass


def chat(messages: list[dict], tools: list[dict] | None = None, json_mode: bool = False) -> dict:
    """Return {"content": str, "tool_calls": [{"name": str, "arguments": dict}]}.
    `tools` uses the OpenAI function-calling schema."""
    p = settings.llm_provider
    if p == "ollama":
        return _ollama(messages, tools, json_mode)
    if p == "openai":
        return _openai(messages, tools, json_mode)
    if p == "mock":
        return {"content": "", "tool_calls": []}
    raise LLMError(f"LLM_PROVIDER غير معروف: {p}")


def _ollama(messages, tools, json_mode):
    body = {"model": settings.llm_model, "messages": messages, "stream": False}
    if tools:
        body["tools"] = tools
    if json_mode:
        body["format"] = "json"
    try:
        r = httpx.post(f"{settings.ollama_base_url}/api/chat", json=body, timeout=300)
        r.raise_for_status()
    except httpx.HTTPError as e:
        raise LLMError(f"تعذر الاتصال بـ Ollama: {e}")
    msg = r.json().get("message", {})
    calls = [{"name": c["function"]["name"], "arguments": c["function"].get("arguments") or {}}
             for c in msg.get("tool_calls", []) or []]
    return {"content": msg.get("content", ""), "tool_calls": calls}


def _openai(messages, tools, json_mode):
    body = {"model": settings.llm_model, "messages": messages}
    if tools:
        body["tools"] = tools
    if json_mode:
        body["response_format"] = {"type": "json_object"}
    headers = {"Authorization": f"Bearer {settings.openai_api_key}"} if settings.openai_api_key else {}
    try:
        r = httpx.post(f"{settings.openai_base_url}/chat/completions", json=body, headers=headers, timeout=300)
        r.raise_for_status()
    except httpx.HTTPStatusError as e:
        raise LLMError(f"رفض مزود النموذج الطلب (رمز {e.response.status_code}): {e.response.text[:160]}")
    except httpx.HTTPError as e:
        raise LLMError(f"تعذر الاتصال بواجهة النموذج: {e}")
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
