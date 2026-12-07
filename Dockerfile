# Cloud Run image for the Gmail push receiver (src/gmail_push_receiver.py).
# Secrets are not part of the image: Cloud Run passes them from Secret Manager at start.

FROM python:3.13-slim@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7 AS build

COPY --from=ghcr.io/astral-sh/uv:0.13.8@sha256:5cc1805e2426484abca4ad46ea783bab281fdb225fd82d8ce6d66a81254bac85 /uv /bin/uv

WORKDIR /app
# The project itself is not installed: the receiver runs from /app/src.
RUN --mount=type=bind,source=pyproject.toml,target=pyproject.toml \
    --mount=type=bind,source=uv.lock,target=uv.lock \
    UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never \
    uv sync --locked --no-dev --no-install-project

FROM python:3.13-slim@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7

WORKDIR /app
COPY --from=build /app/.venv .venv
COPY src src

# Print logs at once, so that they reach Cloud Logging before the instance stops.
ENV PYTHONUNBUFFERED=1
USER nobody
CMD [".venv/bin/python", "-m", "src.gmail_push_receiver"]
