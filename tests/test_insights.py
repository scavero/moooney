"""Previsión y diagnóstico sobre la base sintética de la demo y la de analítica."""

import pytest

from moooney.analytics.forecast import (
    forecast_month_end,
    runway_months,
    savings_summary,
    savings_track,
)
from moooney.analytics.insights import _lista_meses, build_insights, spend_share
from moooney.analytics.recurring import detect_recurring, store_recurring
from moooney.db import repo
from moooney.demo import build_demo

REPO_CONFIG = __import__("pathlib").Path(__file__).resolve().parent.parent / "config"


@pytest.fixture()
def demo_db(tmp_path):
    settings_path = build_demo(tmp_path / "demo", source_config=REPO_CONFIG, months=10)
    conn = repo.connect(tmp_path / "demo" / "moooney.db")
    yield conn
    conn.close()
    assert settings_path.exists()


def test_forecast_fin_de_mes_coherente(demo_db):
    as_of = "2026-10-10"
    store_recurring(demo_db, detect_recurring(demo_db, as_of), "t")
    f = forecast_month_end(demo_db, as_of)
    assert f.month == "2026-10" and f.day == 10 and f.days_in_month == 31
    assert f.history_months == 3
    assert f.expenses >= f.spent
    assert f.fixed_spent + f.variable_spent == pytest.approx(f.spent)
    assert f.fixed_pending >= 0 and f.variable_expected_rest > 0
    assert f.income == f.income_so_far + f.income_pending


def test_runway_y_saldo_proyectado(demo_db):
    as_of = "2026-10-10"
    store_recurring(demo_db, detect_recurring(demo_db, as_of), "t")
    rw = runway_months(demo_db, as_of)
    assert rw is not None and rw > 0


def test_un_cero_no_lleva_signo():
    from moooney.analytics.insights import _eur, _pct
    from moooney.web.app import eur, pct

    assert {_pct(-0.003), pct(-0.003)} == {"0\u00a0%"} and {_eur(-0.3), eur(-0.3)} == {"0\u00a0€"} and _pct(-0.03) == "-3\u00a0%"


def test_insights_ordenados_y_con_enlaces(demo_db):
    store_recurring(demo_db, detect_recurring(demo_db, "2026-10-10"), "t")
    items, report = build_insights(demo_db)
    assert report.month == "2026-10"
    kinds = {i.kind for i in items}
    assert "month_end" in kinds
    assert "fixed_total" in kinds and "subscriptions" in kinds
    assert "fees" in kinds  # la demo tiene comisiones
    assert "runway" in kinds
    severities = [i.severity for i in items]
    order = {"bad": 0, "warn": 1, "good": 2, "info": 3}
    assert [order[s] for s in severities] == sorted(order[s] for s in severities)
    for i in items:
        assert i.title and i.detail
        assert i.tone in ("ok", "info", "warn", "crit")
    share = spend_share(demo_db, ["2026-08", "2026-09"])
    assert share and share[0][0] == "Vivienda"
    assert sum(p for _, _, p in share) == pytest.approx(100.0)


def test_las_comisiones_son_las_de_los_doce_meses_del_informe(demo_db):
    with demo_db:
        demo_db.execute("DELETE FROM transactions WHERE category = 'Comisiones bancarias'")
        una = demo_db.execute("SELECT id FROM transactions WHERE date LIKE '2026-0%' AND flow_type = 'expense' LIMIT 4").fetchall()
        # fuera por antigua, la primera y la última que entran en septiembre, y una posterior
        for (i,), fecha, v in zip(una, ("2025-09-30", "2025-10-01", "2026-09-30", "2026-10-01"), (1, 10, 100, 1000), strict=True):
            demo_db.execute("UPDATE transactions SET category = 'Comisiones bancarias', date = ?, amount = ? WHERE id = ?", (fecha, -v, i))
    fees = {m: next(i for i in build_insights(demo_db, m)[0] if i.kind == "fees") for m in ("2026-09", "2026-10")}
    assert "110\u00a0€" in fees["2026-09"].title and fees["2026-09"].detail.startswith("2 cargos")
    assert "1.100\u00a0€" in fees["2026-10"].title  # doce meses, no trece: la del 1 de octubre de 2025 ya no entra


