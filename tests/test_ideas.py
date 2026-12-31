"""Avisos, exportaciones y conexiones. Todo sintético y sin red real."""

import json
from datetime import date

import httpx
from fastapi.testclient import TestClient

from moooney import automation
from moooney.config import load_settings
from moooney.db import repo
from moooney.db.backup import decrypt_backup, encrypt_backup, make_backup
from moooney.demo import build_demo
from moooney.web import auth
from moooney.web.app import create_app, recordatorio
from tests.conftest import make_settings
from tests.test_phase5 import REPO_CONFIG


def test_los_avisos_al_movil_van_en_el_idioma_de_la_app(tmp_path, monkeypatch):
    from moooney.ingest import watch as vigila

    def falla(*a, **k):
        raise OSError

    avisos = []
    monkeypatch.setenv("MOOONEY_IDIOMA", "en")
    monkeypatch.setenv("MOOONEY_NTFY_URL", "https://gotify.example/message")
    monkeypatch.setattr(vigila, "backup_if_due", falla)
    monkeypatch.setattr(httpx.Client, "post", lambda self, url, **k: avisos.append(k) or httpx.Response(200, request=httpx.Request("POST", url)))
    vigila._vuelta(make_settings(tmp_path), tmp_path, lambda _linea: None, vigila._Estado(), True, " (USD)")
    assert "Finances: the backup failed (USD)" in str(avisos[0])


def test_aviso_generico_a_ntfy(monkeypatch):
    enviados = []

    def h(req):
        enviados.append((str(req.url), req.content.decode(), dict(req.headers)))
        return httpx.Response(200)

    import email.header

    assert automation.notify("hola") is False  # sin URL no sale nada
    monkeypatch.setenv("MOOONEY_NTFY_URL", "https://ntfy.example/tema")
    monkeypatch.setenv("MOOONEY_EQUIPO", "mi-servidor")
    assert automation.notify("2 avisos nuevos", "Míralos en Avisos.", transport=httpx.MockTransport(h))
    url, cuerpo, cab = enviados[0]
    assert (url, cuerpo) == ("https://ntfy.example/tema", "Míralos en Avisos.")
    titulo = email.header.decode_header(cab["title"])[0]
    assert titulo[0].decode(titulo[1]) == "mi-servidor · Finanzas: 2 avisos nuevos"
    assert (cab["priority"], cab["tags"]) == ("3", "eyes,finanzas")
    assert automation.notify("falló la copia", prioridad="alta", transport=httpx.MockTransport(h))
    assert (enviados[1][2]["priority"], enviados[1][2]["tags"]) == ("4", "warning,finanzas")


def test_recordatorio_de_exportar():
    assert recordatorio("2020-01-01")[0]["link"] == "/pipeline"
    assert recordatorio(date.today().isoformat()) == [] and recordatorio(None) == []
    assert recordatorio("2020-01-01", demo=True) == []


def test_tareas_del_dia(tmp_path, monkeypatch):
    monkeypatch.setenv("MOOONEY_OFFLINE", "1")
    sp = build_demo(tmp_path / "d", source_config=REPO_CONFIG, months=3)
    settings = load_settings(sp)
    monkeypatch.setattr(automation, "notify", lambda *a, **k: True)
    assert automation.daily(settings, sp.parent, print, today=date(2099, 1, 15)) == ["recordatorio"]


def test_copia_cifrada_comprobada(tmp_path):
    db = tmp_path / "x.db"
    conn = repo.connect(db)
    conn.close()
    copia = make_backup(db, tmp_path / "copias")
    enc = encrypt_backup(copia, tmp_path / "nas", "clave larga de prueba")
    assert enc.read_bytes()[:8] == b"MOOOENC1" and b"SQLite" not in enc.read_bytes()
    out = decrypt_backup(enc, tmp_path / "vuelta.db", "clave larga de prueba")
    assert out.read_bytes() == copia.read_bytes()
    try:
        decrypt_backup(enc, tmp_path / "mal.db", "otra")
        raise AssertionError("debía fallar")
    except ValueError:
        pass


