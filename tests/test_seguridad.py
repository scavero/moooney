"""Seguridad web (auditoría 2026-11, bloque C). Demo sintética."""

import pytest
from fastapi.testclient import TestClient

from moooney import envfile
from moooney.demo import build_demo
from moooney.export import _texto
from moooney.web import auth
from moooney.web.app import _escape_md, create_app
from tests.test_phase5 import REPO_CONFIG


@pytest.fixture
def app_con_clave(tmp_path, monkeypatch):
    monkeypatch.setenv("MOOONEY_OFFLINE", "1")
    monkeypatch.setenv("MOOONEY_USER", "ana")
    monkeypatch.setenv("MOOONEY_PASSWORD", "clave-de-prueba")
    return create_app(build_demo(tmp_path / "demo", source_config=REPO_CONFIG, months=3))


def test_login_se_bloquea_tras_cinco_fallos(app_con_clave):
    with TestClient(app_con_clave, follow_redirects=False) as c:
        for _ in range(5):
            assert c.post("/login", data={"user": "ana", "password": "mal"}).status_code == 401
        r = c.post("/login", data={"user": "ana", "password": "clave-de-prueba"})
        assert r.status_code == 429 and "Demasiados intentos" in r.text  # ni la buena entra durante el bloqueo
        # otra IP (tras el proxy) no está bloqueada
        r = c.post("/login", data={"user": "ana", "password": "clave-de-prueba"},
                   headers={"X-Forwarded-For": "10.0.0.9"})
        assert r.status_code == 303


def test_post_desde_otro_sitio_se_rechaza(app_con_clave):
    with TestClient(app_con_clave, follow_redirects=False) as c:
        r = c.post("/login", data={"user": "ana", "password": "clave-de-prueba"},
                   headers={"Origin": "https://malo.example"})
        assert r.status_code == 403
        r = c.post("/login", data={"user": "ana", "password": "clave-de-prueba"},
                   headers={"Origin": "http://testserver"})
        assert r.status_code == 303
        assert c.post("/logout", headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403
        h = c.get("/health").headers
        assert h["X-Frame-Options"] == "DENY" and h["X-Content-Type-Options"] == "nosniff"


def test_la_sesion_depende_del_secreto_del_servidor(monkeypatch):
    creds = ("ana", "clave")
    monkeypatch.setenv("MOOONEY_SESSION_SECRET", "uno")
    t = auth.make_token(creds)
    assert auth.valid_token(creds, t)
    monkeypatch.setenv("MOOONEY_SESSION_SECRET", "otro")
    assert not auth.valid_token(creds, t)


def test_env_no_admite_saltos_de_linea(tmp_path):
    with pytest.raises(ValueError):
        envfile.save_env_value(tmp_path / ".env", "LITELLM_API_KEY", "sk\nMOOONEY_USER=intruso")
    assert not (tmp_path / ".env").exists()


def test_el_html_del_modelo_no_se_ejecuta():
    import markdown as md

    out = md.markdown(_escape_md("**bien** <script>alert(1)</script> & <img src=x onerror=y>"))
    assert "<script>" not in out and "<img" not in out and "<strong>bien</strong>" in out


def test_csv_sin_formulas():
    assert [_texto(v) for v in ("=HYPERLINK(1)", "+1", "-2", "@x", "MERCADONA", None)] == [
        "'=HYPERLINK(1)", "'+1", "'-2", "'@x", "MERCADONA", ""]


def test_post_con_origin_null_se_rechaza(app_con_clave):
    with TestClient(app_con_clave, follow_redirects=False) as c:
        r = c.post("/login", data={"user": "ana", "password": "clave-de-prueba"},
                   headers={"Origin": "null"})
        assert r.status_code == 403


def test_proxy_auth_sin_creds_en_login_no_rompe(tmp_path, monkeypatch):
    monkeypatch.setenv("MOOONEY_OFFLINE", "1")
    monkeypatch.delenv("MOOONEY_USER", raising=False)
    monkeypatch.delenv("MOOONEY_PASSWORD", raising=False)
    monkeypatch.setenv("MOOONEY_AUTH_HEADER", "Remote-User")
    monkeypatch.setenv("MOOONEY_TRUSTED_PROXIES", "10.0.0.0/24")
    app = create_app(build_demo(tmp_path / "demo_proxy", source_config=REPO_CONFIG, months=3))
    with TestClient(app, follow_redirects=False) as c:
        c.cookies.set(auth.COOKIE, "9999999999.abc")
        r = c.get("/login")
        assert r.status_code == 401
    assert not auth.valid_token(None, "9999999999.abc")
