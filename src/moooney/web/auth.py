"""Acceso con usuario y contraseña a la web.

Se activa solo si están `MOOONEY_USER` y `MOOONEY_PASSWORD` (entorno o `data/.env`); sin ellas la web
queda abierta, que es lo razonable en 127.0.0.1. La sesión es una cookie firmada con HMAC cuya clave sale
de las credenciales y de un secreto del servidor (`MOOONEY_SESSION_SECRET`, creado solo en `data/.env`): cambiar la
contraseña o el segundo factor, o borrar el secreto, cierra todas. De las que se cierran con «Salir» hay una lista (`Cerradas`).
"""

import hashlib
import hmac
import ipaddress
import os
import threading
import time
from pathlib import Path

from moooney.idioma import _

COOKIE = "moooney_session"
CERRADAS = ".sesiones-cerradas"  # junto a la base
DAYS = 30
Creds = tuple[str, str]


def credentials() -> Creds | None:
    user, password = os.environ.get("MOOONEY_USER", "").strip(), os.environ.get("MOOONEY_PASSWORD", "")
    return (user, password) if user and password else None


def accounts() -> list[Creds]:
    """La cuenta del usuario y, si está puesta, otra para un agente o un script (`MOOONEY_AGENT_USER` y
    `MOOONEY_AGENT_PASSWORD`): se quita sin tocar la primera, y sola no abre nada."""
    main = credentials()
    agent = (os.environ.get("MOOONEY_AGENT_USER", "").strip(), os.environ.get("MOOONEY_AGENT_PASSWORD", ""))
    return [] if main is None else [main, agent] if all(agent) else [main]


class AccesoIncompleto(ValueError):
    pass


def incompleto() -> str | None:
    """Qué falta en el acceso configurado a medias, o None. Antes se quedaba abierto sin decir nada: ahora no arranca."""
    def hay(nombre: str) -> bool:
        return bool(os.environ.get(nombre, "").strip())

    if hay("MOOONEY_AUTH_HEADER") and not hay("MOOONEY_TRUSTED_PROXIES"):
        return _("MOOONEY_AUTH_HEADER necesita MOOONEY_TRUSTED_PROXIES, la dirección del proxy")
    try:
        _redes()
    except ValueError:
        return _("MOOONEY_TRUSTED_PROXIES no es una lista de direcciones o redes")
    # con un proxy que identifica, el usuario solo dice a quién deja pasar: no necesita contraseña
    if hay("MOOONEY_PASSWORD") != hay("MOOONEY_USER") and not (proxy_auth_on() and hay("MOOONEY_USER")):
        return _("MOOONEY_USER y MOOONEY_PASSWORD van juntas: falta una")
    if hay("MOOONEY_AGENT_USER") != hay("MOOONEY_AGENT_PASSWORD"):
        return _("MOOONEY_AGENT_USER y MOOONEY_AGENT_PASSWORD van juntas: falta una")
    if credentials() is None and (hay("MOOONEY_AGENT_USER") or totp_secret()):
        return _("MOOONEY_TOTP_SECRET y la cuenta del agente necesitan MOOONEY_USER y MOOONEY_PASSWORD")
    if totp := totp_secret():
        try:
            totp_code(totp)
        except ValueError:
            return _("MOOONEY_TOTP_SECRET no es válido: genera uno con «moooney totp-secret»")
    return None


def _sign(creds: Creds, exp: str) -> str:
    # con el secreto del servidor (data/.env), una cookie robada no sirve para probar contraseñas sin conexión
    secret = os.environ.get("MOOONEY_SESSION_SECRET", "")
    # el del segundo factor también: al ponerlo o cambiarlo, quien ya estaba dentro tiene que volver a entrar
    totp = totp_secret()
    key = hashlib.sha256("\0".join(("moooney-session", *creds, secret, *([totp] if totp else []))).encode()).digest()
    return hmac.new(key, exp.encode(), "sha256").hexdigest()


def make_token(creds: Creds, now: float | None = None) -> str:
    exp = str(int((now or time.time()) + DAYS * 86400))
    return f"{exp}.{_sign(creds, exp)}"


def valid_token(creds: Creds, token: str | None, now: float | None = None) -> bool:
    if not creds:
        return False
    exp, _, sig = (token or "").partition(".")
    # la firma, lo primero: con ella buena, `exp` es un número nuestro. En bytes, porque con texto una tilde es un error 500
    return hmac.compare_digest(sig.encode(), _sign(creds, exp).encode()) and int(exp) > (now or time.time())


class Cerradas:
    """Las sesiones de las que se ha salido, hasta que habrían caducado: una copia de la cookie deja de valer. En un fichero, para que
    reiniciar no las reviva."""

    def __init__(self, path: Path) -> None:
        self.path, self._lock = path, threading.Lock()
        self._tokens = set(path.read_text(encoding="utf-8").split()) if path.is_file() else set()

    def __contains__(self, token: str | None) -> bool:
        return token in self._tokens

    def cierra(self, token: str) -> None:
        """`token` ya comprobado con `valid_token`: así nadie de fuera puede llenar la lista."""
        with self._lock:
            ahora = time.time()
            self._tokens = {t for t in self._tokens if t.partition(".")[0].isdigit() and int(t.partition(".")[0]) > ahora} | {token}
            tmp = self.path.with_name(self.path.name + ".tmp")
            tmp.write_text("\n".join(sorted(self._tokens)) + "\n", encoding="utf-8")
            tmp.replace(self.path)


