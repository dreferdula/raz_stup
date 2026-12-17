# syntax=docker/dockerfile:1
# Образ сервера «Ступеней»: API + собранный интерфейс без промптов.
# Сборка: docker build -t stupeni .   Запуск всего вместе с базой: docker compose up

# 1. Интерфейс для сервера: из frontend/index.html вырезаются промпты агентов
FROM python:3.12-slim AS front
WORKDIR /src
COPY tools/build_frontend.py tools/
COPY frontend/index.html frontend/
RUN python tools/build_frontend.py

# 2. Сервер
FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR /app/backend

# зависимости отдельным слоем: при правке кода они не переустанавливаются
COPY backend/pyproject.toml .
RUN python -c "import tomllib; print('\n'.join(tomllib.load(open('pyproject.toml', 'rb'))['project']['dependencies']))" > /tmp/req.txt \
    && pip install -r /tmp/req.txt \
    && rm /tmp/req.txt

COPY backend/alembic.ini .
COPY backend/migrations migrations
COPY backend/app app
COPY --from=front /src/frontend/dist/index.html /app/frontend/dist/index.html
COPY docker/entrypoint.sh /usr/local/bin/entrypoint.sh

# запуск не от root
RUN useradd --system --uid 10001 --no-create-home stupeni \
    && chmod 755 /usr/local/bin/entrypoint.sh
USER 10001

ENV ENVIRONMENT=production \
    PORT=8000
# версия сборки: её показывает /health — видно, какая версия запущена (задаётся в CD)
ARG APP_VERSION=dev
ENV APP_VERSION=$APP_VERSION
LABEL org.opencontainers.image.source="https://github.com/dreferdula/raz_stup" \
      org.opencontainers.image.description="Ступени: ИИ раскладывает большие цели на стратегии, этапы и план по дням"
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import os, urllib.request; urllib.request.urlopen('http://127.0.0.1:' + os.environ.get('PORT', '8000') + '/health', timeout=4)"

ENTRYPOINT ["entrypoint.sh"]
