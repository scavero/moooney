"""El veredicto del resumen (una frase determinista) y la lista «Para mirar»."""

from datetime import date
from types import SimpleNamespace

from moooney.analytics.insights import Insight
from moooney.analytics.metrics import MonthSummary
from moooney.web.app import build_verdict, lo_que_mas_sube, para_mirar


def _s(**kw):
    base = dict(month="2026-10", income=2600.0, expenses=1750.0, full_month=True)
    base.update(kw)
    return MonthSummary(**base)


def test_veredicto_ahorro_y_su_causa():
    assert build_verdict(_s(), ("Alimentacion", 120)) == "Has ahorrado el 33\u00a0% de lo que entró; gastaste 120\u00a0€ más de lo normal en Alimentacion."
    a_medias = build_verdict(_s(ongoing=True), ("Ocio", 90), day=10, forecast=SimpleNamespace(net=47.0))
    assert a_medias == "Vas camino de ahorrar 47\u00a0€ este mes; llevas 90\u00a0€ más de lo normal en Ocio."


def test_la_causa_es_lo_que_mas_sube_y_solo_si_pesa():
    informe = SimpleNamespace(categories=[SimpleNamespace(avg_prev=1000.0), SimpleNamespace(avg_prev=None)])
    assert lo_que_mas_sube(informe, {"Ocio": 60, "Compras": 90, "Transferencias": 500}) == ("Compras", 90)
    assert lo_que_mas_sube(informe, {"Ocio": 49, "Compras": -200}) is None and lo_que_mas_sube(informe, {}) is None


def test_veredicto_mes_en_rojo_y_sin_ingresos():
    assert build_verdict(_s(expenses=3000.0)) == "Has gastado 400,00\u00a0€ más de lo que entró."
    assert build_verdict(_s(income=0.0, expenses=300.0)).startswith("Sin ingresos, has gastado 300,00\u00a0€")


def test_solo_el_mes_en_curso_lleva_el_dia():
    assert build_verdict(_s(full_month=False, ongoing=True), day=10).startswith("A día 10, has ahorrado")
    assert build_verdict(_s(full_month=False), day=10).startswith("Has ahorrado")  # pasado, con datos que faltan


def test_veredicto_con_prevision_habla_de_como_acaba_el_mes():
    s = _s(full_month=False, ongoing=True)
    assert build_verdict(s, day=10, forecast=SimpleNamespace(net=-60.0)) == "Vas camino de gastar 60\u00a0€ más de lo que entra este mes."
    assert build_verdict(s, day=10, forecast=SimpleNamespace(net=396.0)) == "Vas camino de ahorrar 396\u00a0€ este mes."


def test_para_mirar_funde_alertas_y_hallazgos_sin_repetir():
    este = date.today().year  # los avisos de otro año llevan el año detrás
    pending = [{"severity": "info", "type": "bank_fee", "date": f"{este}-10-02", "message": "comisión de 8 €"},
               {"severity": "critical", "type": "budget_100", "date": f"{este}-10-01", "message": "Ocio: presupuesto superado (90 € de 60 €)"}]
    insights = [Insight(kind="month_end", severity="bad", title="Previsión a fin de mes", detail="x"),  # ya es la cifra de cabecera
                Insight(kind="category_up", severity="warn", title="Ocio ya supera un mes normal", detail="x", impact=30.0),  # ya hay alerta
                Insight(kind="fees", severity="warn", title="El banco te ha cobrado 96 €", detail="x", impact=8.0),  # ídem
                Insight(kind="runway", severity="bad", title="Tu saldo cubre 0,8 meses de gasto", detail="x"),
                Insight(kind="fixed_total", severity="info", title="Tus gastos fijos", detail="x")]  # dato, no pendiente
    items = para_mirar(pending, insights, dudosas=2)
    assert [x["title"] for x in items] == ["Ocio: presupuesto superado (90 € de 60 €)", "Tu saldo cubre 0,8 meses de gasto",
                                           "2 comercios por revisar", "comisión de 8 €"]
    assert items[0]["detail"] == "Presupuesto superado · oct" and para_mirar([], [], 0) == []
    # varios meses en rojo van delante de los presupuestos: la lista solo enseña dos sin desplegar
    rojos = Insight(kind="negative_months", severity="bad", title="3 de los últimos 6 meses", detail="x")
    assert [x["title"] for x in para_mirar(pending, [*insights, rojos], dudosas=2)][:2] == ["3 de los últimos 6 meses", items[0]["title"]]
