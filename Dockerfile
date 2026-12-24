# The Signs web app. It edits sign content only: rendering still runs on the CLI,
# so Inkscape, Scribus and fonts aren't installed here.
FROM ghcr.io/astral-sh/uv:python3.14-bookworm-slim

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    PYTHONUNBUFFERED=1 \
    SIGNS_ENVIRONMENT=production \
    PATH="/app/.venv/bin:$PATH"

WORKDIR /app

# Dependencies first, so a code change doesn't reinstall them
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-dev --no-install-project

COPY src/ src/
COPY manage.py ./
RUN uv sync --frozen --no-dev

# Production settings refuse to load without their secrets, though collecting
# static files uses none of them, so this step gets placeholders.
RUN DJANGO_SECRET_KEY=unused DATABASE_URL=sqlite:// ALLOWED_HOSTS=localhost SIGNS_API_TOKEN=unused FLIPFIX_API_KEY=unused \
    FLIPFIX_OAUTH_CLIENT_ID=unused FLIPFIX_OAUTH_CLIENT_SECRET=unused \
    python manage.py collectstatic --noinput

RUN useradd --system --create-home signs
USER signs

CMD ["sh", "-c", "exec gunicorn signs.web.wsgi --bind 0.0.0.0:${PORT:-8000} --workers 2 --access-logfile -"]