def test_los_cargos_pequenos_acaban_con_un_solo_signo(demo_db):
    for n, fin in ((4, "Comercio 3."), (7, "Comercio 5…")):  # a partir de siete se corta la lista
        with demo_db:
            demo_db.execute("DELETE FROM recurring")
            demo_db.executemany("INSERT INTO recurring VALUES (?, 'Ocio', 'expense', 30, 'mensual', 5, ?, -3, 0, '2026-01-01', '2026-10-01', '2026-11-01', 1, '')",
                                [(f"COMERCIO {k}", -3 - k / 10) for k in range(n - 1, -1, -1)])
        d = next(x for x in build_insights(demo_db)[0] if x.kind == "small_recurring").detail
        assert "Comercio 0, " in d and d.endswith(fin), d


def test_insights_mes_anterior_sin_prevision(demo_db):
    store_recurring(demo_db, detect_recurring(demo_db, "2026-10-10"), "t")
    items, report = build_insights(demo_db, "2026-09")
    assert report.month == "2026-09"
    assert not any(i.kind == "month_end" for i in items)


def test_mes_a_medias_no_extrapola(demo_db):
    """Con el mes en curso solo cuenta lo ya gastado de más; nada de multiplicar por los días que faltan."""
    store_recurring(demo_db, detect_recurring(demo_db, "2026-10-10"), "t")
    items, report = build_insights(demo_db)
    assert not report.summary.full_month
    assert not any(i.kind == "category_down" for i in items)
    cats = {c.category: c for c in report.categories}
    for i in (i for i in items if i.kind == "category_up"):
        c = cats[i.title.split(" ya supera")[0]]
        assert i.impact == pytest.approx(c.amount - c.avg_prev)
        assert c.amount > c.avg_prev



def test_ahorro_acumulado_separa_cuenta_e_inversion(tmp_path):
    from moooney.db import repo
    from tests.test_analytics import _tx

    conn = repo.connect(tmp_path / "t.db")
    filas = []
    for m in range(1, 5):
        filas += [(f"2026-{m:02d}-01", "NOMINA", 2000.0, "Ingresos", "income"),
                  (f"2026-{m:02d}-05", "ALQUILER", -1200.0, "Vivienda", "expense"),
                  (f"2026-{m:02d}-06", "BROKER INVENTADO", -300.0, "Inversion", "investment")]
    _tx(conn, filas)
    t = savings_track(conn, "2026-04-30", first="2026-01-01")
    assert t["months"] == ["2026-01", "2026-02", "2026-03", "2026-04"]
    # ahorra 800 al mes: 300 van a inversión y 500 se quedan en la cuenta
    assert t["invertido"] == [300, 600, 900, 1200] and t["cuenta"] == [500, 1000, 1500, 2000]
    assert (t["media_cuenta"], t["media_inversion"], t["meses_media"]) == (500, 300, 4)
    # sin movimientos con saldo no hay saldo real que proyectar
    assert t["saldo"] == [None, None, None, None]
    s = savings_summary(conn, "2026-04-30", first="2026-01-01", years=1, rate=0.0)
    assert s["saldo_real_cuenta"] is None
    # la proyección para los modelos: sin intereses es lo aportado; con ellos, más
    p = s["proyeccion_si_sigue_igual"]
    assert (p["en_la_cuenta"], p["inversion_sin_intereses"], p["inversion_con_intereses"]) == (8000, 4800, 4800)
    assert savings_summary(conn, "2026-04-30", first="2026-01-01", years=1, rate=0.05)["proyeccion_si_sigue_igual"]["inversion_con_intereses"] > 4800


def test_ahorro_proyecta_el_saldo_real_si_se_conoce(tmp_path):
    """«En la cuenta» proyecta el saldo real del banco, no el ahorro atribuido."""
    from moooney.db import repo
    from tests.test_analytics import _tx

    conn = repo.connect(tmp_path / "t.db")
    filas, b = [], 1000
    for m in range(1, 5):  # nómina 2000, alquiler 1200, bróker 300: neto 500/mes, saldo real al alza
        b += 2000
        filas.append((f"2026-{m:02d}-01", "NOMINA", 2000.0, "Ingresos", "income", b))
        b -= 1200
        filas.append((f"2026-{m:02d}-05", "ALQUILER", -1200.0, "Vivienda", "expense", b))
        b -= 300
        filas.append((f"2026-{m:02d}-06", "BROKER INVENTADO", -300.0, "Inversion", "investment", b))
    _tx(conn, filas)
    t = savings_track(conn, "2026-04-30", first="2026-01-01")
    assert t["saldo"] == [1500, 2000, 2500, 3000]
    s = savings_summary(conn, "2026-04-30", first="2026-01-01", years=1, rate=0.0)
    assert s["ahorrado_menos_apartado"] == 2000 and s["saldo_real_cuenta"] == 3000  # atribuido y real son distintos
    p = s["proyeccion_si_sigue_igual"]
    assert p["en_la_cuenta"] == 3000 + 500 * 12 and "cuenta_se_vacia_antes" not in p


