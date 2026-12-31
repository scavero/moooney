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


def test_no_se_dice_de_ello_que_suba_ni_que_haya_que_recortarlo(conn):
    from moooney.analytics import trends
    from moooney.report.advice import build_payload
    from moooney.web.queries import income_sources

    meses = [f"2025-{m:02d}" for m in range(1, 13)]
    sube = trends.analyze(trends.SIN_CATEGORIA, [100.0] * 9 + [300.0] * 3, meses, ["2026-01"])
    sube.core = 0.5
    assert not sube.estable and not trends.cambian([sube])
    texto = trends.en_markdown(trends.frases(sube, [sube]))
    assert texto.count("(sin categoría)") == 1 and "Pon categoría a tus comercios" in texto  # solo el total, que aquí es ese mismo
    # y sí lo que se sabe: de dónde sale y qué comercio pesa más
    for i, importe in enumerate([-30, -500, 1000]):
        _mete(conn, i, importe)
    assert [s["sub"] for s in income_sources(conn, "2026-01-01", "2026-01-31")] == ["(sin categoría)"]
    assert build_payload(conn, "2026-01")["categorias"][0]["comercio_principal"]["comercio"] == "Tienda 1"


@pytest.mark.parametrize("concepto", ["REFUND Nordic Gear 55", "Refund from Nordic Gear", "DEVOLUCION NORDIC GEAR"])
def test_una_devolucion_en_otro_idioma_va_con_su_comercio(concepto):
    from moooney.categorize.normalize import clean_concept

    assert clean_concept(concepto) == "DEVOLUCION NORDIC GEAR"


def _pon(conn, fecha, concepto, importe, cuenta="****0001"):
    """Como al importar: solo el concepto; la clave la calcula `backfill_clean_keys`."""
    with conn:
        n = conn.execute("SELECT COUNT(*) FROM transactions").fetchone()[0]
        conn.execute("INSERT INTO transactions (fingerprint, date, concept, amount, account, created_at) VALUES (?, ?, ?, ?, ?, 't')",
                     (f"p{n}", fecha, concepto, importe, cuenta))


def _cuenta(conn, mes="2026-03"):
    from moooney.analytics.metrics import build_report
    from moooney.categorize.keys import backfill_clean_keys

    backfill_clean_keys(conn)
    s = build_report(conn, mes).summary
    return round(s.income, 2), round(s.expenses, 2)


def test_un_traspaso_entre_cuentas_propias_no_es_gasto_ni_ingreso(conn):
    _pon(conn, "2026-03-05", "Envío a mi otro banco", -1000)
    assert _cuenta(conn) == (0, 1000)  # con una sola cuenta no se puede saber
    _pon(conn, "2026-03-07", "Recepción de mi banco", 1000, "****0002")
    assert _cuenta(conn) == (0, 0)
    assert [transactions_totals(conn)[k] for k in ("sin_n", "fuera_n")] == [0, 2]
    assert transactions_totals(conn, q="NO HAY NADA ASI")["sin_n"] == 0
    _pon(conn, "2026-03-20", "Envío a mi otro banco", -300)
    _pon(conn, "2026-03-24", "Recepción de mi banco", 300, "****0002")  # cuatro días: ya no se da por el mismo dinero
    _pon(conn, "2026-03-10", "COMPRA EN TIENDA, MADRID", -40)
    _pon(conn, "2026-03-10", "Venta de una silla", 40, "****0002")  # una compra no es un traspaso
    assert _cuenta(conn) == (340, 340)


def test_ponerle_categoria_a_media_transferencia_no_deja_suelta_la_otra_mitad(conn):
    from moooney.categorize.pipeline import apply_refunds

    _pon(conn, "2026-03-05", "Envío a mi otro banco", -1000)
    _pon(conn, "2026-03-05", "Recepción de mi banco", 1000, "****0002")
    assert _cuenta(conn) == (0, 0)
    clave = conn.execute("SELECT concept_clean FROM transactions WHERE amount < 0").fetchone()[0]
    for flujo, sale in (("transfer_internal", (0, 0)), ("expense", (1000, 1000))):
        repo.propagate_to_transactions(conn, key=clave, category="Transferencias", subcategory=None, flow_type=flujo, confidence=1.0)
        apply_refunds(conn)
        assert _cuenta(conn) == sale


@pytest.mark.parametrize("pago", ["PAYMENT THANK YOU", "PAGO TARJETA", "Abono recibido"])
def test_el_pago_de_la_tarjeta_no_borra_lo_comprado_con_ella(conn, pago):
    for dia, concepto, importe in ((10, "COMPRA EN SUPER INVENTADO", -120), (18, "COMPRA EN ROPA INVENTADA", -80), (31, pago, 200)):
        _pon(conn, f"2026-03-{dia}", concepto, importe, "tarjeta ****1234")
    assert _cuenta(conn) == (0, 200)
    _pon(conn, "2026-03-20", "COMPRA EN ROPA INVENTADA", 30, "tarjeta ****1234")  # esto sí es una devolución
    assert _cuenta(conn) == (0, 170)


