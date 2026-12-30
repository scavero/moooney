"""Acceso con usuario y contraseña a la web.

Se activa solo si están `MOOONEY_USER` y `MOOONEY_PASSWORD` (entorno o `data/.env`); sin ellas la web
queda abierta, que es lo razonable en 127.0.0.1. La sesión es una cookie firmada con HMAC cuya clave sale
de las credenciales y de un secreto del servidor (`MOOONEY_SESSION_SECRET`, creado solo en `data/.env`): no hay
tabla de sesiones y cambiar la contraseña, o borrar el secreto, cierra todas.
"""

import hashlib
import hmac
import os
import time

COOKIE = "moooney_session"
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


def _sign(creds: Creds, exp: str) -> str:
    # con el secreto del servidor (data/.env), una cookie robada no sirve para probar contraseñas sin conexión
    secret = os.environ.get("MOOONEY_SESSION_SECRET", "")
    key = hashlib.sha256("\0".join(("moooney-session", *creds, secret)).encode()).digest()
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


def check(creds: Creds, user: str, password: str) -> bool:
    # las dos comparaciones siempre, en tiempo constante: no se filtra cuál de las dos falla
    ok_user = hmac.compare_digest(user.strip().encode(), creds[0].encode())
    ok_pass = hmac.compare_digest(password.encode(), creds[1].encode())
    return ok_user and ok_pass


def safe_next(target: str | None) -> str:
    """Solo rutas de esta web: nada de `//otro.sitio` ni URL absolutas tras entrar."""
    return target if target and target.startswith("/") and not target.startswith(("//", "/\\")) else "/"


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


def totp_ok(secret: str, code: str, now: float | None = None) -> bool:
    """Código de la app (Aegis, Google Authenticator…), con un paso de margen por relojes desfasados."""
    code = (code or "").strip().replace(" ", "")
    now = now or time.time()
    return any(hmac.compare_digest(code.encode(), totp_code(secret, now + d * 30).encode()) for d in (-1, 0, 1))


def new_totp_secret() -> str:
    import base64
    import secrets

    return base64.b32encode(secrets.token_bytes(20)).decode().rstrip("=")


# ---------- inicio de sesión delegado en un proxy (Authelia, Authentik), opcional ----------


def forwarded_user(headers, client_ip: str) -> str | None:
    """Usuario que manda el proxy en MOOONEY_AUTH_HEADER (p. ej. Remote-User), solo si la petición viene de
    una IP o red de MOOONEY_TRUSTED_PROXIES: si no, cualquiera podría escribir esa cabecera."""
    import ipaddress

    header = os.environ.get("MOOONEY_AUTH_HEADER", "").strip()
    trusted = [t.strip() for t in os.environ.get("MOOONEY_TRUSTED_PROXIES", "").split(",") if t.strip()]
    if not header or not trusted:
        return None
    try:
        ip = ipaddress.ip_address(client_ip)
        if not any(ip in ipaddress.ip_network(t, strict=False) for t in trusted):
            return None
    except ValueError:
        return None
    return (headers.get(header) or "").strip() or None


def proxy_auth_on() -> bool:
    return bool(os.environ.get("MOOONEY_AUTH_HEADER", "").strip() and os.environ.get("MOOONEY_TRUSTED_PROXIES"))


def api_token_ok(authorization: str | None) -> bool:
    """`Authorization: Bearer <MOOONEY_API_TOKEN>` para /api/ (Home Assistant no tiene cookie)."""
    token = os.environ.get("MOOONEY_API_TOKEN", "").strip()
    given = (authorization or "").removeprefix("Bearer ").strip()
    return bool(token) and hmac.compare_digest(given.encode(), token.encode())
