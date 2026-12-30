"""Robustez. Datos inventados."""

import io
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor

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
        assert r.status_code == 200 and "default-src 'self'" in r.headers["Content-Security-Policy"]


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
    # misma fórmula que el JavaScript de Inversiones: 1000 € aportados + 100 €/mes al 4 % durante un año
    import moooney.analytics.forecast as f

    monkeypatch.setattr(f, "savings_track", lambda *a, **k: {
        "months": ["2026-01"], "cuenta": [0.0], "aparte": [0.0], "apartado": 0.0, "aparte_previo": 0.0, "invertido": [1000.0], "valor": [1000.0], "aportado": [1000.0],
        "completo": "2026-01", "sin_valorar": 0.0, "media_cuenta": 0.0, "media_aparte": 0.0, "media_inversion": 100.0, "meses_media": 1,
        "saldo_inicial": None, "sin_explicar": 0.0})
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


def test_una_anulacion_sigue_a_su_comercio(tmp_path):
    """Cargo, anulación y otra vez el cargo: cuenta uno, en su comercio, y no se da por cobrado dos veces."""
    from moooney.analytics.alerts import duplicate_charge_alerts
    from moooney.analytics.duplicates import candidates
    from moooney.analytics.period_summary import top_merchants_between
    from moooney.categorize.keys import backfill_clean_keys
    from moooney.categorize.taxonomy import load_taxonomy
    from moooney.web.service import set_merchant_category

    conn = repo.connect(tmp_path / "x.db")
    cargo, anula = "PAGO MOVIL EN BAR INVENTADO, TOLEDO ES, TARJ. :*1", "ANULACION PAGO MOVIL EN BAR INVENTADO, TOLEDO ES, TARJ. :*1"

    def mete(fp, concepto, importe, dia="2026-11-26"):
        with conn:
            conn.execute("INSERT INTO transactions (fingerprint, date, concept, amount, account, created_at)"
                         " VALUES (?, ?, ?, ?, 'c', 't')", (fp, dia, concepto, importe))

    mete("a", cargo, -2.5), mete("b", anula, 2.5), mete("c", cargo, -2.5)
    backfill_clean_keys(conn)
    assert {r[0] for r in conn.execute("SELECT concept_clean FROM transactions")} == {"BAR INVENTADO", "DEVOLUCION BAR INVENTADO"}
    tax = load_taxonomy(REPO_CONFIG / "categories.yaml")
    for categoria, sub, flujo in (("Alimentacion", "restaurantes", "expense"), ("Transferencias", "a particular", "transfer_internal")):
        assert set_merchant_category(conn, tax, "BAR INVENTADO", categoria, flujo, sub) == 2
        assert {tuple(r) for r in conn.execute("SELECT category, subcategory, flow_type FROM transactions")} == {(categoria, sub, flujo)}
    set_merchant_category(conn, tax, "BAR INVENTADO", "Alimentacion", None, "restaurantes")
    mes = ("2026-11-01", "2026-11-30")
    [top] = top_merchants_between(conn, *mes)
    assert (top["key"], top["category"], top["n"], top["total"]) == ("BAR INVENTADO", "Alimentacion", 2, 2.5)
    assert candidates(conn) == [] and duplicate_charge_alerts(conn, "2026-11-27") == []
    mete("d", cargo, -2.5)  # un tercer cargo sin anular sí es sospechoso
    backfill_clean_keys(conn)
    assert len(candidates(conn)) == 1
    # lo que el usuario corrige en la propia devolución manda
    set_merchant_category(conn, tax, "DEVOLUCION BAR INVENTADO", "Ingresos", "income", "otros ingresos")
    set_merchant_category(conn, tax, "BAR INVENTADO", "Ocio", None, "cultura")
    assert conn.execute("SELECT category FROM transactions WHERE amount > 0").fetchone()[0] == "Ingresos"


