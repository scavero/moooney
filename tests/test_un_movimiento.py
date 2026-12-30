"""La categoría de un solo movimiento. Todo inventado."""

import re

from fastapi.testclient import TestClient

from moooney.analytics.metrics import monthly_summary
from moooney.categorize.keys import backfill_clean_keys, rebuild_clean_keys
from moooney.categorize.taxonomy import load_taxonomy
from moooney.db import repo
from moooney.demo import build_demo
from moooney.ingest.load import undo_import
from moooney.web import service
from moooney.web.app import create_app
from moooney.web.queries import transactions_all
from tests.test_bizum import MOVS, RECIBIDO, REPO_CONFIG, SIN_NOTA, cat, cuadre, mete
from tests.test_bizum import base as base  # la base de 2.7.0


def _id(conn, huella):
    return conn.execute("SELECT id FROM transactions WHERE fingerprint = ?", (huella,)).fetchone()[0]


def test_la_categoria_de_un_solo_movimiento_aguanta_todo_y_se_deshace(base):  # noqa: F811
    conn, settings, paths = base
    tax = load_taxonomy(REPO_CONFIG / "categories.yaml")
    service.job_categorize(settings, paths, lambda _l: None, no_llm=True)
    ahorro = cuadre(conn)
    suya = ("Ocio", "cultura", "expense")
    assert service.set_transaction_category(conn, tax, _id(conn, SIN_NOTA), "Ocio|cultura") == 1
    assert cat(conn, SIN_NOTA) == suya and cat(conn, "2026-06-5")[0] == "Transferencias"
    assert cuadre(conn) == ahorro
    fila = next(t for t in transactions_all(conn, month="2026-07") if t["fingerprint"] == SIN_NOTA)
    assert (fila["source"], fila["category"], fila["suelto"]) == ("user", "Ocio", 1)

    service.set_merchant_category(conn, tax, RECIBIDO, "Ingresos|otros ingresos", None)  # corregir el comercio
    assert cat(conn, SIN_NOTA) == suya and cat(conn, "2026-06-5")[0] == "Ingresos"
    service.undo_merchant_category(conn, tax, RECIBIDO, "", paths=paths)
    rebuild_clean_keys(conn)
    service.job_categorize(settings, paths, lambda _l: None, no_llm=True, refresh=True, rebuild=True)
    assert cat(conn, SIN_NOTA) == suya
    repo.remove_transaction(conn, _id(conn, SIN_NOTA), "borrado", now="t")  # apartar y restaurar
    repo.restore_transaction(conn, conn.execute("SELECT id FROM transactions_removed").fetchone()[0])
    assert cat(conn, SIN_NOTA) == suya
    undo_import(conn, settings, 1)  # quitar el extracto y volver a subirlo
    assert conn.execute("SELECT COUNT(*) FROM transactions").fetchone()[0] == 0
    with conn:
        conn.execute("INSERT INTO imports (id, sha256, filename, imported_at, rows_total, rows_new) VALUES (1, 'x', 'x.xlsx', 't', 1, 1)")
    mete(conn, [(SIN_NOTA, "2026-07-06", MOVS[5][1], 25.0)])
    service.job_categorize(settings, paths, lambda _l: None, no_llm=True)
    assert cat(conn, SIN_NOTA) == suya

    assert repo.clear_override(conn, _id(conn, SIN_NOTA)) == 1
    assert cat(conn, SIN_NOTA) == ("Transferencias", "bizum recibido", "expense")
    assert repo.clear_override(conn, _id(conn, SIN_NOTA)) == 0 == repo.set_override(conn, 99999, category="Ocio", subcategory=None, flow_type="expense", now="t")


