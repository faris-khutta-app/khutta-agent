# صورة واحدة تشغّل الواجهة والخلفية معا (مناسبة للاستضافة المجانية ذات الخدمة الواحدة مثل Render)
FROM node:22-alpine AS web
WORKDIR /web
COPY frontend/package.json ./
RUN npm install
COPY frontend/ .
RUN npm run build

FROM python:3.12-slim
WORKDIR /app
COPY backend/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY backend/app ./app
COPY --from=web /web/dist ./static
ENV STATIC_DIR=/app/static DATABASE_PATH=/tmp/khutta.db WORKSPACE_DIR=/tmp/workspace
RUN mkdir -p /tmp/workspace
EXPOSE 8000
CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000}"]