def test_ahorro_con_gasto_neto_negativo_toca_suelo(tmp_path):
    """Si el ritmo medio vacía la cuenta, la proyección se detiene en 0 y lo avisa en vez de dar un negativo."""
    from moooney.db import repo
    from tests.test_analytics import _tx

    conn = repo.connect(tmp_path / "t.db")
    filas, b = [], 2000
    for m in range(1, 5):  # nómina 1000, alquiler 1200: neto −200/mes, el saldo real baja pero es positivo
        b += 1000
        filas.append((f"2026-{m:02d}-01", "NOMINA", 1000.0, "Ingresos", "income", b))
        b -= 1200
        filas.append((f"2026-{m:02d}-05", "ALQUILER", -1200.0, "Vivienda", "expense", b))
    _tx(conn, filas)
    t = savings_track(conn, "2026-04-30", first="2026-01-01")
    assert t["cuenta"] == [-200, -400, -600, -800]      # ahorro atribuido: negativo, sin sentido como saldo
    assert t["saldo"] == [1800, 1600, 1400, 1200]       # saldo real: positivo pero cayendo
    s = savings_summary(conn, "2026-04-30", first="2026-01-01", years=1)
    assert s["ahorrado_menos_apartado"] == -800 and s["saldo_real_cuenta"] == 1200
    p = s["proyeccion_si_sigue_igual"]
    assert p["en_la_cuenta"] == 0 and p["cuenta_se_vacia_antes"] is True  # 1200 − 200×12 < 0: suelo


def test_proyeccion_cuenta_e_inversion_son_el_mismo_dinero():
    from moooney.analytics.forecast import project_savings

    # Sin recorte: la cuenta crece con el neto sobrante y se aporta todo lo deseado.
    s = project_savings(1000, neto=700, aporte=500, n=12, inv0=0)
    assert s["mes_suelo"] is None and s["aportado"] == 6000 and s["cuenta"] == 1000 + 200 * 12
    # Se aporta más de lo que se ahorra (neto 494, aporte 801): la cuenta se agota y la aportación se recorta a 494.
    s = project_savings(1592, neto=494, aporte=801, n=120, inv0=0)
    assert s["mes_suelo"] is not None and s["cuenta"] == 0
    assert s["aportado"] < 801 * 120 and abs(s["aportado"] - (1592 + 494 * 120)) < 1e-6  # todo lo disponible, ni un euro más
    # Con neto negativo no se invierte nada una vez agotado el saldo.
    s = project_savings(300, neto=-100, aporte=200, n=24, inv0=0)
    assert s["cuenta"] == 0 and s["aportado"] <= 300


def test_ahorro_la_inversion_proyectada_no_supera_lo_disponible(tmp_path):
    from moooney.analytics.forecast import savings_summary
    from moooney.db import repo
    from tests.test_analytics import _tx

    conn = repo.connect(tmp_path / "t.db")
    filas, b = [], 1500
    for m in range(1, 5):  # neto +500/mes, invierte 800/mes: el saldo cae 300/mes
        b += 1500
        filas.append((f"2026-{m:02d}-01", "NOMINA", 1500.0, "Ingresos", "income", b))
        b -= 1000
        filas.append((f"2026-{m:02d}-05", "ALQUILER", -1000.0, "Vivienda", "expense", b))
        b -= 800
        filas.append((f"2026-{m:02d}-10", "BROKER", -800.0, "Inversión", "investment", b))
    _tx(conn, filas)
    s = savings_summary(conn, "2026-04-30", first="2026-01-01", years=2, rate=0.0)
    p, inv = s["proyeccion_si_sigue_igual"], s["aportado_a_inversion"]
    assert p["cuenta_se_vacia_antes"] is True and p["en_la_cuenta"] == 0
    # lo aportado en 2 años no puede superar saldo + ahorro neto de esos 24 meses
    assert p["inversion_sin_intereses"] - inv <= s["saldo_real_cuenta"] + 500 * 24 + 1
    assert p["inversion_sin_intereses"] - inv < 800 * 24


