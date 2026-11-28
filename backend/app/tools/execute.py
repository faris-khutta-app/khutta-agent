"""Executing tools. They run only after explicit user approval (see agent.py)."""
import os
import re
import smtplib
import subprocess
from email.message import EmailMessage

from ..config import settings
from ..security import PolicyError, parse_allowed_command, resolve_allowed_path
from .registry import tool


@tool("write_file", "إنشاء أو تعديل ملف داخل المسارات المسموحة.",
      {"type": "object", "properties": {"path": {"type": "string"}, "content": {"type": "string"}},
       "required": ["path", "content"]}, mode="execute")
def write_file(args: dict) -> dict:
    path = resolve_allowed_path(args.get("path", ""))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(args.get("content", ""))
    return {"summary": f"تمت كتابة الملف {path}", "path": path, "bytes": os.path.getsize(path)}


@tool("run_command", "تشغيل أمر من قائمة الأوامر المسموحة (بدون shell) داخل مجلد العمل.",
      {"type": "object", "properties": {"command": {"type": "string"}}, "required": ["command"]}, mode="execute")
def run_command(args: dict) -> dict:
    argv = parse_allowed_command(args.get("command", ""))
    os.makedirs(settings.workspace_dir, exist_ok=True)
    p = subprocess.run(argv, cwd=settings.workspace_dir, capture_output=True, text=True,
                       timeout=settings.command_timeout)
    return {"summary": f"{' '.join(argv)} -> رمز الخروج {p.returncode}",
            "stdout": p.stdout[:4000], "stderr": p.stderr[:2000], "returncode": p.returncode}


@tool("send_email", "إرسال بريد إلكتروني. بدون إعداد SMTP يُحفظ كملف داخل workspace/outbox.",
      {"type": "object", "properties": {"to": {"type": "string"}, "subject": {"type": "string"},
                                        "body": {"type": "string"}}, "required": ["to", "subject", "body"]},
      mode="execute")
def send_email(args: dict) -> dict:
    to, subject, body = args["to"], args["subject"], args["body"]
    if not re.fullmatch(r"[^@\s,;]+@[^@\s,;]+\.[^@\s,;]+", to):
        raise PolicyError("عنوان بريد غير صالح")
    host = os.getenv("SMTP_HOST", "")
    if not host:
        name = re.sub(r"[^\w.-]+", "_", subject)[:40] or "mail"
        path = resolve_allowed_path(os.path.join("outbox", f"{name}.eml"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(f"To: {to}\nSubject: {subject}\n\n{body}\n")
        return {"summary": f"SMTP غير مُعد، حُفظ البريد في {path}", "sent": False, "path": path}
    msg = EmailMessage()
    msg["To"], msg["Subject"], msg["From"] = to, subject, os.getenv("SMTP_FROM", os.getenv("SMTP_USER", ""))
    msg.set_content(body)
    with smtplib.SMTP(host, int(os.getenv("SMTP_PORT", "587")), timeout=20) as s:
        s.starttls()
        if os.getenv("SMTP_USER"):
            s.login(os.getenv("SMTP_USER"), os.getenv("SMTP_PASSWORD", ""))
        s.send_message(msg)
    return {"summary": f"أُرسل البريد إلى {to}", "sent": True}