def test_segundo_factor(tmp_path, monkeypatch):
    secreto = auth.new_totp_secret()
    assert auth.totp_ok(secreto, auth.totp_code(secreto, 1_000_000), now=1_000_010)
    assert not auth.totp_ok(secreto, "000000", now=1_000_010) or auth.totp_code(secreto, 1_000_000) == "000000"
    monkeypatch.setenv("MOOONEY_OFFLINE", "1")
    monkeypatch.setenv("MOOONEY_USER", "ana")
    monkeypatch.setenv("MOOONEY_PASSWORD", "clave")
    monkeypatch.setenv("MOOONEY_TOTP_SECRET", secreto)
    with TestClient(create_app(build_demo(tmp_path / "d", source_config=REPO_CONFIG, months=3)),
                    follow_redirects=False) as c:
        assert "Código de la app" in c.get("/login").text
        assert c.post("/login", data={"user": "ana", "password": "clave", "code": "12"}).status_code == 401
        codigo = auth.totp_code(secreto)
        r = c.post("/login", data={"user": "ana", "password": "clave", "code": codigo})
        assert r.status_code == 303
        assert c.post("/login", data={"user": "ana", "password": "clave", "code": codigo}).status_code == 401  # quien lo viera no puede repetirlo


def test_inicio_de_sesion_por_proxy(tmp_path, monkeypatch):
    monkeypatch.setenv("MOOONEY_OFFLINE", "1")
    monkeypatch.setenv("MOOONEY_AUTH_HEADER", "Remote-User")
    monkeypatch.setenv("MOOONEY_TRUSTED_PROXIES", "10.9.9.9")  # la petición no viene de ahí: no confía
    app = create_app(build_demo(tmp_path / "d", source_config=REPO_CONFIG, months=3))
    with TestClient(app, follow_redirects=False) as c:
        assert c.get("/", headers={"Remote-User": "ana"}).status_code == 401
    assert auth.forwarded_user({"Remote-User": "ana"}, "10.0.0.5") is None
    monkeypatch.setenv("MOOONEY_TRUSTED_PROXIES", "10.0.0.0/24")
    assert auth.forwarded_user({"Remote-User": "ana"}, "10.0.0.5") == "ana"
    assert auth.forwarded_user({"Remote-User": "ana"}, "192.168.1.9") is None
    monkeypatch.setenv("MOOONEY_USER", "ana")  # el proxy tiene más usuarios, pero el dueño es uno
    assert auth.forwarded_user({"Remote-User": "ana"}, "10.0.0.5") == "ana"
    assert auth.forwarded_user({"Remote-User": "invitado"}, "10.0.0.5") is None


def test_api_para_home_assistant_y_pwa(tmp_path, monkeypatch):
    monkeypatch.setenv("MOOONEY_OFFLINE", "1")
    app = create_app(build_demo(tmp_path / "d", source_config=REPO_CONFIG, months=3))
    with TestClient(app) as c:
        assert c.get("/api/summary").status_code == 404  # sin token configurado no existe
        monkeypatch.setenv("MOOONEY_API_TOKEN", "token-de-prueba")
        assert c.get("/api/summary").status_code == 401
        d = c.get("/api/summary", headers={"Authorization": "Bearer token-de-prueba"}).json()
        assert d["datos"] and set(d) >= {"ingresos", "gastos", "ahorro", "avisos_pendientes"}
        assert "saldo" not in d
        assert c.get("/static/manifest.webmanifest").json()["share_target"]["action"] == "/share"
        assert "serviceWorker" in c.get("/").text and c.get("/sw.js").status_code == 200


