"""Auditoría 2026-11, bloque F. Datos inventados."""

import io
import zipfile

import pytest
from fastapi.testclient import TestClient

from moooney.analytics.forecast import savings_summary
from moooney.categorize.pipeline import apply_refunds
from moooney.db import repo
from moooney.demo import build_demo
from moooney.ingest.upload import _xlsx_sano
from moooney.llm.anonymize import AnonymizeError, assert_safe_text
from moooney.web.app import _host_allowed, create_app
from tests.test_phase5 import REPO_CONFIG


@pytest.mark.parametrize("texto", ["ES66-0081-5700-2345-6789-0123", "4111.1111.1111.1111", "X1234567L",
                                   "600 123 456", "+34 600-123-456", "ana@ejemplo.es"])
def test_la_barrera_para_datos_con_separadores(texto):
    with pytest.raises(AnonymizeError):
        assert_safe_text(f"clave {texto}", max_chars=200)


def test_la_barrera_deja_pasar_agregados():
    assert assert_safe_text('{"mes":"2026-11","gastos":[600, 120, 456],"dia":"2026-11-28"}', max_chars=200)


def test_host_sin_contrasena():
    assert all(map(_host_allowed, ["127.0.0.1:8765", "localhost:8765", "[::1]:8765", "192.168.1.5"]))
    assert not _host_allowed("rebind.example:8765")


def test_web_sin_contrasena_rechaza_dominios_ajenos(tmp_path, monkeypatch):
    monkeypatch.setenv("MOOONEY_OFFLINE", "1")
    monkeypatch.delenv("MOOONEY_ALLOWED_HOSTS")
    with TestClient(create_app(build_demo(tmp_path / "d", source_config=REPO_CONFIG, months=3)),
                    base_url="http://rebind.example") as c:
        assert c.get("/").status_code == 400
    with TestClient(create_app(build_demo(tmp_path / "e", source_config=REPO_CONFIG, months=3)),
                    base_url="http://127.0.0.1:8765") as c:
        r = c.get("/")
        assert r.status_code == 200 and r.headers["Content-Security-Policy"] == "frame-ancestors 'none'"


def test_zip_bomb_se_rechaza():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("xl/workbook.xml", "<x/>")
        z.writestr("relleno.bin", b"\0" * (201 * 1024 * 1024))
    assert not _xlsx_sano(buf.getvalue())


def test_zip_corrupto_o_bomb_renombrado_a_xls_se_rechaza(tmp_path):
    from moooney.ingest.upload import save_upload

    res = save_upload(tmp_path / "excel", "falso.xls", b"PK\x03\x04no-es-un-zip-valido")
    assert not res.ok and "dañado" in res.message

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("xl/workbook.xml", "<x/>")
        z.writestr("relleno.bin", b"\0" * (201 * 1024 * 1024))
    res_bomb = save_upload(tmp_path / "excel", "bomba.xls", buf.getvalue())
    assert not res_bomb.ok and "dañado" in res_bomb.message


def test_devolucion_resta_del_gasto_de_su_comercio(tmp_path):
    conn = repo.connect(tmp_path / "x.db")
    with conn:
        for i, (k, amt) in enumerate((("TIENDA ROPA", -60), ("DEVOLUCION TIENDA ROPA", 60))):
            conn.execute("INSERT INTO transactions (fingerprint, date, concept, concept_clean, amount, account,"
                         " created_at) VALUES (?, '2026-11-01', ?, ?, ?, 'c', 't')", (f"f{i}", k, k, amt))
        conn.execute("INSERT INTO merchants (key, category, subcategory, flow_type, source, confidence, updated_at)"
                     " VALUES ('TIENDA ROPA', 'Ropa', 'otros', 'expense', 'clef', 0.9, 't')")
        conn.execute("INSERT INTO merchants (key, category, subcategory, flow_type, source, confidence, updated_at)"
                     " VALUES ('DEVOLUCION TIENDA ROPA', 'Ingresos', 'otros', 'income', 'clef', 0.9, 't')")
    assert apply_refunds(conn) == 1
    assert conn.execute("SELECT category, flow_type FROM transactions WHERE amount > 0").fetchone()[:] == (
        "Ropa", "expense")
    assert apply_refunds(conn) == 0  # idempotente


def test_proyeccion_con_interes_valor_conocido(tmp_path, monkeypatch):
    # misma fórmula que el JavaScript de Tendencias: 1000 € aportados + 100 €/mes al 4 % durante un año
    import moooney.analytics.forecast as f

    monkeypatch.setattr(f, "savings_track", lambda *a, **k: {
        "months": ["2026-01"], "cuenta": [0.0], "invertido": [1000.0], "media_cuenta": 0.0,
        "media_inversion": 100.0, "meses_media": 1})
    p = savings_summary(None, "2026-01-31", years=1, rate=0.04)["proyeccion_si_sigue_igual"]
    assert p["inversion_con_intereses"] == 2262  # 1000·1,04 + 12 aportaciones capitalizadas


def test_calendario_de_recurrentes(tmp_path, monkeypatch):
    monkeypatch.setenv("MOOONEY_OFFLINE", "1")
    with TestClient(create_app(build_demo(tmp_path / "d", source_config=REPO_CONFIG, months=8))) as c:
        r = c.get("/recurring.ics")
        assert r.status_code == 200 and r.headers["content-type"].startswith("text/calendar")
        assert r.text.startswith("BEGIN:VCALENDAR") and r.text.count("BEGIN:VEVENT") > 0
        assert "\r\n" in r.text and "Calendario (.ics)" in c.get("/alerts").text
        assert c.get("/health").text == "ok"
