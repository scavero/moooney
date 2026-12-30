"""Cifras que engañaban (1.43.0): recurrentes, cobros pendientes de tarjeta, avisos y comparaciones. Todo inventado."""

import pytest

from moooney.analytics.alerts import Alert, store_alerts
from moooney.analytics.forecast import savings_track
from moooney.analytics.insights import build_insights
from moooney.analytics.metrics import itemized_since
from moooney.analytics.period_summary import period_summary
from moooney.analytics.periods import parse_period
from moooney.analytics.recurring import detect_recurring
from moooney.categorize.keys import rebuild_clean_keys
from moooney.categorize.normalize import clean_concept
from moooney.db import repo
from moooney.web.queries import cambio_del_mes, trends_analysis


@pytest.fixture()
def conn(tmp_path):
    return repo.connect(tmp_path / "t.db")


def _mete(conn, filas):
    """filas: (fecha, concepto, importe, categoría, flujo[, cuenta[, saldo]])."""
    with conn:
        for fecha, concepto, importe, cat, flujo, *resto in filas:
            n = conn.execute("SELECT COUNT(*) FROM transactions").fetchone()[0]
            cuenta, saldo = [*resto, "banco", None][0], (resto[1] if len(resto) > 1 else None)
            conn.execute(
                "INSERT INTO transactions (fingerprint, date, concept, concept_clean, amount, balance, account, created_at,"
                " category, flow_type) VALUES (?, ?, ?, ?, ?, ?, ?, '2025-01-01T00:00:00', ?, ?)",
                (f"f{n}", fecha, concepto, clean_concept(concepto), importe, saldo, cuenta, cat, flujo))


def _meses(n, anio=2025):
    return [f"{anio + (m // 12)}-{m % 12 + 1:02d}" for m in range(n)]


def test_el_importe_esperado_es_el_de_ahora_y_el_recibo_partido_se_suma(conn):
    _mete(conn, [(f"{m}-28", "NOMINA EMPRESA FICTICIA", 1500.0 if i < 9 else 2000.0, "Ingresos", "income")
                 for i, m in enumerate(_meses(12))])
    _mete(conn, [(f"{m}-01", "RECIBO SEGURO INVENTADO", a, "Seguros", "expense") for m in _meses(12) for a in (-30.0, -50.0)])
    r = {i.key: i for i in detect_recurring(conn, "2025-12-28")}
    assert r["NOMINA"].amount_avg == 2000 and r["SEGURO INVENTADO"].amount_avg == -80


def test_dos_contratos_con_la_misma_compania_son_un_recibo_mensual(conn):
    _mete(conn, [(f"{m}-15", "RECIBO LUZ INVENTADA, S.A. Nº RECIBO 0001", -60.0, "Vivienda", "expense") for m in _meses(12)])
    _mete(conn, [(f"{m}-04", "RECIBO LUZ INVENTADA SA Nº RECIBO 0002", -30.0, "Vivienda", "expense") for m in _meses(12)[3:]])
    # un medio de pago también llega como recibo, pero lo que se compra con él no es una factura
    for i, m in enumerate(_meses(12)):
        _mete(conn, [(f"{m}-{d:02d}", "RECIBO PAGOS INVENTADOS", -a, "Compras", "expense")
                     for d, a in ((3, 5.0 + 200 * (i % 3)), (4, 7.0 + 90 * (i % 2)))])
    r = {i.key: i for i in detect_recurring(conn, "2025-12-28")}
    assert set(r) == {"LUZ INVENTADA"}
    assert (r["LUZ INVENTADA"].period_label, r["LUZ INVENTADA"].amount_avg) == ("mensual", -90)
    assert r["LUZ INVENTADA"].next_expected.startswith("2026-01")


def test_lo_que_devuelve_la_empresa_no_es_la_nomina():
    base = "TRANSFERENCIA INMEDIATA DE EMPRESA FICTICIA ,, CONCEPTO "
    otra = clean_concept(base + "BONUS 2025")
    assert clean_concept(base + "GASTOS DESPLAZAMIENTOS ABRIL") == clean_concept(base + "DESPRAZAMENTOS MAIO") == otra + " GASTOS"
    assert clean_concept(base + "FTRA.INV/2025/0001") == otra + " FACTURA"
    envio = "TRANSFERENCIA A FAVOR DE EMPRESA FICTICIA CONCEPTO "
    assert clean_concept(envio + "GASTOS") == clean_concept(envio + "OTRA COSA")  # solo lo que te llega


