# mise gerencia a versão do Python; uv resolve e instala as dependências —
# mesmas ferramentas do projeto principal, para não haver dois jeitos de
# construir ambiente no mesmo repositório.
FROM debian:bookworm-slim

ENV DEBIAN_FRONTEND=noninteractive \
    MISE_DATA_DIR=/opt/mise \
    MISE_CONFIG_DIR=/opt/mise \
    MISE_CACHE_DIR=/opt/mise/cache \
    # O venv do projeto vem primeiro: 'python' precisa ser o do uv sync,
    # não o shim do mise (que aponta para o interpretador sem dependências).
    PATH=/app/.venv/bin:/opt/mise/shims:/root/.local/bin:$PATH \
    PYTHONUNBUFFERED=1 \
    UV_PROJECT_ENVIRONMENT=/app/.venv

RUN apt-get update && apt-get install -y --no-install-recommends \
        ca-certificates curl git build-essential libpq-dev \
    && rm -rf /var/lib/apt/lists/*

RUN curl -fsSL https://mise.run | sh && ln -s /root/.local/bin/mise /usr/local/bin/mise

WORKDIR /app
COPY mise.toml pyproject.toml ./
RUN mise trust && mise install && mise exec -- uv sync --no-dev

COPY . .
RUN mise exec -- uv run python manage.py collectstatic --noinput || true

EXPOSE 8000
COPY entrypoint.sh /entrypoint.sh
RUN chmod +x /entrypoint.sh
ENTRYPOINT ["/entrypoint.sh"]