@pytest.mark.parametrize("cobro", ["CARGO TARJETA CREDITO 1234", "Recibo tarjeta Visa", "Credit card payment", "Kreditkartenabrechnung"])
def test_las_compras_de_la_tarjeta_y_su_cobro_no_se_suman(conn, cobro):
    from moooney.categorize.pipeline import apply_rules, pending_jobs
    from moooney.categorize.rules import load_rules
    from tests.test_periods import REPO_CONFIG

    _pon(conn, "2026-03-10", "COMPRA EN SUPER INVENTADO", -120, "tarjeta ****1234")
    _pon(conn, "2026-03-18", "COMPRA EN ROPA INVENTADA", -80, "tarjeta ****1234")
    _pon(conn, "2026-03-31", cobro, -200)
    _cuenta(conn)
    apply_rules(conn, pending_jobs(conn), load_rules(REPO_CONFIG / "rules.yaml"))
    assert _cuenta(conn) == (0, 200)


def test_lo_devuelto_resta_aunque_el_comercio_no_tenga_categoria(conn):
    _pon(conn, "2026-03-10", "COMPRA EN TIENDA Z", -100)
    _pon(conn, "2026-03-12", "DEVOLUCION COMPRA EN TIENDA Z", 100)
    _pon(conn, "2026-03-15", "DEVOLUCION DE LA RENTA", 50)  # sin compras ahí no es una devolución de un gasto
    assert _cuenta(conn) == (50, 0)


def test_ni_un_abono_suelto_ni_la_nomina_sin_categoria_estropean_la_prevision(conn):
    from moooney.analytics import forecast, recurring

    for m in ("01", "02", "03", "04"):
        _pon(conn, f"2026-{m}-01", "Abono salario empresa", 2000)
        _pon(conn, f"2026-{m}-20", "Proveedor inventado", 100 if m == "04" else -100)
        _pon(conn, f"2026-{m}-28", "COMPRA EN SUPER INVENTADO", -300)
    _cuenta(conn)
    assert {i.key: i.flow_type for i in recurring.detect_recurring(conn, "2026-05-02")}["PROVEEDOR INVENTADO"] == "expense"
    assert forecast.ingreso_al_dia(conn, ["2026-03", "2026-04"]) == {}  # la nómina de un mes no se reparte por días


def test_sin_categorias_no_hay_nota_de_solvencia_sino_lo_que_falta(conn):
    from moooney.analytics import score

    for m in ("01", "02", "03", "04"):
        _pon(conn, f"2026-{m}-01", "Abono salario empresa", 2500)
        _pon(conn, f"2026-{m}-10", "Fondo que no conozco", -1000)
        _pon(conn, f"2026-{m}-28", "COMPRA EN SUPER INVENTADO", -1500)
    _pon(conn, "2026-04-30", "COMPRA EN CAFE", -2)
    _cuenta(conn)
    assert score.score(conn, "2026-04-30", "2026-01-01") is None
    assert "no tiene categoría" in score.faltan(conn, "2026-04-30", "2026-01-01")[0]


def test_el_asistente_y_los_hallazgos_lo_ven(conn):
    from moooney.analytics.insights import build_insights
    from moooney.chat import tools

    _pon(conn, "2026-03-10", "COMPRA EN TIENDA Z", -300)
    _pon(conn, "2026-03-11", "COMPRA EN CAFE", -30)
    _cuenta(conn)
    ctx, args = tools.Context(conn), {"mes": "2026-03", "categoria": "(sin categoría)"}
    assert tools.gasto_por_categoria(ctx, args)["ultimos_12_meses"][-1]["gasto"] == 330
    assert tools.comercios_top(ctx, args)["comercios"][0]["comercio"] == "TIENDA Z"
    assert any(i.kind == "top_merchant" and i.title.startswith("Tienda Z") for i in build_insights(conn, "2026-03")[0])


@pytest.mark.parametrize("concepto", ["PAGO CON TARJETA EN MERCADONA", "COMPRA TARJ. 1234XX MERCADONA", "Pago tarjeta Mercadona"])
def test_la_tarjeta_delante_no_se_come_el_comercio(concepto):
    from moooney.categorize.normalize import clean_concept

    assert clean_concept(concepto) == "MERCADONA"


def test_el_resumen_avisa_si_mucho_dinero_no_tiene_categoria(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from moooney.config import load_settings
    from moooney.demo import build_demo
    from moooney.web.app import create_app
    from tests.test_periods import REPO_CONFIG

    monkeypatch.setenv("MOOONEY_OFFLINE", "1")
    ajustes = build_demo(tmp_path / "demo", source_config=REPO_CONFIG, months=2)
    c = repo.connect(load_settings(ajustes).paths.db_path)
    web = TestClient(create_app(ajustes))
    assert "del dinero de este periodo" not in web.get("/").text  # todo clasificado: nada cambia en pantalla
    with c:
        c.execute("DELETE FROM alerts")
        c.execute("DELETE FROM transactions")
    for i, importe in enumerate([-700, 240]):  # un Bizum recibido de 240 y 700 de gasto ya clasificado
        _mete(c, i, importe)
    repo.propagate_to_transactions(c, key="TIENDA 0", category="Vivienda", subcategory=None, flow_type="expense", confidence=1.0)
    for pagina in ("/?month=2026-01", "/?period=2026-Q1"):
        t = web.get(pagina).text.replace("\xa0", " ")
        assert "El 26 % del dinero de este periodo no tiene categoría" in t and '<a href="/merchants">Ponérsela por comercio</a>' in t
    _mete(c, 2, -100)
    repo.propagate_to_transactions(c, key="TIENDA 2", category="Vivienda", subcategory=None, flow_type="expense", confidence=1.0)
    assert "del dinero de este periodo" not in web.get("/?month=2026-01").text  # 23 %: por debajo del umbral de la solvencia
    c.close()