def test_al_cambiar_la_clave_la_inversion_sigue_identificada(conn):
    _mete(conn, [("2025-01-02", "RECIBO PLAN INVENTADO Nº RECIBO 0001", -50.0, "Ahorro e inversion", "investment")])
    with conn:
        conn.execute("UPDATE transactions SET concept_clean = 'PLAN INVENTADO N'")
        conn.execute("INSERT INTO investments (key, state, ref, updated_at) VALUES ('PLAN INVENTADO N', 'confirmada', 'r', 't')")
    rebuild_clean_keys(conn)
    assert [r[:] for r in conn.execute("SELECT key, state, ref FROM investments")] == [("PLAN INVENTADO", "confirmada", "r")]


def _tarjeta(conn):
    """Dos meses cobrados y uno a medias. Una compra del 31 de marzo se cobra con las de abril: descuadra los dos meses."""
    t = "tarjeta ****0000"
    compra = "COMPRA EN TIENDA INVENTADA"
    _mete(conn, [("2025-02-03", compra, -10.0, "Compras", "expense", t), ("2025-02-10", compra, -20.0, "Compras", "expense", t),
                 ("2025-03-05", compra, -40.0, "Compras", "expense", t), ("2025-03-31", compra, -7.0, "Compras", "expense", t),
                 ("2025-04-04", compra, -5.0, "Compras", "expense", t), ("2025-04-09", compra, 2.0, "Compras", "expense", t)])
    liq = "LIQUIDACION DE LAS TARJETAS DE CREDITO DEL CONTRATO 0000 1111"
    _mete(conn, [("2025-03-01", liq, -30.0, "Tarjeta de credito", "card_settlement", "banco", 970.0),
                 ("2025-04-01", liq, -40.0, "Tarjeta de credito", "card_settlement", "banco", 930.0)])
    repo.mark_card_settlements(conn)


def test_cobro_pendiente_de_la_tarjeta(conn):
    _tarjeta(conn)
    assert repo.pending_card_charges(conn) == [("2025-05-01", "tarjeta ****0000", -10.0)]  # 7 + 5 - 2 devueltos
    _mete(conn, [("2025-05-02", "COMPRA EN OTRA", -1.0, "Compras", "expense")])  # ya tocaba y no ha llegado: está al caer
    assert repo.pending_card_charges(conn)[0][0] == "2025-05-03"


def test_sin_liquidacion_que_cuadre_no_se_inventa_el_cobro(conn):
    _mete(conn, [("2025-02-03", "COMPRA EN A", -10.0, "Compras", "expense", "tarjeta ****0000"),
                 ("2025-03-01", "LIQUIDACION TARJETAS DE CREDITO", -99.0, "Tarjeta de credito", "card_settlement")])
    assert repo.pending_card_charges(conn) == []


def test_los_avisos_de_presupuesto_siguen_al_presupuesto(conn):
    _mete(conn, [("2025-06-15", "COMPRA EN A", -1.0, "Ocio", "expense")])

    def aviso(cat, mes, texto):
        return Alert("budget_100", "critical", f"{mes}-01", texto, f"budget_100|{cat}|{mes}")

    store_alerts(conn, [aviso("Ocio", "2025-06", "30 de 25"), aviso("Otros", "2025-06", "60 de 55"), aviso("Ocio", "2025-03", "viejo")])
    assert store_alerts(conn, [aviso("Otros", "2025-06", "70 de 65")]) == 0  # el mismo aviso al día, no uno nuevo
    # Ocio ya no se pasa; el de marzo no se vuelve a calcular, así que se queda
    assert {r[0] for r in conn.execute("SELECT message FROM alerts")} == {"70 de 65", "viejo"}