def test_un_recibo_devuelto_resta_del_comercio_que_lo_cobro(tmp_path):
    """«GESTION DEVOLUCIONES» no dice qué recibo es: se sabe por el importe, y si hay dudas no se adivina."""
    conn = repo.connect(tmp_path / "x.db")

    def mete(fp, dia, clave, importe):
        with conn:
            conn.execute("INSERT INTO transactions (fingerprint, date, concept, concept_clean, amount, account, created_at)"
                         " VALUES (?, ?, ?, ?, ?, 'c', 't')", (fp, dia, clave, clave, importe))

    with conn:
        conn.execute("INSERT INTO merchants (key, category, subcategory, flow_type, source, confidence, updated_at)"
                     " VALUES ('SEGUROS INVENTADOS', 'Seguros', 'hogar', 'expense', 'clef', 0.9, 't')")
    mete("viejo", "2026-01-09", "OTRO SEGURO", -123.45), mete("cargo", "2026-11-09", "SEGUROS INVENTADOS", -123.45)
    mete("vuelta", "2026-11-09", "GESTION DEVOLUCIONES EJEMPLO", 123.45)
    apply_refunds(conn)
    fila = conn.execute("SELECT concept_clean, category, subcategory, flow_type FROM transactions WHERE amount > 0").fetchone()
    assert tuple(fila) == ("DEVOLUCION SEGUROS INVENTADOS", "Seguros", "hogar", "expense")
    # dos comercios cobraron lo mismo: se queda como estaba
    mete("a", "2026-12-01", "LUZ INVENTADA", -30), mete("b", "2026-12-02", "GAS INVENTADO", -30)
    mete("c", "2026-12-05", "GESTION DEVOLUCIONES EJEMPLO", 30)
    apply_refunds(conn)
    assert conn.execute("SELECT concept_clean FROM transactions WHERE amount = 30").fetchone()[0].startswith("GESTION")


def test_una_compra_con_tarjeta_no_puede_ser_un_traspaso():
    from moooney.categorize.pipeline import KeyJob, build_questions, questions_for
    from moooney.categorize.taxonomy import load_taxonomy

    q = build_questions(load_taxonomy(REPO_CONFIG / "categories.yaml"))
    compra = questions_for(KeyJob("DANIEL INVENTADO G", 1, -15, None, "compra con tarjeta"), q)
    assert "Transferencias" not in compra["category"]["criteria"] and "transfer_internal" not in compra["flow_type"]["criteria"]
    assert "Otros" in compra["category"]["criteria"] and "Transferencias" in q["category"]["criteria"]  # no toca las originales
    for clave, op in (("PAGO A PARTICULAR ABCD", "compra con tarjeta"), ("TRASPASO", "transferencia"), ("X", None)):
        assert questions_for(KeyJob(clave, 1, -15, None, op), q) is q


def test_dos_apuntes_con_su_propio_saldo_no_son_un_repetido(tmp_path):
    from moooney.analytics.duplicates import candidates

    conn = repo.connect(tmp_path / "x.db")

    def mete(fp, clave, saldo):
        with conn:
            conn.execute("INSERT INTO transactions (fingerprint, date, concept, concept_clean, amount, balance, account, created_at)"
                         " VALUES (?, '2026-05-13', ?, ?, -1, ?, 'c', 't')", (fp, clave, clave, saldo))

    mete("a", "PAN", 100), mete("b", "PAN", 99)
    assert candidates(conn) == []
    mete("c", "CAFE", 98), mete("d", "CAFE", 98)  # el mismo saldo: el mismo apunte dos veces
    mete("e", "TREN", 97), mete("f", "TREN", None)  # sin saldo no se puede saber
    assert {g.key for g in candidates(conn)} == {"CAFE", "TREN"}


def test_la_demo_se_crea_una_sola_vez_con_varias_peticiones(tmp_path, monkeypatch):
    """La primera visita pide varias páginas a la vez; crear la demo dos veces tumbaba el proceso."""
    from types import SimpleNamespace

    from moooney.web.app import demo_settings_path

    veces = []

    def crea(target, *, source_config):
        veces.append(1)
        (target / "config").mkdir(parents=True, exist_ok=True)
        time.sleep(0.05)
        (target / "config" / "settings.yaml").touch()
        (target / "moooney.db").touch()

    monkeypatch.setattr("moooney.demo.build_demo", crea)
    ajustes = SimpleNamespace(paths=SimpleNamespace(db_path=tmp_path / "moooney.db"))
    with ThreadPoolExecutor(4) as hilos:
        list(hilos.map(lambda _: demo_settings_path(ajustes, tmp_path), range(4)))
    assert len(veces) == 1
