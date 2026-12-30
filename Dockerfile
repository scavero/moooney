# moooney: pipeline local de finanzas personales. Imagen pequeña, sin datos dentro:
# data/ y config/ se montan como volúmenes desde la máquina del usuario.
FROM python:3.15-slim@sha256:0f67aa500f18586fe4e9bb124c4431661e28e5254fddab76027fc8b8fc751b8a AS construye

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_NO_CACHE=1 \
    UV_PYTHON_DOWNLOADS=never

COPY --from=ghcr.io/astral-sh/uv:0.9@sha256:538e0b39736e7feae937a65983e49d2ab75e1559d35041f9878b7b7e51de91e4 /uv /bin/

WORKDIR /app

# Dependencias primero (caché de capas): solo cambian si cambia el lock.
COPY pyproject.toml uv.lock README.md LICENSE ./
RUN uv sync --frozen --no-install-project --no-dev

# config/ también: el paquete lleva dentro la configuración de serie (src/moooney/defecto).
COPY config ./config
COPY src ./src
RUN uv sync --frozen --no-dev --no-editable


# La imagen final solo lleva Python, las dependencias y la aplicación: ni uv ni su caché.
FROM python:3.15-slim@sha256:0f67aa500f18586fe4e9bb124c4431661e28e5254fddab76027fc8b8fc751b8a

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH=/app/.venv/bin:$PATH

WORKDIR /app
RUN useradd --uid 1000 --no-create-home --shell /usr/sbin/nologin moooney

COPY --from=construye /app/.venv ./.venv

# Los compose copiados de versiones anteriores arrancan con `uv run --no-sync moooney …`: este uv lo reenvía.
COPY docker/uv /usr/local/bin/uv

# Configuración por defecto dentro de la imagen (sin budgets.yaml, que es del usuario);
# el compose la sustituye montando ./config.
COPY --chown=moooney:moooney config ./config

# Carpetas que luego se montan; existen por si se arranca sin volúmenes.
# Corre como un usuario sin privilegios (uid 1000, el habitual del anfitrión): las carpetas montadas
# tienen que ser suyas (`sudo chown -R 1000:1000 data config reports` si vienen de una versión anterior).
# /moooney es el volumen único de docs/compose.yml (MOOONEY_HOME): nace con dueño, y no hace falta chown.
RUN install -d -o moooney -g moooney data data/excel data/clean reports /moooney
USER moooney

EXPOSE 8765
VOLUME ["/app/data", "/app/config", "/app/reports"]

# Dentro del contenedor hay que escuchar en todas las interfaces; el compose
# publica el puerto solo en 127.0.0.1 de la máquina anfitriona.
CMD ["moooney", "web", "--host", "0.0.0.0", "--port", "8765", "--no-open"]
