"""Un movimiento sin categoría cuenta por su signo: sin modelo configurado, el Resumen no puede decir que has gastado 0."""

import pytest

from moooney.db import repo
from moooney.web.queries import transactions_totals


@pytest.fixture
def conn(tmp_path):
    c = repo.connect(tmp_path / "x.db")
    yield c
    c.close()


def _mete(conn, i, importe, cuenta="banco"):
    with conn:
        conn.execute("INSERT INTO transactions (fingerprint, date, concept, concept_clean, amount, account, created_at)"
                     " VALUES (?, '2026-01-05', 'X', ?, ?, ?, 't')", (f"f{i}", f"TIENDA {i}", importe, cuenta))


def _flujos(conn):
    return [r[0] for r in conn.execute("SELECT flow_type FROM transactions ORDER BY id")]


def test_cuentan_por_su_signo_y_en_una_tarjeta_todo_es_gasto(conn):
    for i, (importe, cuenta) in enumerate([(-30, "banco"), (100, "banco"), (-20, "tarjeta ****0000"), (5, "tarjeta ****0000")]):
        _mete(conn, i, importe, cuenta)
    assert _flujos(conn) == ["expense", "income", "expense", "expense"]
    t = transactions_totals(conn)
    assert (t["income"], t["expenses"], t["sin_n"], t["fuera_n"]) == (100, 45, 4, 0)


def test_la_categoria_manda_y_al_quitarla_vuelve_a_su_signo(conn):
    _mete(conn, 0, -500)
    repo.propagate_to_transactions(conn, key="TIENDA 0", category="Transferencias", subcategory=None, flow_type="transfer_internal", confidence=1.0)
    assert _flujos(conn) == ["transfer_internal"]
    with conn:
        conn.execute("UPDATE transactions SET category = NULL, flow_type = NULL")
    assert _flujos(conn) == ["expense"]


def test_una_base_de_antes_se_pone_al_dia_al_abrirla(tmp_path):
    c = repo.connect(tmp_path / "x.db")
    c.executescript("DROP TRIGGER flujo_al_entrar; DROP TRIGGER flujo_al_vaciar")
    _mete(c, 0, -30)
    assert _flujos(c) == [None]
    c.close()
    repo._SCHEMA_OK.clear()  # como al arrancar la versión nueva
    c = repo.connect(tmp_path / "x.db")
    assert _flujos(c) == ["expense"]
    c.close()


def test_sin_modelo_se_ponen_a_mano_empezando_por_los_que_mas_pesan(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from moooney.config import load_settings
    from moooney.demo import build_demo
    from moooney.web.app import create_app
    from tests.test_periods import REPO_CONFIG

    monkeypatch.setenv("MOOONEY_OFFLINE", "1")
    ajustes = build_demo(tmp_path / "demo", source_config=REPO_CONFIG, months=2)
    c = repo.connect(load_settings(ajustes).paths.db_path)
    with c:
        c.execute("DELETE FROM transactions")
        c.execute("DELETE FROM merchants")
    for i, importe in enumerate([-40, -900, 2000]):
        _mete(c, i, importe)
    web = TestClient(create_app(ajustes), headers={"Origin": "http://testserver"})
    assert "Ponérsela por comercio" in web.get("/pipeline").text  # y no un botón que sin modelo no hace nada
    t = web.get("/merchants").text
    assert "1 de 3" in t and '<h2 class="key">Tienda 2</h2>' in t and "Confirmar" not in t
    assert 'name="category" value="Ingresos"' in t and 'name="category" value="Vivienda"' not in t  # se sugiere según su signo
    assert web.post("/merchants/TIENDA 2/category", data={"category": ["", "Ingresos"]}).status_code == 200
    t = web.get("/merchants").text
    assert "1 de 2" in t and '<h2 class="key">Tienda 1</h2>' in t and 'name="category" value="Vivienda"' in t
    # al deshacerlo vuelve a la cola
    assert web.post("/merchants/TIENDA 2/category/undo").status_code == 200
    assert "1 de 3" in web.get("/merchants").text
    c.close()
