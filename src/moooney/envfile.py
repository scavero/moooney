"""Ficheros .env: la configuración propia sin depender de variables del sistema.

Orden de precedencia, de más a menos: la variable ya definida en el entorno del proceso
(la de Windows o la que inyecta docker compose), después `<data>/.env` (lo que se guarda
desde la página Ajustes de la web) y por último `./.env` en la raíz del proyecto.
Solo se cargan los nombres de `MANAGED`: un .env nunca ejecuta nada ni expande variables.
Los valores no se registran ni se devuelven enteros a la interfaz; ver `hint`.
"""

import os
import secrets
from pathlib import Path

from moooney.config import raiz

MANAGED = ("LITELLM_API_KEY", "LITELLM_BASE_URL", "MOOONEY_LLM_MODEL", "MOOONEY_LLM_EMBEDDINGS", "MOOONEY_LLM_FAST",
           "MOOONEY_LLM_CLEF", "GOOGLE_PLACES_API_KEY", "MOOONEY_OFFLINE", "MOOONEY_USER",
           "MOOONEY_PASSWORD", "MOOONEY_AGENT_USER", "MOOONEY_AGENT_PASSWORD", "MOOONEY_PARTY_SALT", "MOOONEY_SESSION_SECRET",
           "MOOONEY_ALLOWED_HOSTS", "MOOONEY_NTFY_URL", "MOOONEY_EQUIPO", "MOOONEY_REMIND_DAYS", "MOOONEY_AUTO_RETRY",
           "MOOONEY_OFFSITE_DIR", "MOOONEY_BACKUP_KEY", "MOOONEY_TOTP_SECRET",
           "MOOONEY_AUTH_HEADER", "MOOONEY_TRUSTED_PROXIES", "MOOONEY_API_TOKEN",
           "MOOONEY_DEBTS_COMPLETE", "MOOONEY_CARD_LIMIT", "MOOONEY_IDIOMA")
PARTY_SALT = "MOOONEY_PARTY_SALT"
SESSION_SECRET = "MOOONEY_SESSION_SECRET"
# Las que se pueden guardar desde la web. MOOONEY_OFFLINE tiene su propio interruptor.
SECRET_NAMES = ("LITELLM_API_KEY", "GOOGLE_PLACES_API_KEY")
SOURCE_ENV = "entorno"
CABECERA = "# Claves guardadas desde la web de moooney. Este fichero no entra en git ni en la imagen."


def parse_env(text: str) -> dict[str, str]:
    """`NOMBRE=valor` por línea; ignora comentarios y vacías; quita `export` y comillas."""
    out: dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[len("export "):].lstrip()
        name, _, value = line.partition("=")
        name, value = name.strip(), value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        if name:
            out[name] = value
    return out


def data_env_path(data_dir: Path) -> Path:
    return data_dir / ".env"


def env_file_paths(data_dir: Path) -> list[Path]:
    """Ficheros que se consultan, en orden de precedencia."""
    # la raíz, y no la carpeta actual, solo si los datos cuelgan de ella: el .env de otro proyecto no es nuestro
    base = raiz() if data_dir.is_relative_to(raiz()) else Path()
    return [data_env_path(data_dir), base / ".env"]


_de_fichero: dict[str, str] = {}  # lo que este proceso ha tomado de los ficheros


def load_env_files(data_dir: Path) -> dict[str, str]:
    """`lee_env_files`, y los secretos de la instalación, que se crean si faltan."""
    sources = lee_env_files(data_dir)
    for name in (PARTY_SALT, SESSION_SECRET):
        if not os.environ.get(name):
            os.environ[name] = _ensure_secret(data_env_path(data_dir), name)
    return sources


def lee_env_files(data_dir: Path, nombres: tuple[str, ...] = MANAGED) -> dict[str, str]:
    """Carga en os.environ las variables gestionadas que no estén ya definidas. Al llamarla otra vez relee los
    ficheros: así la vigilancia ve lo que se cambia en Ajustes sin reiniciarla.

    Devuelve de dónde ha salido cada una: `SOURCE_ENV` si ya estaba en el entorno, o la
    ruta del fichero. Las que no aparecen en ningún sitio no están en el resultado.
    """
    for name, value in _de_fichero.items():
        if os.environ.get(name) == value:
            del os.environ[name]
    _de_fichero.clear()
    sources: dict[str, str] = {name: SOURCE_ENV for name in nombres if os.environ.get(name)}
    for path in env_file_paths(data_dir):
        if not path.is_file():
            continue
        for name, value in parse_env(path.read_text(encoding="utf-8")).items():
            if name in nombres and name not in sources:
                if value:
                    os.environ[name] = _de_fichero[name] = value
                sources[name] = str(path.resolve())  # vacía en data/.env = quitada a propósito: no se rescata la de ./.env
    return sources


def _ensure_secret(path: Path, name: str) -> str:
    """Secreto local (sal de los códigos de destinatario, clave de las sesiones): se crea la primera vez
    y no cambia. Con cerrojo, porque la web y la vigilancia arrancan a la vez y cada una inventaría el suyo.
    Para cerrar todas las sesiones basta con borrar la línea de `MOOONEY_SESSION_SECRET` y reiniciar."""
    from moooney.db.lock import pipeline_lock

    with pipeline_lock(path):
        actual = parse_env(path.read_text(encoding="utf-8")).get(name) if path.is_file() else None
        if actual:
            return actual
        value = secrets.token_hex(32)
        _guarda(path, name, value)
        return value


def save_env_value(path: Path, name: str, value: str) -> None:
    """Escribe o sustituye `name=value` en el fichero, conservando el resto de líneas. Con cerrojo: dos a la vez se pisaban el temporal."""
    from moooney.db.lock import pipeline_lock

    with pipeline_lock(path, poll=0.02):
        _guarda(path, name, value)


def _guarda(path: Path, name: str, value: str) -> None:
    # colaría otra variable en el fichero. Con splitlines, que es como se lee: también parte por «\u2028» y otros raros
    if any(len((x + ".").splitlines()) > 1 or "\0" in x for x in (name, value)) or "=" in name:
        raise ValueError("el valor no puede llevar saltos de línea")
    lines = path.read_text(encoding="utf-8").splitlines() if path.is_file() else [CABECERA]
    nueva = f"{name}={value}"
    hecho = False
    for i, line in enumerate(lines):
        if line.strip().startswith(f"{name}="):
            lines[i] = nueva
            hecho = True
    if not hecho:
        lines.append(nueva)
    _write_atomic(path, lines)


def _write_atomic(path: Path, lines: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.unlink(missing_ok=True)
    tmp.touch(0o600)  # antes de escribir las claves: en Linux solo lo lee el usuario; en Windows no hace nada
    tmp.write_text("\n".join(lines) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def remove_env_value(path: Path, name: str) -> bool:
    """Quita la línea de `name`. Devuelve True si había algo que quitar."""
    from moooney.db.lock import pipeline_lock

    if not path.is_file():
        return False
    with pipeline_lock(path, poll=0.02):
        lines = path.read_text(encoding="utf-8").splitlines()
        nuevas = [line for line in lines if not line.strip().startswith(f"{name}=")]
        if len(nuevas) == len(lines):
            return False
        _write_atomic(path, nuevas)
        return True


def hint(value: str | None) -> str:
    """Pista para la interfaz sin revelar la clave: solo los últimos cuatro caracteres."""
    if not value:
        return ""
    return "…" + value[-4:] if len(value) > 8 else "configurada"