def test_exportar_para_actual_y_firefly(tmp_path, monkeypatch):
    import json
    import xml.etree.ElementTree as ET

    monkeypatch.setenv("MOOONEY_OFFLINE", "1")
    with TestClient(create_app(build_demo(tmp_path / "d", source_config=REPO_CONFIG, months=3))) as c:
        qif = c.get("/transactions/export.qif?month=2026-10")
        assert qif.status_code == 200 and qif.text.startswith("!Type:Bank\nD2026-10-")
        assert qif.text.count("\n^") == qif.text.count("\nT")
        ofx = c.get("/transactions/export.ofx?month=2026-10")
        raiz = ET.fromstring(ofx.text.split("?>", 2)[-1])  # tras las dos cabeceras XML, el OFX es XML válido
        fitids = [e.text for e in raiz.iter("FITID")]
        assert fitids and len(fitids) == len(set(fitids))
        assert c.get("/transactions/export.pdf").status_code == 404
        cfg = c.get("/transactions/firefly-importer.json").json()
        csv_cab = c.get("/transactions/export.csv?month=2026-10").text.lstrip("﻿").splitlines()[0]
        assert len(cfg["roles"]) == len(csv_cab.split(";")) and cfg["delimiter"] == "semicolon"
        assert "QIF" in c.get("/transactions?month=2026-10").text
        json.dumps(cfg)


def test_compartir_acepta_excel_sin_extension():
    from moooney.ingest.upload import excel_name

    assert excel_name("documento", b"PK\x03\x04rest") == "documento.xlsx"
    assert excel_name("", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1") == "compartido.xls"
    assert excel_name("extracto.XLSX", b"PK\x03\x04") == "extracto.XLSX"
    assert excel_name("foto.jpg", b"\xff\xd8\xff") == "foto.jpg"  # lo rechaza save_upload


def test_compartir_dice_por_que_no_vale(tmp_path, monkeypatch):
    """Quien comparte una foto desde el móvil acaba en Importar: ahí se le dice por qué no se ha guardado, una vez."""
    monkeypatch.setenv("MOOONEY_OFFLINE", "1")
    with TestClient(create_app(build_demo(tmp_path / "d", source_config=REPO_CONFIG, months=3))) as c:
        r = c.post("/share", files={"files": ("foto <b>.jpg", b"\xff\xd8\xff", "image/jpeg")})
        assert r.url.path == "/pipeline" and "No se ha guardado nada." in r.text and "foto <b>" not in r.text
        assert "No se ha guardado nada." not in c.get("/pipeline").text


def test_version_en_cabecera_y_recurrentes_sin_reescribir(tmp_path, monkeypatch):
    from moooney.analytics.recurring import detect_recurring, store_recurring
    from moooney.db import repo
    from moooney.web.app import APP_VERSION

    monkeypatch.setenv("MOOONEY_OFFLINE", "1")
    settings = build_demo(tmp_path / "d", source_config=REPO_CONFIG, months=6)
    with TestClient(create_app(settings)) as c:
        assert c.get("/health").headers["X-Moooney-Version"] == APP_VERSION
        assert f"window.APP_VERSION = {json.dumps(APP_VERSION)}" in c.get("/").text
    from moooney.config import load_settings

    conn = repo.connect(load_settings(settings).paths.db_path)
    items = detect_recurring(conn, conn.execute("SELECT max(date) FROM transactions").fetchone()[0])
    assert items
    store_recurring(conn, items[1:], "t0")  # la web ya la guardó al pintar: se parte de una distinta
    store_recurring(conn, items, "t1")
    store_recurring(conn, items, "t2")  # misma detección: no reescribe
    assert {r[0] for r in conn.execute("SELECT updated_at FROM recurring")} == {"t1"}
    store_recurring(conn, items[1:], "t3")  # cambia: sí
    assert {r[0] for r in conn.execute("SELECT updated_at FROM recurring")} == {"t3"}
    assert conn.execute("SELECT count(*) FROM recurring").fetchone()[0] == len(items) - 1
