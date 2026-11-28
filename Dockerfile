# moooney: pipeline local de finanzas personales. Imagen pequeña, sin datos dentro:
# data/ y config/ se montan como volúmenes desde la máquina del usuario.
FROM python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_NO_DEV=1

COPY --from=ghcr.io/astral-sh/uv:0.9@sha256:538e0b39736e7feae937a65983e49d2ab75e1559d35041f9878b7b7e51de91e4 /uv /uvx /bin/

WORKDIR /app

# Dependencias primero (caché de capas): solo cambian si cambia el lock.
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-install-project --no-dev

COPY src ./src
RUN uv sync --frozen --no-dev

# Configuración por defecto dentro de la imagen (sin budgets.yaml, que es del usuario);
# el compose la sustituye montando ./config.
COPY config ./config

# Carpetas que luego se montan; existen por si se arranca sin volúmenes.
# Corre como un usuario sin privilegios (uid 1000, el habitual del anfitrión): las carpetas montadas
# tienen que ser suyas (`sudo chown -R 1000:1000 data config reports` si vienen de una versión anterior).
RUN mkdir -p data/excel data/clean reports config \
    && useradd --uid 1000 --no-create-home --shell /usr/sbin/nologin moooney \
    && chown -R moooney:moooney /app/data /app/reports /app/config
USER moooney
# sin HOME escribible: la caché de uv (uv run --no-sync) va a /tmp
ENV UV_CACHE_DIR=/tmp/uv-cache

EXPOSE 8765
VOLUME ["/app/data", "/app/config", "/app/reports"]

# Dentro del contenedor hay que escuchar en todas las interfaces; el compose
# publica el puerto solo en 127.0.0.1 de la máquina anfitriona.
CMD ["uv", "run", "--no-sync", "moooney", "web", "--host", "0.0.0.0", "--port", "8765", "--no-open"]