def test_media_recortada_ignora_los_meses_extremos():
    from moooney.analytics.forecast import _trimmed_avg

    assert _trimmed_avg([100, 200, 300]) == 200                       # con pocos meses, media simple
    meses = [500] * 10 + [-4000, 6000]                                # dos meses atípicos de 12
    assert _trimmed_avg(meses) == 500 and sum(meses) / 12 != 500      # la simple sí los arrastra


def test_la_proyeccion_ahorra_lo_que_se_ha_ahorrado(tmp_path):
    """Quitar los dos meses más altos se llevaba las dos pagas extra; quitar los de más gasto, el viaje que se paga con ellas, y salía el
    doble de lo ahorrado. La media del año cuenta las dos cosas."""
    from tests.test_analytics import _tx

    conn = repo.connect(tmp_path / "t.db")
    filas = []
    for m in range(1, 13):
        filas.append((f"2025-{m:02d}-01", "NOMINA", 2000.0, "Ingresos", "income", None))
        filas.append((f"2025-{m:02d}-28", "TIENDA", -2100.0, "Compras", "expense", None))
        if m in (6, 12):
            filas.append((f"2025-{m:02d}-20", "PAGA EXTRA", 2000.0, "Ingresos", "income", None))
    _tx(conn, filas)
    t = savings_track(conn, "2025-12-31", first="2025-01-01")
    assert t["meses_media"] == 12 and t["media_cuenta"] == t["media_neto"] == pytest.approx(28000 / 12 - 2100, abs=0.01)  # +233 al mes, no −100
    _tx(conn, [(f"2025-{m:02d}-21", "VIAJE", -1400.0, "Viajes", "expense", None) for m in (6, 12)])
    assert savings_track(conn, "2025-12-31", first="2025-01-01")["media_cuenta"] == pytest.approx(0, abs=0.01)


def test_un_gasto_puntual_no_es_ahorro_mensual(tmp_path):
    from tests.test_analytics import _tx

    conn = repo.connect(tmp_path / "p.db")
    filas = [("2026-01-01", "NOMINA", 2000.0, "Ingresos", "income"), ("2026-11-02", "NOMINA", 2000.0, "Ingresos", "income")]
    for m in range(1, 11):
        filas += [(f"2026-{m:02d}-10", "SUPER INVENTADO", -300.0, "Alimentacion", "expense"),
                  (f"2026-{m:02d}-12", "CINE INVENTADO", -50.0, "Ocio", "expense"),
                  (f"2026-{m:02d}-14", "GASOLINERA INVENTADA", -100.0, "Transporte", "expense")]
    filas += [("2026-10-16", "TALLER INVENTADO", -200.0, "Transporte", "expense"), ("2026-10-18", "GASOLINERA INVENTADA", -60.0, "Transporte", "expense"),
              ("2026-08-15", "HOTEL INVENTADO", -90.0, "Ocio", "expense"),  # una vez en seis meses no es una costumbre
              ("2026-10-15", "HOTEL INVENTADO", -400.0, "Ocio", "expense"),
              ("2026-10-20", "SUPER INVENTADO", -100.0, "Alimentacion", "expense")]
    _tx(conn, filas)
    ups = {i.title.split(" se dispara")[0]: i for i in build_insights(conn, "2026-10")[0] if i.kind == "category_up"}
    assert "Hotel Inventado (400\u00a0€), que no es un gasto de todos los meses" in ups["Ocio"].detail
    assert "libera" not in ups["Ocio"].detail and ups["Ocio"].impact == 0  # subió 385 € y el hotel fueron 400 €
    assert "Volver a la media libera 100\u00a0€ al mes." in ups["Alimentacion"].detail
    assert "Quitando eso, volver a la media libera 60\u00a0€ al mes." in ups["Transporte"].detail and ups["Transporte"].impact == pytest.approx(60)
    assert ups["Alimentacion"].impact == pytest.approx(100)


