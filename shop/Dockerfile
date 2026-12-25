FROM ghcr.io/astral-sh/uv:0.14.0-python3.11-trixie-slim
WORKDIR /shop
ENV PYTHONUNBUFFERED=1 UV_LINK_MODE=copy
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --only-group shop
COPY shop/services ./services
ENV PATH="/shop/.venv/bin:$PATH"
STOPSIGNAL SIGTERM
