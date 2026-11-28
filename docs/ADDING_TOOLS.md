# إضافة أداة جديدة

افتح `backend/app/tools/explore.py` (للقراءة فقط) أو `execute.py` (لما يغيّر شيئا) وأضف:

```python
from .registry import tool

@tool("word_count", "عدّ كلمات نص.",
      {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]},
      mode="read")          # أو mode="execute" لتتطلب موافقة المستخدم
def word_count(args: dict) -> dict:
    return {"summary": f"{len(args['text'].split())} كلمة"}
```

- يجب أن ترجع الدالة قاموسا فيه `summary`. يمكنك إضافة `source` ليظهر في الملاحظات، و`lat`/`lon` لتظهر على الخريطة.
- الأداة تظهر تلقائيا في `GET /api/tools` وفي تعليمات النموذج لتوليد الخطة، بصيغة function calling.
- أدوات `execute` لا تعمل أبدا بدون موافقة. استخدم دوال `security.py` للتحقق من المسارات والأوامر.
