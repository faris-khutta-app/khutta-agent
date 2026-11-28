"""Read-only exploration tools: web search, page reading, document analysis, geocoding."""
import os
import re

import httpx
from bs4 import BeautifulSoup

from ..security import PolicyError, check_public_url, resolve_allowed_path
from .registry import tool

UA = {"User-Agent": "Mozilla/5.0 (compatible; KhuttaAgent/1.0)"}


@tool("web_search", "بحث في الويب وإرجاع قائمة نتائج (عنوان ورابط ومقتطف).",
      {"type": "object", "properties": {"query": {"type": "string"}, "limit": {"type": "integer"}},
       "required": ["query"]})
def web_search(args: dict) -> dict:
    q, limit = args.get("query", "").strip(), int(args.get("limit") or 5)
    if not q:
        raise ValueError("query مطلوب")
    r = httpx.post("https://html.duckduckgo.com/html/", data={"q": q}, headers=UA, timeout=20, follow_redirects=True)
    r.raise_for_status()
    soup = BeautifulSoup(r.text, "html.parser")
    results = []
    for a in soup.select("a.result__a")[:limit]:
        url = a.get("href", "")
        m = re.search(r"uddg=([^&]+)", url)
        if m:
            from urllib.parse import unquote
            url = unquote(m.group(1))
        sn = a.find_parent(class_="result")
        snippet = sn.select_one(".result__snippet").get_text(" ", strip=True) if sn and sn.select_one(".result__snippet") else ""
        results.append({"title": a.get_text(" ", strip=True), "url": url, "snippet": snippet})
    return {"summary": f"{len(results)} نتيجة للبحث: {q}", "results": results,
            "source": "https://duckduckgo.com/?q=" + q.replace(" ", "+")}


@tool("read_page", "قراءة صفحة ويب عامة واستخراج النص الرئيسي.",
      {"type": "object", "properties": {"url": {"type": "string"}}, "required": ["url"]})
def read_page(args: dict) -> dict:
    url = check_public_url(args.get("url", ""))
    r = httpx.get(url, headers=UA, timeout=20, follow_redirects=True)
    r.raise_for_status()
    soup = BeautifulSoup(r.text, "html.parser")
    for t in soup(["script", "style", "nav", "footer", "noscript"]):
        t.decompose()
    title = soup.title.get_text(strip=True) if soup.title else url
    text = re.sub(r"\s+", " ", soup.get_text(" ", strip=True))[:6000]
    return {"summary": title, "title": title, "text": text, "source": url}


@tool("analyze_document", "تحليل مستند نصي داخل مجلد العمل (txt, md, csv, json): عدد الأسطر والكلمات ومقتطف.",
      {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]})
def analyze_document(args: dict) -> dict:
    path = resolve_allowed_path(args.get("path", ""), must_exist=True)
    if os.path.getsize(path) > 2_000_000:
        raise PolicyError("الملف كبير جدا (الحد 2MB)")
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        text = f.read()
    words = len(text.split())
    lines = text.count("\n") + 1
    return {"summary": f"{os.path.basename(path)}: {lines} سطر، {words} كلمة",
            "excerpt": text[:3000], "lines": lines, "words": words, "source": path}


@tool("geo_lookup", "تحويل اسم مكان إلى إحداثيات لعرضه على الخريطة (OpenStreetMap Nominatim).",
      {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]})
def geo_lookup(args: dict) -> dict:
    q = args.get("query", "").strip()
    if not q:
        raise ValueError("query مطلوب")
    r = httpx.get("https://nominatim.openstreetmap.org/search",
                  params={"q": q, "format": "json", "limit": 1, "accept-language": "ar"},
                  headers=UA, timeout=20)
    r.raise_for_status()
    data = r.json()
    if not data:
        return {"summary": f"لم أجد موقعا لـ {q}", "found": False}
    d = data[0]
    return {"summary": d.get("display_name", q), "found": True, "lat": float(d["lat"]), "lon": float(d["lon"]),
            "source": "https://www.openstreetmap.org/?mlat=%s&mlon=%s" % (d["lat"], d["lon"])}