def check(creds: Creds, user: str, password: str) -> bool:
    # las dos comparaciones siempre, en tiempo constante: no se filtra cuál de las dos falla
    ok_user = hmac.compare_digest(user.strip().encode(), creds[0].encode())
    ok_pass = hmac.compare_digest(password.encode(), creds[1].encode())
    return ok_user and ok_pass


def safe_next(target: str | None) -> str:
    """Solo rutas de esta web: nada de `//otro.sitio` ni URL absolutas tras entrar."""
    # los caracteres de control los quita el navegador: «/<tab>/otro.sitio» acabaría siendo «//otro.sitio»
    return target if target and target.startswith("/") and not target.startswith(("//", "/\\")) and target.isprintable() else "/"


# ---------- segundo factor (TOTP, RFC 6238), opcional con MOOONEY_TOTP_SECRET ----------


def totp_secret() -> str | None:
    s = os.environ.get("MOOONEY_TOTP_SECRET", "").strip().replace(" ", "").upper()
    return s or None


def totp_code(secret: str, at: float | None = None, step: int = 30) -> str:
    import base64
    import struct

    key = base64.b32decode(secret + "=" * (-len(secret) % 8))
    digest = hmac.new(key, struct.pack(">Q", int((at or time.time()) // step)), "sha1").digest()
    off = digest[-1] & 0x0F
    return f"{(struct.unpack('>I', digest[off:off + 4])[0] & 0x7FFFFFFF) % 1_000_000:06d}"


def totp_ok(secret: str, code: str, now: float | None = None) -> int | None:
    """Código de la app (Aegis, Google Authenticator…), con un paso de margen por relojes desfasados. Devuelve de qué paso es, para no
    aceptarlo dos veces, o None."""
    code = (code or "").strip().replace(" ", "")
    now = now or time.time()
    return next((int((now + d * 30) // 30) for d in (1, 0, -1) if hmac.compare_digest(code.encode(), totp_code(secret, now + d * 30).encode())), None)


def new_totp_secret() -> str:
    import base64
    import secrets

    return base64.b32encode(secrets.token_bytes(20)).decode().rstrip("=")


# ---------- inicio de sesión delegado en un proxy (Authelia, Authentik), opcional ----------


def _redes() -> list:
    return [ipaddress.ip_network(t.strip(), strict=False) for t in os.environ.get("MOOONEY_TRUSTED_PROXIES", "").split(",") if t.strip()]


def es_el_proxy(client_ip: str) -> bool:
    """Quien llama está en MOOONEY_TRUSTED_PROXIES: las cabeceras que solo escribe un proxy se creen; de otro, podría inventarlas cualquiera.
    Sin esa variable, el proxy del propio equipo."""
    try:
        ip = ipaddress.ip_address(client_ip)
        ip = getattr(ip, "ipv4_mapped", None) or ip
        return any(ip in red for red in _redes()) if os.environ.get("MOOONEY_TRUSTED_PROXIES", "").strip() else ip.is_loopback
    except ValueError:
        return False


def origen(client_ip: str, forwarded_for: str) -> str:
    """De quién son los intentos de entrar: la dirección, o su red /64 en IPv6, que es lo que se le da entero a una conexión. En
    `X-Forwarded-For` vale la última, la que añade el proxy; las anteriores las escribe quien llama."""
    texto = (forwarded_for.split(",")[-1].strip() if es_el_proxy(client_ip) else "") or client_ip
    try:
        ip = ipaddress.ip_address(texto)
    except ValueError:
        return texto
    ip = getattr(ip, "ipv4_mapped", None) or ip
    return str(ipaddress.ip_network((ip, 64), strict=False)) if ip.version == 6 else str(ip)


def forwarded_user(headers, client_ip: str) -> str | None:
    """Usuario que manda el proxy en MOOONEY_AUTH_HEADER (p. ej. Remote-User), solo si la petición viene de él. Con MOOONEY_USER puesto,
    únicamente ese: el proxy puede tener más usuarios, y aquí hay un solo dueño."""
    if not proxy_auth_on() or not es_el_proxy(client_ip):
        return None
    quien = (headers.get(os.environ["MOOONEY_AUTH_HEADER"].strip()) or "").strip()
    return quien if quien and quien == (os.environ.get("MOOONEY_USER", "").strip() or quien) else None


def proxy_auth_on() -> bool:
    return bool(os.environ.get("MOOONEY_AUTH_HEADER", "").strip() and os.environ.get("MOOONEY_TRUSTED_PROXIES", "").strip())


def api_token_ok(authorization: str | None) -> bool:
    """`Authorization: Bearer <MOOONEY_API_TOKEN>` para /api/ (Home Assistant no tiene cookie)."""
    token = os.environ.get("MOOONEY_API_TOKEN", "").strip()
    given = (authorization or "").removeprefix("Bearer ").strip()
    return bool(token) and hmac.compare_digest(given.encode(), token.encode())