def test_todos_los_de_la_misma_nota_y_los_que_lleguen(tmp_path):
    conn = repo.connect(tmp_path / "t.db")
    tax = load_taxonomy(REPO_CONFIG / "categories.yaml")
    mete(conn, [("a", "2026-07-01", "BIZUM DE Persona Uno CONCEPTO Pepín", 20.0), ("b", "2026-07-08", "BIZUM DE Persona Dos CONCEPTO: PEPIN", 20.0),
                 ("c", "2026-07-09", "BIZUM DE Persona Uno CONCEPTO Pepín y Ana", 20.0), ("d", "2026-07-09", "BIZUM A FAVOR DE Persona Uno CONCEPTO Pepín", -5.0)])
    backfill_clean_keys(conn)
    assert service.set_transaction_category(conn, tax, _id(conn, "a"), "Ingresos|otros ingresos", con_su_nota=True) == 2
    mete(conn, [("e", "2026-07-15", "BIZUM DE Persona Uno CONCEPTO pepin", 20.0)])
    backfill_clean_keys(conn)
    ingreso = ("Ingresos", "otros ingresos", "income")
    assert [cat(conn, h) == ingreso for h in "abcde"] == [True, True, False, False, True]
    assert repo.clear_override(conn, _id(conn, "e")) == 3
    assert not conn.execute("SELECT COUNT(*) FROM overrides").fetchone()[0] and cat(conn, "a")[0] is None


def test_la_correccion_de_un_cobro_de_tarjeta_no_lo_cuenta_dos_veces(tmp_path):
    conn = repo.connect(tmp_path / "t.db")
    mete(conn, [("liq", "2026-07-31", "LIQUIDACION DE TARJETAS DE CREDITO", -30.0)])
    with conn:
        conn.executemany("INSERT INTO transactions (fingerprint, date, concept, amount, account, created_at) VALUES (?, ?, 'COMPRA EN TIENDA INVENTADA', ?, 'tarjeta', 't')",
                         [("t1", "2026-07-02", -10.0), ("t2", "2026-07-20", -20.0)])
    repo.set_override(conn, _id(conn, "liq"), category="Tarjeta de credito", subcategory="liquidacion", flow_type="card_settlement", now="t")
    assert cat(conn, "liq")[2] == repo.COVERED_FLOW and monthly_summary(conn, "2026-07").expenses == 30


def test_corregir_uno_desde_movimientos(tmp_path, monkeypatch):
    monkeypatch.setenv("MOOONEY_OFFLINE", "1")
    app = create_app(build_demo(tmp_path / "demo", source_config=REPO_CONFIG, months=6))
    db = tmp_path / "demo" / "moooney.db"
    conn = repo.connect(db)
    ids = [r[0] for r in conn.execute("SELECT id FROM transactions WHERE concept_clean = ? ORDER BY date DESC", (RECIBIDO,))]
    with TestClient(app) as c:
        def opciones():
            pagina = c.get(f"/transactions?key={RECIBIDO}").text
            return re.search(rf'id="more-{ids[0]}".*?</dl>', pagina, re.S)[0]

        assert "Solo este" in opciones() and "Usar la de su comercio" not in opciones()
        r = c.post(f"/transactions/{ids[0]}/category", data={"category": "Ingresos|otros ingresos"})
        assert r.status_code == 204 and "tx-changed" in r.headers["HX-Trigger"] and f"tx={ids[0]}" in r.headers["X-Toast"]
        cats = dict(conn.execute("SELECT id, category FROM transactions WHERE concept_clean = ?", (RECIBIDO,)).fetchall())
        assert cats.pop(ids[0]) == "Ingresos" and set(cats.values()) == {"Transferencias"}
        assert "Usar la de su comercio" in opciones()
        assert ";Ingresos;otros ingresos;income;" in c.get(f"/transactions/export.csv?key={RECIBIDO}").text
        assert c.post(f"/transactions/{ids[0]}/category/undo").status_code == 204
        assert "Usar la de su comercio" not in opciones()
        c.post(f"/transactions/{ids[0]}/category", data={"category": "Ocio|cultura"})
        assert "Corrección deshecha" in c.get(f"/transactions?key={RECIBIDO}&tx={ids[0]}&undo=1", headers={"Sec-Fetch-Site": "same-origin"}).text and "Usar la de su comercio" not in opciones()
        assert c.post(f"/transactions/{ids[0]}/category", data={"category": "Inventada"}).status_code == 400
        assert c.post("/transactions/999999/category", data={"category": "Ocio|cultura"}).status_code == 404
    conn.close()
