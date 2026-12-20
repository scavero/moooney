"""Previsión y diagnóstico sobre la base sintética de la demo y la de analítica."""

import pytest

from moooney.analytics.forecast import (
    forecast_month_end,
    runway_months,
    savings_summary,
    savings_track,
)
from moooney.analytics.insights import build_insights, spend_share_12m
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
    share = spend_share_12m(demo_db, "2026-10-10")
    assert share and share[0][0] == "Vivienda"
    assert sum(p for _, _, p in share) == pytest.approx(100.0)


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
    assert (p["en_la_cuenta"], p["inversion_solo_aportado"], p["inversion_con_intereses"]) == (8000, 4800, 4800)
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
    assert s["en_la_cuenta"] == 2000 and s["saldo_real_cuenta"] == 3000  # atribuido y real son distintos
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
    assert s["en_la_cuenta"] == -800 and s["saldo_real_cuenta"] == 1200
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
    assert p["inversion_solo_aportado"] - inv <= s["saldo_real_cuenta"] + 500 * 24 + 1
    assert p["inversion_solo_aportado"] - inv < 800 * 24


def test_media_recortada_ignora_los_meses_extremos():
    from moooney.analytics.forecast import _trimmed_avg

    assert _trimmed_avg([100, 200, 300]) == 200                       # con pocos meses, media simple
    meses = [500] * 10 + [-4000, 6000]                                # dos meses atípicos de 12
    assert _trimmed_avg(meses) == 500 and sum(meses) / 12 != 500      # la simple sí los arrastra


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
        categories=[CategoryRow(category="Ropa & Hogar", amount=500.0, pct=100.0, avg_prev=100.0, n_prev_months=3)],
    )
    cats = category_insights(rep, "2026-10")
    assert cats[0].link == "/transactions?month=2026-10&category=Ropa%20%26%20Hogar"
    top = top_merchant_insight(conn, "2026-10", rep)
    assert top is not None and top.link == "/transactions?month=2026-10&key=H%26M%20TIENDA"