def test_lo_que_no_se_suele_gastar_no_lleva_porcentaje_ni_ahorra_de_mas(tmp_path):
    """Con una media de céntimos salía «+68.495 %»; con una media a favor, «frente a -52 € habituales» y un ahorro mayor que el gasto."""
    from tests.test_analytics import _tx

    conn = repo.connect(tmp_path / "p.db")
    filas = [("2026-01-01", "NOMINA", 2000.0, "Ingresos", "income"), ("2026-11-02", "NOMINA", 2000.0, "Ingresos", "income")]
    for m in range(1, 11):
        filas += [(f"2026-{m:02d}-10", "ACADEMIA INVENTADA", -0.4 if m < 10 else -200.0, "Educacion", "expense"),
                  (f"2026-{m:02d}-12", "TIENDA INVENTADA", 60.0 if m < 10 else -300.0, "Compras", "expense"),
                  (f"2026-{m:02d}-14", "SUPER INVENTADO", -300.0 if m < 10 else -400.0, "Alimentacion", "expense")]
    _tx(conn, filas)
    ups = {i.title.split(" se dispara")[0]: i for i in build_insights(conn, "2026-10")[0] if i.kind == "category_up"}
    assert ups["Educacion"].title == "Educacion se dispara: 200\u00a0€, cuando de media no gastas en eso"
    assert ups["Compras"].title == "Compras se dispara: 300\u00a0€, cuando de media no gastas en eso" and ups["Compras"].impact <= 300
    assert ups["Alimentacion"].title == "Alimentacion se dispara: 400\u00a0€ frente a 300\u00a0€ habituales"
    assert not any("%" in i.detail for i in ups.values())


def test_enlaces_de_insights_codifican_caracteres_especiales(tmp_path):
    from moooney.analytics.insights import category_insights, top_merchant_insight
    from moooney.analytics.metrics import CategoryRow, MetricsReport, MonthSummary
    from tests.test_analytics import _tx

    conn = repo.connect(tmp_path / "links.db")
    _tx(conn, [("2026-10-05", "H&M TIENDA", -500.0, "Ropa & Hogar", "expense")])
    rep = MetricsReport(
        as_of="2026-10-10",
        month="2026-10",
        summary=MonthSummary(month="2026-10", expenses=500.0, full_month=True),
        categories=[CategoryRow(category="Ropa & Hogar", amount=500.0, pct=100.0, avg_prev=100.0, prev_months=["2026-07", "2026-08", "2026-09"])],
    )
    cats = category_insights(conn, rep, "2026-10")
    assert cats[0].link == "/transactions?month=2026-10&category=Ropa%20%26%20Hogar"
    top = top_merchant_insight(conn, "2026-10", rep)
    assert top is not None and top.link == "/transactions?month=2026-10&key=H%26M%20TIENDA"
    assert top.title.startswith("H&M Tienda se lleva")


def test_las_comisiones_de_un_anio_bisiesto_son_doce(tmp_path):
    from moooney.analytics.insights import fees_insight
    from tests.test_analytics import _tx

    conn = repo.connect(tmp_path / "b.db")
    _tx(conn, [(f"{a}-{m:02d}-01", "COMISION MANTENIMIENTO", -8.0, "Comisiones bancarias", "expense") for a in (2027, 2028) for m in range(1, 13)])
    _tx(conn, [("2028-12-31", "SUPER", -1.0, "Alimentacion", "expense")])
    f = fees_insight(conn, "2028-12")
    assert "96" in f.title and f.detail.startswith("12 cargos")


def test_los_meses_en_rojo_cuentan_el_del_informe_si_esta_completo(tmp_path):
    from tests.test_analytics import _tx

    conn = repo.connect(tmp_path / "t.db")
    filas = [("2025-12-31", "NOMINA", 1000.0, "Ingresos", "income")]
    for m in range(1, 8):
        filas += [(f"2026-{m:02d}-01", "NOMINA", 1000.0, "Ingresos", "income"),
                  (f"2026-{m:02d}-28", "TIENDA INVENTADA", -1300.0 if m in (5, 6) else -700.0, "Compras", "expense")]
    _tx(conn, [*filas, ("2026-08-02", "TIENDA INVENTADA", -10.0, "Compras", "expense")])

    def rojos(mes):
        return next(i for i in build_insights(conn, mes)[0] if i.kind == "negative_months")

    assert rojos("2026-06").title.startswith("En 2 de los 6 meses hasta junio de 2026") and "mayo y junio de 2026" in rojos("2026-06").detail
    assert rojos("2026-07").title.startswith("En 2 de los últimos 6 meses")
    assert "mayo y junio de 2026" in rojos("2026-08").detail  # agosto, a medias, no cuenta
    assert _lista_meses(["2026-11"]) == "noviembre de 2026"
    assert _lista_meses(["2026-11", "2026-12", "2027-01"]) == "noviembre, diciembre de 2026 y enero de 2027"