def _con_y_sin_detalle(conn, telepeaje=False):
    """La tarjeta va en bloque hasta noviembre de 2025; su extracto empieza el 26 y desde entonces hay detalle."""
    meses = _meses(24)
    cobro, cat = ("LIQUIDACION DE TELEPEAJE", "Transporte") if telepeaje else ("LIQUIDACION TARJETAS DE CREDITO", "Tarjeta de credito")
    _mete(conn, [(f"{m}-05", "RECIBO ALQUILER INVENTADO", -500.0, "Vivienda", "expense") for m in meses])
    _mete(conn, [(f"{m}-01", cobro, -200.0, cat, "card_settlement") for m in meses[:11]])
    _mete(conn, [("2025-11-26", "COMPRA EN A", -9.0, "Transporte" if telepeaje else "Compras", "expense", "tarjeta ****0000")])
    _mete(conn, [(f"{m}-10", "COMPRA EN A", -200.0, "Transporte" if telepeaje else "Compras", "expense", "tarjeta ****0000")
                 for m in meses[11:]])


def test_no_se_compara_con_cuando_la_tarjeta_iba_en_bloque(conn):
    _con_y_sin_detalle(conn)
    _mete(conn, [("2026-12-31", "TRASPASO INTERNO", 1.0, "Transferencias", "transfer_internal")])  # el banco llega a fin de año
    assert itemized_since(conn) == {"Compras": "2025-12", "Tarjeta de credito": "2025-12"}
    tr = trends_analysis(conn, "2026-12-31", "2025-01-01")
    t = {x.name: x for x in tr["trends"]}
    assert t["Compras"].n == 13 and t["Compras"].change == 0 and t["Vivienda"].n == 24
    ps = {c.category: c for c in period_summary(conn, parse_period("2026")).categories}
    assert ps["Compras"].moved and ps["Compras"].delta is None and "Tarjeta de credito" not in ps
    assert ps["Vivienda"].delta == 0 and not ps["Vivienda"].moved


def test_la_tarjeta_recien_detallada_no_se_sale_de_lo_normal(conn):
    """El Resumen decía «gastaste 200 € más de lo normal en Compras» el primer mes con el extracto de la tarjeta, y el Informe, que se disparaban."""
    _con_y_sin_detalle(conn)
    _mete(conn, [("2026-12-31", "TRASPASO INTERNO", 1.0, "Transferencias", "transfer_internal")])
    for mes, comparables in (("2025-11", 0), ("2025-12", 0), ("2026-01", 1), ("2026-09", 6)):
        insights, report = build_insights(conn, mes)
        cats, (cambios, _) = {c.category: c for c in report.categories}, cambio_del_mes(conn, report)
        assert cats["Compras"].n_prev_months == comparables and cambios.get("Compras") == (0 if comparables else None)
        assert cats["Vivienda"].n_prev_months == 6 and cambios["Vivienda"] == 0
        assert not any(i.kind == "category_up" for i in insights)
    [cobro] = [c for c in build_insights(conn, "2025-10")[1].categories if c.category == "Tarjeta de credito"]
    assert cobro.n_prev_months == 6 and cobro.delta_avg == cobro.delta_prev == 0  # entre dos meses sin detalle, sí


def test_el_telepeaje_no_cambia_de_categoria_al_detallarse(conn):
    _con_y_sin_detalle(conn, telepeaje=True)
    assert itemized_since(conn) == {}


def test_el_ahorro_y_el_saldo_real_cuadran(conn):
    _mete(conn, [("2025-01-02", "NOMINA", 1000.0, "Ingresos", "income", "banco", 1100.0),
                 ("2025-01-10", "APORTACION INVENTADA", -900.0, "Ahorro e inversion", "investment", "banco", 200.0),
                 ("2025-02-01", "TRASPASO INTERNO", 300.0, "Transferencias", "transfer_internal", "banco", 500.0),
                 ("2025-02-10", "COMPRA EN A", -250.0, "Compras", "expense", "tarjeta ****0000")])
    t = savings_track(conn, "2025-02-28", first="2025-01-01")
    # ahorra 750 e invierte 900, pero el saldo sube 400: 300 de un traspaso y 250 que la tarjeta aún no ha cobrado
    assert (t["cuenta"][-1], t["saldo_inicial"], t["saldo"][-1], t["sin_explicar"]) == (-150, 100, 500, 550)
