FROM node:24-alpine AS web
WORKDIR /build
COPY frontend/package*.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build
FROM python:3.12-slim
WORKDIR /app
COPY backend/requirements.lock ./
RUN pip install --no-cache-dir --require-hashes -r requirements.lock
COPY backend/app ./backend/app
COPY backend/migrations ./backend/migrations
COPY scripts ./scripts
COPY --from=web /build/dist ./frontend/dist
RUN useradd -u 10001 -m cinema && mkdir /data && chown cinema:cinema /data
USER cinema
ENV CINEMA_DATA=/data
EXPOSE 8262
CMD ["uvicorn", "backend.app.main:app", "--host", "0.0.0.0", "--port", "8262", "--workers", "1"]
