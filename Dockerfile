# The Signs web app. It renders machine signs with Scribus, so it installs Scribus,
# a virtual display for it and the fonts the machine sign template uses besides
# the bundled ones. Passes need Inkscape, which isn't here until they have a page.
# CI's integration job installs the same packages on the same base; keep them in step.
# Trixie, because Scribus must be 1.6; bookworm has 1.5.
FROM ghcr.io/astral-sh/uv:python3.14-trixie-slim

RUN apt-get update \
    && apt-get install --yes --no-install-recommends scribus xvfb xauth fontconfig fonts-dejavu-core \
    && rm -rf /var/lib/apt/lists/*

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
    BUCKET=unused BUCKET_ENDPOINT=unused BUCKET_REGION=unused BUCKET_ACCESS_KEY_ID=unused BUCKET_SECRET_ACCESS_KEY=unused \
    python manage.py collectstatic --noinput

RUN useradd --system --create-home signs
USER signs

# Two workers is also at most two Scribus renders at once, which bounds memory.
# The timeout outlasts a render's own, TOOL_TIMEOUT_SECONDS in signs.tools, plus
# copying the template out of the bucket, COPY_BUDGET_SECONDS in
# signs.web.assets.storing, and one slow last file, so a slow render or bucket
# reports as a failure.
CMD ["sh", "-c", "exec gunicorn signs.web.wsgi --bind 0.0.0.0:${PORT:-8000} --workers 2 --timeout 180 --access-logfile -"]
