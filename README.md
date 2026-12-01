# خطة (Khutta)

وكيل ذكي بواجهة عربية RTL، مفتوح المصدر (رخصة MIT). تكتب طلبك، فيضع الوكيل **خطة مرقمة** مع **مخطط مرئي** للخطوات والاعتماديات، ثم **يستكشف** (بحث ويب، قراءة صفحات، تحليل مستندات، خريطة Leaflet للطلبات الجغرافية) ويسجل كل شيء في **لوحة ملاحظات** قابلة للتعديل والتصدير. لا ينفذ أي خطوة تغيّر شيئا (كتابة ملف، تشغيل أمر، إرسال بريد) **إلا بعد أن تضغط «موافق، نفّذ»**.

## المميزات

- خطة مرقمة + مخطط React Flow للاعتماديات في لوحة جانبية.
- مرحلة استكشاف للقراءة فقط: `web_search`, `read_page`, `analyze_document`, `geo_lookup` (خريطة Leaflet).
- لوحة ملاحظات دائمة (SQLite): كل ملاحظة لها مصدر ومخرجات، قابلة للتعديل والحذف والإضافة والتصدير (Markdown/JSON).
- بوابة موافقة: ملخص واضح لما سيحدث، ثم «موافق، نفّذ» أو رفض أو تعديل الخطة أو إعادة توليدها. الخادم نفسه يرفض التنفيذ بدون موافقة سارية، ويجمّد المعطيات التي رآها المستخدم.
- سجل تدقيق زمني لكل خطوة وكل أداة استُدعيت.
- إيقاف واستئناف الجلسة.
- أدوات معيارية عبر function calling: إضافة أداة = دالة واحدة (انظر `docs/ADDING_TOOLS.md`).
- نموذج LLM قابل للتبديل من متغيرات البيئة: `mock` (تجريبي بلا نموذج)، `ollama` (نماذج مفتوحة محلية)، `openai` (أي واجهة متوافقة مع OpenAI، الافتراضي Venice).
- اختيار النموذج من الواجهة: قائمة تُجلب من `/models` لدى المزوّد مع تخزين مؤقت قصير، وافتراضي `deepseek-v4-1-flash`.
- تنفيذ تلقائي اختياري لكل جلسة (زر بجانب «أرسل»): عند تفعيله تنفّذ الخطوات التنفيذية دون ضغطة موافقة، مع بقاء حدود الأمان نفسها، ويُسجَّل في سجل التدقيق.
- رسائل خطأ عربية واضحة: مهلة الاتصال (نوم الخطة المجانية)، تجاوز حد الطلبات، ونفاد رصيد النموذج (مع ذكر الحد الشهري للمفتاح).
- حدود صلاحيات (allowlist): مجلد العمل والمسارات، الأوامر المسموحة (بدون shell)، وحماية SSRF في قراءة الصفحات.
- واجهة برمجية خلفية (FastAPI) منفصلة عن الواجهة الأمامية (React + Vite).

## هيكل المجلدات

```
khutta/
  backend/            FastAPI + SQLite
    app/main.py       المسارات (API)
    app/agent.py      الخطة، الاستكشاف، الموافقة، التنفيذ، الإيقاف
    app/llm.py        مزودو النموذج (mock / ollama / openai)
    app/security.py   allowlist للمسارات والأوامر والروابط
    app/db.py         قاعدة البيانات
    app/tools/        registry.py + explore.py (قراءة) + execute.py (تنفيذ)
    tests/            اختبارات المسارات ومسار الموافقة
  frontend/           React + Vite (واجهة عربية RTL)
  docs/ADDING_TOOLS.md
  docker-compose.yml  خدمتان: backend + frontend (وخيار ollama)
  Dockerfile          صورة واحدة للواجهة والخلفية (للاستضافة)
  render.yaml         إعداد النشر على Render
  .env.example
```

## التشغيل بـ Docker (الأسهل)

```bash
cp .env.example .env
docker compose up --build
# افتح http://localhost:8080
```

مع نموذج Ollama محلي:

```bash
# في .env:  LLM_PROVIDER=ollama   LLM_MODEL=llama3.1   OLLAMA_BASE_URL=http://ollama:11434
docker compose --profile ollama up --build
docker compose exec ollama ollama pull llama3.1
```

## التشغيل للتطوير

```bash
# الخلفية
cd backend
python -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
export WORKSPACE_DIR=./workspace DATABASE_PATH=./data/khutta.db
uvicorn app.main:app --reload --port 8000

# الواجهة (في نافذة أخرى)
cd frontend
npm install
npm run dev      # http://localhost:5173 (يوجّه /api إلى 8000)
```

## الاختبارات

```bash
cd backend && pip install -r requirements-dev.txt && pytest
```

تغطي: توليد الخطة، تسجيل الملاحظات، عدم التنفيذ قبل الموافقة، الموافقة والرفض، تعديل الخطة وإبطال الموافقة، منع الخروج من مجلد العمل، قائمة الأوامر المسموحة، الإيقاف والاستئناف، تصدير الملاحظات، سجل التدقيق، كلمة المرور.

## تبديل النموذج

| LLM_PROVIDER | ما يلزم |
|---|---|
| `mock` | لا شيء. خطة جاهزة حسب كلمات الطلب، والأدوات حقيقية. للتجربة. |
| `ollama` | `OLLAMA_BASE_URL` و`LLM_MODEL` (يفضل نموذج يدعم الأدوات و JSON) |
| `openai` | `OPENAI_BASE_URL` (الافتراضي `https://api.venice.ai/api/v1`) و`VENICE_API_KEY` و`LLM_MODEL` |

ضع المفاتيح في متغيرات البيئة أو أسرار منصة الاستضافة فقط، ولا تضعها في المستودع.

## الأمان

- `ALLOWED_COMMANDS`: أسماء الأوامر المسموحة فقط، تُشغَّل بدون shell وبمهلة زمنية.
- `WORKSPACE_DIR` و`ALLOWED_PATHS`: الكتابة والقراءة داخلها فقط (تُحل الروابط الرمزية و`..`).
- `ACCESS_PASSWORD`: إن وُضعت تُطلب كلمة مرور من الواجهة في كل طلب (مهم لأي نشر عام).
- `read_page` يمنع العناوين الداخلية (SSRF).
- البريد: بدون إعداد SMTP يُحفظ كملف في `workspace/outbox` ولا يُرسل.
- التنفيذ مقفل بالموافقة على مستوى الخادم، لا على مستوى الواجهة فقط.

## واجهة API باختصار

`POST /api/sessions` ينشئ جلسة ويولّد الخطة · `GET /api/sessions/{id}` الحالة الكاملة · `PUT /api/sessions/{id}/plan` تعديل الخطة · `POST .../plan/regenerate` · `POST .../plan/reject` · `POST .../explore` · `POST .../pause` · `POST .../resume` · `POST /api/approvals/{id}/approve` · `POST /api/approvals/{id}/reject` · `GET/POST /api/sessions/{id}/notes` · `PATCH/DELETE /api/notes/{id}` · `GET .../notes/export?format=md|json` · `GET .../audit` · `GET /api/tools`. التوثيق التفاعلي: `/docs`.

## الرخصة

MIT. انظر ملف `LICENSE`.
