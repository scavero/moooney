"""Cifras. Movimientos inventados."""

import pytest

from moooney.analytics import (
    alerts,
    budgets,
    forecast,
    goals,
    insights,
    metrics,
    period_summary,
    periods,
    recurring,
)
from moooney.db import repo


def _db(tmp_path, filas):
    """filas: (date, concept_clean, amount, balance, account, flow_type)."""
    conn = repo.connect(tmp_path / "x.db")
    with conn:
        for i, (d, k, amt, bal, acc, flow) in enumerate(filas):
            conn.execute("INSERT INTO transactions (fingerprint, date, concept, concept_clean, amount, balance,"
                         " account, created_at, flow_type, category) VALUES (?, ?, ?, ?, ?, ?, ?, 't', ?, 'Otros')",
                         (f"f{i}", d, k, k, amt, bal, acc, flow))
    return conn


def test_mes_sin_exportar_no_es_completo(tmp_path):
    filas = [(f"2026-{m:02d}-10", "SUPER", -300, 1000, "c", "expense") for m in (5, 6, 7, 9, 10)]
    conn = _db(tmp_path, filas)
    meses = [s.month for s in forecast.full_months_before(conn, "2026-11", 6, as_of="2026-11-15", first="2026-05-10")]
    assert "2026-08" not in meses and meses[-1] == "2026-10"


def test_semanal_cuenta_cada_vez_hasta_fin_de_mes(tmp_path):
    conn = _db(tmp_path, [])
    with conn:
        conn.execute("INSERT INTO recurring (key, flow_type, period_days, period_label, n, amount_avg, amount_last,"
                     " amount_cv, first_seen, last_seen, next_expected) VALUES ('SUPER', 'expense', 7, 'semanal', 5,"
                     " -80, -80, 0, '2026-10-01', '2026-11-09', '2026-11-16')")
    assert sum(forecast.recurrentes_por_ver(conn, "2026-11-10", ("expense",)).values()) == 240


def test_lo_mensual_va_con_el_calendario(tmp_path):
    """Un recibo del día 1 se esperaba 30 días después: en diciembre contaba dos veces."""
    conn = _db(tmp_path, [(f"2026-{m:02d}-01", "SEGURO INVENTADO", -100, None, "Seguros", "expense") for m in range(8, 13)])
    recurring.store_recurring(conn, recurring.detect_recurring(conn, "2026-12-25"), "t")
    assert sum(forecast.recurrentes_por_ver(conn, "2026-12-25", ("expense",)).values()) == 0
    [r] = recurring.load_recurring(conn)
    assert r["next_expected"] == "2027-01-01"
    assert recurring.vencimientos({**dict(r), "next_expected": "2027-01-31"}, "2027-01-30", "2027-04-01") == ["2027-01-31", "2027-02-28", "2027-03-31"]
    assert recurring.vencimientos({**dict(r), "period_label": "anual"}, "", "2028-12-31") == ["2027-01-01", "2028-01-01"]


def test_saldo_final_del_dia_en_cualquier_orden(tmp_path):
    # orden del Santander: primero el más reciente (CAFE deja 900; antes PAN dejó 910)
    conn = _db(tmp_path, [("2026-11-10", "CAFE", -10, 900, "c", "expense"),
                          ("2026-11-10", "PAN", -5, 910, "c", "expense")])
    assert forecast.last_balance(conn) == 900
    conn2 = _db(tmp_path / "b", [("2026-11-10", "PAN", -5, 910, "c", "expense"),
                                 ("2026-11-10", "CAFE", -10, 900, "c", "expense")])
    assert forecast.last_balance(conn2) == 900


def test_cargo_duplicado_con_el_mas_reciente_primero(tmp_path):
    conn = _db(tmp_path, [("2026-11-10", "TIENDA Z", -49.99, None, "c", "expense"),
                          ("2026-11-09", "TIENDA Z", -49.99, None, "c", "expense")])
    found = alerts.duplicate_charge_alerts(conn, "2026-11-10")
    assert len(found) == 1 and "el 9" in found[0].message


def test_dos_compras_sueltas_no_son_cuota_anual():
    assert recurring.classify(["2025-01-10", "2026-01-05"], [-120, -340]) is None
    assert recurring.classify(["2025-01-10", "2026-01-08"], [-90, -90])[0] == "anual"


def test_dos_comidas_con_un_ano_entre_medias_no_son_un_recibo(tmp_path):
    """Con dos pagos solo hay prueba de cuota anual si es un recibo domiciliado o si cuesta justo lo mismo."""
    conn = _db(tmp_path, [(f"{2025 + i}-05-{22 + i}", k, a - s * i, None, "c", "expense") for i in (0, 1) for k, a, s in (
        ("RESTAURANTE INVENTADO", -8.4, 0.3), ("RECIBO SEGURO INVENTADO", -260, 60), ("NUBE FALSA", -49.9, 0))])
    assert {i.key for i in recurring.detect_recurring(conn, "2026-06-01")} == {"RECIBO SEGURO INVENTADO", "NUBE FALSA"}


def test_un_recibo_anual_que_no_llega_deja_de_contar_al_mes_y_medio(tmp_path):
    conn = _db(tmp_path, [(f"{a}-05-22", "SEGURO VIEJO", -300, None, "c", "expense") for a in (2024, 2025)]
               + [(f"2026-{m:02d}-01", "ALQUILER", -600, None, "c", "expense") for m in range(1, 7)])

    def fijos(dia):
        recurring.store_recurring(conn, recurring.detect_recurring(conn, dia), "t")
        return {k for k, *_ in recurring.gastos_fijos(conn)}

    assert fijos("2026-06-15") == {"SEGURO VIEJO", "ALQUILER"}  # con retraso, todavía se espera
    assert fijos("2026-07-06") == {"SEGURO VIEJO", "ALQUILER"} and fijos("2026-07-07") == {"ALQUILER"}
    assert fijos("2026-07-19") == {"ALQUILER"} and fijos("2026-07-20") == set()  # el mensual, 0,6 periodos, como antes


def test_los_avisos_no_separan_la_cifra_del_simbolo_y_se_ponen_al_dia(tmp_path):
    conn = _db(tmp_path, [(f"2026-{m:02d}-01", "BAR INVENTADO", -10, None, "c", "expense") for m in range(1, 11)]
               + [("2026-11-10", "BAR INVENTADO", -90, None, "c", "expense")])
    with conn:  # el mismo aviso, guardado por la versión anterior con espacio normal
        conn.execute("INSERT INTO alerts (type, severity, date, message, acknowledged, dedup_key)"
                     " SELECT 'anomalous_amount', 'warning', '2026-11-10', 'BAR INVENTADO: 90,00 €', 0, 'anomalous_amount|' || id"
                     " FROM transactions WHERE amount = -90")
    assert alerts.store_alerts(conn, alerts.anomalous_amount_alerts(conn, "2026-11-10")) == 0
    [a] = alerts.pending_alerts(conn)
    assert "90,00\u00a0€ frente" in a["message"] and " €" not in a["message"]


def test_febrero_bisiesto():
    assert periods.add_months("2029-02-28", -12) == "2028-02-29"
    assert periods.add_months("2028-02-28", -12) == "2027-02-28"  # en bisiesto el 28 no es fin de mes
    assert periods.add_months("2028-02-29", 12) == "2029-02-28"


def test_liquidacion_de_otra_tarjeta_sigue_siendo_gasto(tmp_path):
    filas = [(d, "COMPRA", -10, None, "tarjeta ****1111", "expense") for d in ("2026-10-01", "2026-10-15", "2026-11-02")]
    filas += [("2026-11-04", "LIQUIDACION TARJETA 1111", -30, 900, "c", "card_settlement"),
              ("2026-11-04", "LIQUIDACION TARJETA 2222", -600, 300, "c", "card_settlement"),
              ("2026-11-05", "LIQUIDACION DE TARJETAS DE CREDITO", -5, 295, "c", "card_settlement")]
    conn = _db(tmp_path, filas)
    repo.mark_card_settlements(conn)
    flows = dict(conn.execute("SELECT concept, flow_type FROM transactions WHERE account = 'c'").fetchall())
    assert flows == {"LIQUIDACION TARJETA 1111": "card_settlement_covered",
                     "LIQUIDACION TARJETA 2222": "card_settlement",  # sin extracto: cuenta como gasto
                     "LIQUIDACION DE TARJETAS DE CREDITO": "card_settlement_covered"}


def test_liquidacion_por_contrato_se_reconoce_porque_suma_lo_mismo(tmp_path):
    """El Santander pone el número del contrato, no el de la tarjeta: sin cuadrar importes, todo contaba dos veces."""
    t = "tarjeta ****1111"
    filas = [("2026-08-14", "TIENDA A", -60.25, None, t, "expense"), ("2026-08-28", "TIENDA B", -39.75, None, t, "expense"),
             ("2026-09-03", "TIENDA A", -400, None, t, "expense"), ("2026-09-17", "TIENDA A", 50, None, t, "expense"),
             ("2026-09-30", "TIENDA C", -200, None, t, "expense"),  # tras el corte: va en la siguiente
             ("2026-10-15", "TIENDA A", -20, None, t, "expense"),
             ("2026-10-29", "CUOTA FRACCIONAR COMPRA", -90, None, t, "card_settlement"),
             ("2026-11-06", "TIENDA A", -5, None, t, "expense")]
    uno, otro = "LIQUIDACION DEL CONTRATO 0000 2222 333 0004444", "LIQUIDACION DEL CONTRATO 0000 2222 555 0006666"
    filas += [("2026-09-01", uno, -100, 900, "c", "card_settlement"), ("2026-10-01", uno, -350, 900, "c", "card_settlement"),
              ("2026-10-31", uno, -312, 900, "c", "card_settlement"),  # con comisión: no suma justo, pero ya se sabe de cuál es
              ("2026-12-01", uno, -640, 900, "c", "card_settlement"),  # el extracto no llega
              ("2026-10-01", otro, -45.10, 900, "c", "card_settlement")]
    conn = _db(tmp_path, filas)
    repo.mark_card_settlements(conn)
    assert repo.mark_card_settlements(conn) == 0
    cubiertas = conn.execute("SELECT date, concept FROM transactions WHERE flow_type = 'card_settlement_covered' ORDER BY date")
    assert [tuple(x) for x in cubiertas] == [("2026-09-01", uno), ("2026-10-01", uno), ("2026-10-31", uno)]


def test_saldo_por_cuenta_y_del_ofx_con_varios_movimientos_el_ultimo_dia(tmp_path):
    from moooney.export import transactions_ofx

    conn = _db(tmp_path, [("2026-11-10", "CAFE", -50, 850, "c", "expense"), ("2026-11-10", "PAN", -100, 900, "c", "expense"),
                          ("2026-11-09", "LUZ", -20, 1000, "c", "expense"), ("2026-11-10", "TIENDA", -5, None, "tarjeta ****1111", "expense")])
    assert forecast.account_balance(conn, "c") == 850
    ofx, n = transactions_ofx(conn)
    assert n == 4 and "<BALAMT>850.00</BALAMT><DTASOF>20261110" in ofx and "<BALAMT>0.00</BALAMT>" in ofx
    assert "<BALAMT>1000.00</BALAMT>" in transactions_ofx(conn, dates=("2026-11-01", "2026-11-09"))[0]


def test_el_gasto_fijo_al_mes_es_el_mismo_en_todas_partes(tmp_path):
    from moooney.analytics import goals, insights
    from moooney.chat import tools

    conn = _db(tmp_path, [(f"2026-{m:02d}-{d:02d}", k, a, None, "c", f) for m in range(1, 11) for d, k, a, f in (
        (1, "ALQUILER", -600, "expense"), (5, "FONDO", -200, "investment"), (20, "TARJETA AJENA", -300, "card_settlement"),
        (28, "NOMINA", 1500, "income"))])
    recurring.store_recurring(conn, recurring.detect_recurring(conn, "2026-10-28"), "t")
    assert len(recurring.load_recurring(conn)) == 4
    [(clave, _, al_mes)] = recurring.gastos_fijos(conn)
    assert (clave, al_mes) == ("ALQUILER", 600)  # doce pagos al año, aunque entre dos pasen 31 días
    assert next(r for r in tools.recurrentes(tools.Context(conn=conn), {})["recurrentes"] if r["comercio"] == clave)["al_mes"] == 600
    assert recurring.al_anio(120, "anual", 364) == 120 and round(recurring.al_anio(10, "semanal", 7)) == 521
    assert tools.recurrentes(tools.Context(conn=conn), {})["total_gastos_al_mes"] == round(al_mes)
    assert [r.monthly for r in goals.baseline(conn).recurring] == [al_mes]
    assert any(f"{al_mes:.0f}" in i.title for i in insights.recurring_insights(conn) if i.kind == "fixed_total")


def test_apartar_y_restaurar_con_tarjeta_deja_el_gasto_bien_al_momento(tmp_path):
    t = "tarjeta ****1111"
    conn = _db(tmp_path, [("2026-10-01", "TIENDA A", -10, None, t, "expense"), ("2026-10-15", "TIENDA B", -60, None, t, "expense"),
                          ("2026-11-02", "TIENDA C", -30, None, t, "expense"),
                          ("2026-11-04", "LIQUIDACION TARJETA 1111", -100, 900, "c", "card_settlement")])
    repo.mark_card_settlements(conn)

    def gasto():
        return -conn.execute("SELECT SUM(amount) FROM transactions WHERE flow_type IN ('expense', 'card_settlement')").fetchone()[0]

    def ida_y_vuelta(clave, sin_ella):
        tx = conn.execute("SELECT id FROM transactions WHERE concept = ?", (clave,)).fetchone()[0]
        assert repo.remove_transaction(conn, tx, "borrado", now="t") and gasto() == sin_ella
        assert repo.restore_transaction(conn, repo.removed_transactions(conn)[0]["id"]) and gasto() == 100

    with conn:  # el comercio de la liquidación, como lo guarda la categorización
        conn.execute("INSERT INTO merchants (key, category, flow_type, source, confidence, updated_at)"
                     " VALUES ('LIQUIDACION TARJETA 1111', 'Tarjeta de credito', 'card_settlement', 'rule', 1, 't')")
    assert gasto() == 100
    ida_y_vuelta("LIQUIDACION TARJETA 1111", 100)
    ida_y_vuelta("TIENDA A", 90)  # la primera del extracto: el extracto sigue cubriendo la liquidación


def test_el_aviso_de_cobro_repetido_sigue_la_regla_de_duplicados(tmp_path):
    from moooney.analytics.duplicates import candidates

    conn = _db(tmp_path, [("2026-11-10", "CAFE", -1.5, 98.5, "c", "expense"), ("2026-11-10", "CAFE", -1.5, 97, "c", "expense"),
                          ("2026-11-10", "CINE", -9, None, "c", "expense"), ("2026-11-10", "CINE", -9, None, "d", "expense")])
    assert candidates(conn) == [] == alerts.duplicate_charge_alerts(conn, "2026-11-10")
    viejo = alerts.Alert("duplicate_charge", "warning", "2026-11-10", "CAFE", "duplicate_charge|1|2", transaction_id=2)
    antiguo = alerts.Alert("duplicate_charge", "warning", "2026-10-11", "BAR", "duplicate_charge|3|4", transaction_id=4)
    alerts.store_alerts(conn, [viejo, antiguo])
    alerts.store_alerts(conn, [])  # el que ya no se cumple se retira; el que quedó fuera de la ventana no se recalcula
    assert [a["message"] for a in alerts.pending_alerts(conn)] == ["BAR"]


def test_lo_pendiente_es_lo_que_da_el_calculo_de_hoy_sea_del_tipo_que_sea(tmp_path):
    from moooney.web.app import ALERT_TYPE_LABEL

    conn = _db(tmp_path, [("2026-11-10", "CAFE", -1.5, 98.5, "c", "expense")])
    avisos = [alerts.Alert(t, "warning", "2026-11-05", t, t) for t in [*ALERT_TYPE_LABEL, "uno_que_aun_no_existe"]]
    assert alerts.store_alerts(conn, avisos) == len(avisos) > 9
    hoy = alerts.Alert(avisos[0].type, "critical", "2026-11-10", "al día", avisos[0].dedup_key)
    assert alerts.store_alerts(conn, [hoy]) == 0
    assert [(a["message"], a["severity"], a["date"]) for a in alerts.pending_alerts(conn)] == [("al día", "critical", "2026-11-10")]
    alerts.acknowledge(conn)
    alerts.store_alerts(conn, [])
    assert alerts.store_alerts(conn, [hoy]) == 0 and alerts.pending_alerts(conn) == []  # lo revisado es historial y no vuelve
    assert conn.execute("SELECT COUNT(*) FROM alerts").fetchone()[0] == 1


def test_un_recurrente_nuevo_que_deja_de_serlo_retira_su_aviso(tmp_path):
    conn = _db(tmp_path, [(d, "NUBE FALSA", -a, None, "c", "expense") for d, a in (
        ("2026-10-19", 3), ("2026-11-17", 8), ("2026-12-17", 9))])

    def pendientes(dia):
        recurring.store_recurring(conn, recurring.detect_recurring(conn, dia), "t")
        alerts.store_alerts(conn, alerts.run_alerts(conn, dia, None))
        return [a["type"] for a in alerts.pending_alerts(conn)]

    assert pendientes("2026-12-17") == ["new_recurring"]
    with conn:  # una compra suelta rompe el ritmo
        conn.execute("INSERT INTO transactions (fingerprint, date, concept, concept_clean, amount, account, created_at, flow_type)"
                     " VALUES ('x', '2026-12-24', 'NUBE FALSA', 'NUBE FALSA', -2, 'c', 't', 'expense')")
    assert pendientes("2026-12-24") == []


def test_las_fechas_cortas_llevan_el_anio_si_no_es_el_actual():
    from datetime import date

    from moooney.web.app import fecha, fecha_hora

    este = date.today().year
    assert fecha(f"{este}-02-05") == fecha(f"{este - 1}-02-05", False) == "5 feb"
    assert fecha(f"{este - 1}-02-05") == f"5 feb {este - 1}" and fecha(f"{este}-02-05", True) == f"5 feb {este}"
    assert fecha(None) == fecha_hora(None) == "—" and fecha_hora(f"{este}-12-28T10:07:31") == "28\u00a0dic 10:07"


def test_el_cobro_repetido_del_limite_de_la_ventana_vale_en_cualquier_orden(tmp_path):
    filas = [("2026-10-12", "CINE", -9, None, "c", "expense"), ("2026-10-11", "CINE", -9, None, "c", "expense")]  # el límite es el 11
    for i, orden in enumerate((filas, filas[::-1])):
        conn = _db(tmp_path / str(i), orden)
        assert [a.date for a in alerts.duplicate_charge_alerts(conn, "2026-11-10")] == ["2026-10-12"]
        assert alerts.duplicate_charge_alerts(conn, "2026-11-11") == []


# ---------- métodos de cálculo ----------


def _recurrentes(conn, hoy):
    recurring.store_recurring(conn, recurring.detect_recurring(conn, hoy), "t")
    return {r["key"]: r for r in recurring.load_recurring(conn)}


def test_un_cobro_que_se_retrasa_unos_dias_se_sigue_esperando(tmp_path):
    """La nómina llega el último día hábil: en junio el 30, en julio el 31. El día 30 desaparecía de la previsión."""
    filas = [(f"2026-{m:02d}-{d}", "NOMINA INVENTADA", 2000, None, "c", "income") for m, d in ((2, 27), (3, 31), (4, 30), (5, 29), (6, 30))]
    filas += [(f"2026-{m:02d}-{d:02d}", "TIENDA", -50, None, "c", "expense") for m in range(2, 8) for d in range(1, 29)]
    conn = _db(tmp_path, [*filas, ("2026-07-30", "TIENDA", -50, None, "c", "expense")])
    _recurrentes(conn, "2026-07-30")
    assert forecast.forecast_month_end(conn, "2026-07-30").income == 2000


def test_un_cobro_de_fin_de_mes_que_cae_en_fin_de_semana_no_pierde_el_mes(tmp_path):
    dias = ["2026-01-31", "2026-02-28", "2026-03-31", "2026-04-30", "2026-06-01"]  # el 31 de mayo es domingo
    conn = _db(tmp_path, [(d, "HIPOTECA INVENTADA", -700, None, "c", "expense") for d in dias])
    assert _recurrentes(conn, "2026-06-10")["HIPOTECA INVENTADA"]["next_expected"] == "2026-06-30"
    # si pasa a cobrarse otro día, manda el nuevo desde el segundo; una sola vez (la nómina adelantada de diciembre) es una excepción
    antes = ["2026-01-05", "2026-02-05", "2026-03-05", "2026-04-20"]
    assert recurring.siguiente(antes, "mensual", 30) == "2026-05-05"
    assert recurring.siguiente([*antes, "2026-05-20"], "mensual", 30) == "2026-06-20"
    assert recurring.siguiente(["2026-09-30", "2026-10-30", "2026-11-30", "2026-12-19"], "mensual", 30) == "2027-01-30"


def test_un_recibo_devuelto_no_resta_de_lo_variable(tmp_path):
    filas = [(f"2026-{m:02d}-01", "ALQUILER INVENTADO", -600, None, "c", "expense") for m in range(1, 7)]
    filas += [("2026-06-03", "DEVOLUCION ALQUILER INVENTADO", 600, None, "c", "expense"),
              ("2026-06-05", "ALQUILER INVENTADO", -600, None, "c", "expense"), ("2026-06-10", "TIENDA", -300, None, "c", "expense")]
    conn = _db(tmp_path, filas)
    _recurrentes(conn, "2026-06-10")
    s = metrics.monthly_summary(conn, "2026-06")
    assert (s.fixed_expenses, s.variable_expenses) == (600, 300)


def test_el_cobro_de_la_tarjeta_ya_detallado_no_se_espera(tmp_path):
    filas = [(f"2026-{m:02d}-28", "LIQUIDACION TARJETA", -500, None, "c", "card_settlement") for m in range(5, 11)]
    conn = _db(tmp_path, [*filas, ("2026-11-28", "LIQUIDACION TARJETA", -500, None, "c", repo.COVERED_FLOW)])
    assert not _recurrentes(conn, "2026-12-10")


def test_el_ultimo_dia_del_mes_ese_mes_ya_cuenta(tmp_path):
    """El colchón y el mes medio dejaban fuera septiembre el mismo día 30; la solvencia, no."""
    filas = [(f"2026-{m:02d}-30", "TIENDA", -4000 if m == 9 else -1000, 3000, "c", "expense") for m in range(6, 10)]
    conn = _db(tmp_path, [("2026-06-01", "NOMINA", 1, None, "c", "income"), *filas])
    assert forecast.runway_months(conn, "2026-09-30", first="2026-06-01") == 1.5
    assert goals.baseline(conn).months[-1] == "2026-09"


def test_tasa_de_ahorro_con_un_mes_sin_ingresos(tmp_path):
    filas = [(f"2026-{m:02d}-01", "NOMINA", 2000, None, "c", "income") for m in range(1, 6)]
    filas += [(f"2026-{m:02d}-30" if m != 2 else "2026-02-28", "TIENDA", -1000, None, "c", "expense") for m in range(1, 7)]
    conn = _db(tmp_path, filas)
    [i] = [i for i in insights.savings_insights(conn, "2026-06", "2026-06-30", "2026-01-01") if i.kind == "savings_rate"]
    assert "40\u00a0% en los últimos 6 meses" in i.title and "Último mes completo: sin ingresos" in i.detail


def test_el_trimestre_en_curso_se_compara_por_meses_y_no_por_dias(tmp_path):
    conn = _db(tmp_path, [(f"2026-{m:02d}-01", "ALQUILER", -600, None, "c", "expense") for m in range(1, 6)]
               + [("2026-05-31", "TIENDA", -1, None, "c", "expense")])
    ps = period_summary.period_summary(conn, periods.parse_period("2026-Q2"))
    assert ps.prev_cutoff == "2026-02-28" and ps.prev_totals.expenses == 1200


def test_un_seguro_anual_es_todo_fijo_en_el_mes_medio(tmp_path):
    filas = [(f"{a}-07-10", "SEGURO INVENTADO", -600, None, "c", "expense") for a in (2024, 2025, 2026)]
    filas += [(f"2026-{m:02d}-{d}", "TIENDA", -10, None, "c", "expense") for m in range(5, 11) for d in ("01", "28")]
    conn = _db(tmp_path, [*filas, ("2026-11-02", "TIENDA", -10, None, "c", "expense")])
    with conn:
        conn.execute("UPDATE transactions SET category = 'Seguros' WHERE concept_clean LIKE 'SEGURO%'")
    _recurrentes(conn, "2026-11-02")
    [c] = [c for c in goals.baseline(conn).categories if c.category == "Seguros"]
    assert (c.total, c.fixed, c.variable) == (100, 100, 0)


def test_doce_meses_completos_aunque_los_datos_acaben_a_mitad(tmp_path):
    filas = [(f"{a}-{m:02d}-{d}", k, x, None, "c", f) for a, m in [(2025, m) for m in range(9, 13)] + [(2026, m) for m in range(1, 12)]
             for d, k, x, f in (("02", "TIENDA", -1500, "expense"), ("28", "NOMINA", 2000, "income"))]
    conn = _db(tmp_path, [*filas, ("2026-12-02", "TIENDA", -1500, None, "c", "expense")])
    s = forecast.savings_summary(conn, "2026-12-03", first="2025-09-02")["en_los_12_ultimos_meses_completos"]
    assert s["hasta"] == "2026-11" and s["ahorrado_total"] == 6000


def test_un_gasto_habitual_no_es_puntual_porque_falte_un_mes(tmp_path):
    filas = [(f"2026-{m:02d}-{d}", "SUPER", -200, None, "c", "expense") for m in (4, 5, 6, 8, 9, 10) for d in ("01", "28")]
    filas += [(f"2026-{m:02d}-10", "GOLF", -60, None, "c", "expense") for m in (4, 5, 8)] + [("2026-10-10", "GOLF", -400, None, "c", "expense")]
    conn = _db(tmp_path, filas)
    [c] = metrics.category_breakdown(conn, "2026-10", as_of="2026-10-31", first="2026-04-01")
    assert c.prev_months == ["2026-04", "2026-05", "2026-06", "2026-08", "2026-09"]
    assert insights._puntuales(conn, "Otros", "2026-10", c.prev_months, 350) == ([], 0)


def test_sin_ningun_mes_completo_no_hay_prevision(tmp_path):
    conn = _db(tmp_path, [(f"2026-03-{d}", "TIENDA", -10, None, "c", "expense") for d in range(10, 21)])
    assert forecast.forecast_month_end(conn, "2026-03-20", first="2026-03-10") is None
    assert forecast.usual_income(conn, "2026-03-20", first="2026-03-10") is None
    [r] = budgets.budget_status(conn, "2026-03", {"Otros": 200})  # en Plan tampoco: salía lo ya gastado como proyección
    assert r.spent == 110 and r.projected is None and r.over_by is None


def test_apartar_un_movimiento_no_cambia_el_saldo_del_banco(tmp_path):
    """Orden del Santander, del más reciente al más antiguo: sin el del medio, la cadena del día se rompía y el saldo pasaba a 90."""
    filas = [("2026-11-10", k, -10, saldo, "c", "expense") for k, saldo in (("PAN", 70), ("CAFE", 80), ("CINE", 90))]
    conn = _db(tmp_path, [("2026-11-09", "NOMINA", 100, 100, "c", "income"), *filas])
    repo.remove_transaction(conn, 3, "duplicado", now="t")
    assert forecast.last_balance(conn) == 70 and forecast.closing_balances(conn, "c", "2026-11-10", "2026-11-10") == {"2026-11-10": 70}
    # el mismo apunte cargado dos veces: el apartado no cuenta otra vez
    conn2 = _db(tmp_path / "b", [("2026-11-10", "PAN", -10, 90, "c", "expense"), ("2026-11-10", "PAN.", -10, 90, "c", "expense")])
    repo.remove_transaction(conn2, 2, "duplicado", now="t")
    assert conn2.execute(f"SELECT COUNT(*) FROM {forecast.CON_SALDO}").fetchone()[0] == 1 and forecast.last_balance(conn2) == 90


def test_el_aviso_de_saldo_no_inventa_un_ingreso(tmp_path):
    filas = [(f"2026-{m:02d}-20", "ALQUILER INVENTADO", -600, 100, "c", "expense") for m in range(6, 11)]
    conn = _db(tmp_path, filas)
    _recurrentes(conn, "2026-11-10")
    [a] = alerts.negative_balance_alert(conn, "2026-11-10")
    assert a.message == "Saldo previsto de -500\u00a0€ el 20 nov, con 600\u00a0€ de cargos hasta ese día"


def test_el_aviso_de_saldo_mira_los_treinta_dias(tmp_path):
    """Se paraba en el próximo ingreso, aunque fueran 10 € de intereses, y contaba dos veces la nómina de un extracto atrasado."""
    def libro(nombre, fin, saldo, alquiler):
        filas = [(d, k, a, saldo, "banco", "income" if a > 0 else "expense") for m in ("2025-12", "2026-01", "2026-02", "2026-03") for d, k, a in (
            (f"{m}-01", "RECIBO ALQUILER", alquiler), (f"{m}-25", "NOMINA", 2000), (f"{m}-15", "INTERESES", 10)) if d <= fin]
        filas += [(d, f"CAFE {d}", -1, saldo, "banco", "expense") for d in (periods.add_days("2025-12-01", 3 * i) for i in range(40)) if d <= fin]
        conn = _db(tmp_path / nombre, [*filas, ("2026-03-28", "TIENDA", -5, None, "tarjeta ****1111", "expense")])
        _recurrentes(conn, "2026-03-28")
        return [a.message.replace("\u00a0", " ") for a in alerts.negative_balance_alert(conn, "2026-03-28")]

    assert libro("a", "2026-03-28", 600, -1000) == ["Saldo previsto de -400 € el 1 abr, con 1.000 € de cargos hasta ese día"]
    assert libro("b", "2026-03-28", 1000, -1000) == []
    assert libro("c", "2026-03-20", 500, -3000) == ["Saldo previsto de -500 € el 1 abr, con 3.000 € de cargos hasta ese día"]


def test_al_modelo_no_le_llega_un_movimiento_suelto():
    a = {"type": "duplicate_charge", "message": "TIENDA INVENTADA: 49,99\u00a0€ cobrado dos veces el 9 y el 10"}
    texto = alerts.mensaje_para_modelo(a)
    assert "TIENDA INVENTADA" in texto and "49" not in texto and "el 9" not in texto


def _libro(tmp_path, fin_banco, fin_tarjeta):
    """De agosto a diciembre: 2.000 € de nómina el 28, 600 € de alquiler el 10, 10 € del banco cada cinco días y 60 € de tarjeta
    cada tres; cada extracto, hasta su día."""
    filas, saldo = [], 5000
    for d in (periods.add_days("2026-08-01", i) for i in range(153)):
        dia = int(d[8:])
        for toca, k, a, f in ((dia == 28, "NOMINA", 2000, "income"), (dia == 10, "RECIBO ALQUILER", -600, "expense"),
                              (dia % 5 == 1, f"CAFE {d}", -10, "expense")):
            if toca and d <= fin_banco:
                saldo += a
                filas.append((d, k, a, saldo, "banco", f))
        if dia % 3 == 1 and d <= fin_tarjeta:
            filas.append((d, f"TIENDA {d}", -60, None, "tarjeta ****1111", "expense"))
    conn = _db(tmp_path, filas)
    return conn, _recurrentes(conn, periods.as_of_date(conn))


def test_lo_que_falta_de_un_extracto_atrasado_se_espera(tmp_path):
    """El banco llega al 20 de diciembre y la tarjeta al 25 de noviembre: lo suyo no contaba ni como gastado ni como pendiente."""
    conn, _ = _libro(tmp_path / "a", "2026-12-20", "2026-12-20")
    al_dia = forecast.forecast_month_end(conn, "2026-12-19", first="2026-08-01")
    assert al_dia.sin_extracto == {}
    conn, _ = _libro(tmp_path / "b", "2026-12-20", "2026-11-25")
    f = forecast.forecast_month_end(conn, periods.as_of_date(conn), first="2026-08-01")
    assert f.sin_extracto == {"tarjeta ****1111": "2026-11-25"} and abs(f.expenses - al_dia.expenses) < 60
    # Plan hace la misma cuenta
    [r] = budgets.budget_status(conn, "2026-12", {"Otros": 1500})
    assert round(r.projected, 2) == round(f.expenses, 2)
    assert "extracto hasta el 25 de noviembre" in insights.forecast_insight(conn, periods.as_of_date(conn), "2026-08-01", "2026-12").detail


def test_el_cobro_sin_detalle_de_la_tarjeta_ya_hace_de_sus_compras(tmp_path):
    """Tarjeta de 20 € al día, con corte a fin de mes y cobro el 5. Si su extracto acaba en noviembre, el cobro de diciembre cuenta
    entero, y estimar además las compras que faltan era contarlas dos veces."""
    def prevision(nombre, fin_tarjeta, hoy="2026-12-20"):
        dias = [periods.add_days("2026-07-01", i) for i in range(183)]
        filas = [(d, f"TIENDA {d}", -20 - int(d[8:]) / 100, None, "tarjeta ****1111", "expense") for d in dias if d <= fin_tarjeta]
        for m in range(7, 13):
            antes = [x for x in dias if x[:7] == f"2026-{m - 1:02d}"]
            filas += [(f"2026-{m:02d}-02", "RECIBO ALQUILER", -600, None, "banco", "expense"),
                      *([(f"2026-{m:02d}-05", "LIQUIDACION TARJETA", round(sum(-20 - int(x[8:]) / 100 for x in antes), 2), None, "banco", "card_settlement")]
                        if antes else []), *((f"2026-{m:02d}-{x}", f"CAJERO {x}", -1, None, "banco", "expense") for x in ("08", "14", "20", "26"))]
        conn = _db(tmp_path / nombre, [f for f in filas if f[4] != "banco" or f[0] <= hoy])
        repo.mark_card_settlements(conn)
        _recurrentes(conn, hoy)
        [plan] = budgets.budget_status(conn, "2026-12", {"Otros": 1500})
        f = forecast.forecast_month_end(conn, hoy, first="2026-07-01")
        assert round(plan.projected, 2) == round(f.expenses, 2)
        return f.expenses

    al_dia = prevision("a", "2026-12-20")
    assert 1200 < al_dia < 1260
    assert abs(prevision("b", "2026-11-25") - al_dia) < 40  # el cobro del 5 de diciembre, sin su detalle
    assert abs(prevision("c", "2026-10-25", "2026-12-03") - prevision("d", "2026-12-03", "2026-12-03")) < 40  # y el que aún no ha llegado


def test_el_mes_en_curso_se_compara_hasta_donde_llegan_todos_los_extractos(tmp_path):
    """El banco llega al 20 y la tarjeta al 10: comparar con noviembre hasta el 20 decía que gastabas mucho menos."""
    from types import SimpleNamespace

    from moooney.web.app import month_bars, month_explorer

    def barras(nombre, fin_tarjeta, hoy="2026-12-20"):
        conn, _ = _libro(tmp_path / nombre, hoy, fin_tarjeta)
        ex = month_explorer(conn, "2026-12", hoy)
        serie = metrics.monthly_series(conn, "2026-12", 6, as_of=hoy, first="2026-08-01")
        b = month_bars(conn, "2026-12", SimpleNamespace(month="2026-12", series=serie), None, hoy, "2026-08-01")
        return ex["cutoff"], ex["comparable"], b["prev_label"], b["mom_exp"]

    *_, al_dia = barras("a", "2026-12-20")
    corte, comparable, dias, cambio = barras("b", "2026-12-10")
    assert (corte, comparable, dias) == (20, 10, "1–10 nov") and abs(cambio - al_dia) <= 8
    assert barras("c", "2026-11-25")[1:] == (0, None, None)  # de la tarjeta no se sabe nada de diciembre, y noviembre no está completo


def test_un_banco_atrasado_no_esconde_su_recibo_ni_inventa_que_falta_la_nomina(tmp_path):
    # el banco acaba el 6 de diciembre; el alquiler del 10 está por ver, y también falta del saldo
    conn, rec = _libro(tmp_path / "a", "2026-12-06", "2026-12-22")
    assert rec["RECIBO ALQUILER"]["visto"] == "2026-12-06" and rec["RECIBO ALQUILER"]["active"]
    assert recurring.por_ver(rec["RECIBO ALQUILER"], "2026-12-22", "2026-12-31") == ["2026-12-10"]
    assert recurring.vencimientos(rec["RECIBO ALQUILER"], "2026-12-22", "2026-12-31") == []  # en el calendario, solo lo que viene
    f = forecast.forecast_month_end(conn, "2026-12-22", first="2026-08-01")
    assert f.fixed_pending == 600 and f.income_pending == 2000
    # acaba el 21 de noviembre: ese mes no está completo, aunque haya compras de tarjeta en diciembre, y la nómina del 28 no «falta»
    conn, _ = _libro(tmp_path / "b", "2026-11-21", "2026-12-04")
    hoy = periods.as_of_date(conn)
    assert max(periods.full_months(conn, hoy)) == "2026-10" and forecast.usual_income(conn, hoy) == 2000
    assert not [a for a in alerts.recurring_alerts(conn, hoy) if a.type == "missing_income"]


def test_hasta_que_dia_se_conoce_cada_cuenta(tmp_path):
    def cuenta(nombre, *dias):
        return [(d, f"X {nombre}", -1, None, nombre, "expense") for d in dias]

    conn = _db(tmp_path, [
        *cuenta("uno", *(periods.add_days("2026-09-01", 3 * i) for i in range(35))),  # hasta el 12 de diciembre
        *cuenta("atrasada", *(periods.add_days("2026-09-01", 3 * i) for i in range(30))),  # hasta el 27 de noviembre
        *cuenta("tranquila", "2026-09-20", "2026-10-20", "2026-11-20"),  # una vez al mes: no le falta nada
        *cuenta("cerrada", "2026-09-01", "2026-09-05", "2026-10-02")])
    assert periods.coverage(conn, "2026-12-12") == {"uno": ("2026-12-12", False), "atrasada": ("2026-11-27", True),
                                                    "tranquila": ("2026-11-20", False), "cerrada": ("2026-12-12", False)}


def test_un_mes_al_que_le_falta_extracto_no_esta_completo(tmp_path):
    def meses(nombre, tarjeta, *bancos):
        filas = [(d, "CAFE", -1, None, f"banco {i}", "expense") for i, (cada, fin) in enumerate(bancos)
                 for d in (periods.add_days("2025-12-01", cada * n) for n in range(150)) if d <= fin]
        conn = _db(tmp_path / nombre, filas + [(d, "TIENDA", -5, None, "tarjeta ****1111", "expense") for d in tarjeta])
        return max(periods.full_months(conn, periods.as_of_date(conn)))

    cada_dos = [periods.add_days("2025-12-01", 2 * n) for n in range(80)]
    assert meses("al dia", [d for d in cada_dos if d <= "2026-04-05"], (1, "2026-04-05")) == "2026-03"
    assert meses("tarjeta atrasada", [d for d in cada_dos if d <= "2026-03-10"], (1, "2026-04-05")) == "2026-02"
    assert meses("de un viaje", ["2026-03-10", "2026-03-11", "2026-03-12"], (1, "2026-04-05")) == "2026-03"
    # el segundo banco se mira contra el último día que se conoce, no contra el del primero
    assert meses("dos bancos", [d for d in cada_dos if d <= "2026-04-10"], (1, "2026-03-31"), (7, "2026-03-25")) == "2026-02"


def test_un_dia_que_se_compensa_no_cambia_el_saldo(tmp_path):
    """Una compra y su devolución el último día: ninguno de los dos saldos parece el último y se cogía el de en medio."""
    antes = ("2026-11-05", "SUPER", -20, 1000, "c", "expense")
    casos = {"a": ([("DEVOLUCION TIENDA", 400, 1000), ("TIENDA", -400, 600)], 1000),
             "b": ([("AJUSTE", 0, 470), ("TIENDA", -40, 470), ("CINE", -490, 510)], 470),
             "c": ([("TIENDA", -50, 940), ("DEVOLUCION TIENDA", 50, 990), ("TIENDA", -50, 940), ("CAFE", -10, 990)], 940)}
    for nombre, (dia, cierre) in casos.items():
        conn = _db(tmp_path / nombre, [*(("2026-11-10", k, a, s, "c", "expense") for k, a, s in dia), antes])
        assert forecast.last_balance(conn) == cierre == forecast.closing_balances(conn, "c", "2026-11-01", "2026-11-30")["2026-11-10"], nombre


def test_apartar_una_compra_no_vuelve_a_contar_el_cobro_de_la_tarjeta(tmp_path):
    """El cobro lleva el número de contrato: se sabe de qué tarjeta es porque suma lo mismo que sus compras."""
    t, liq = "tarjeta ****1111", "LIQUIDACION DEL CONTRATO 0000 2222"
    conn = _db(tmp_path, [("2026-10-05", "TIENDA A", -470, None, t, "expense"), ("2026-10-15", "TIENDA B", -30, None, t, "expense"),
                          ("2026-11-05", "TIENDA C", -80, None, t, "expense"), ("2026-11-01", liq, -500, 900, "c", "card_settlement")])
    for apartada in (False, True):
        repo.mark_card_settlements(conn)
        assert [r[0] for r in conn.execute("SELECT flow_type FROM transactions WHERE account = 'c'")] == ["card_settlement_covered"]
        assert repo.pending_card_charges(conn) == [("2026-12-01", t, -80)]
        if not apartada:
            repo.remove_transaction(conn, 2, "duplicado", now="t")
    with conn:  # con todo pagado no se debe nada, pero el próximo cobro sigue teniendo su día
        conn.execute("DELETE FROM transactions WHERE concept = 'TIENDA C'")
    assert repo.pending_card_charges(conn) == [("2026-12-01", t, 0)] and forecast.proximos(conn, "2026-11-10") == []


def test_exportar_no_duplica_ni_reutiliza_identificadores(tmp_path):
    import re

    from moooney.export import transactions_ofx, transactions_qif

    conn = _db(tmp_path, [("2026-10-05", "TIENDA A", -300, None, "tarjeta ****1111", "expense"),
                          ("2026-10-15", "TIENDA B", -200, None, "tarjeta ****1111", "expense"),
                          ("2026-11-01", "LIQUIDACION TARJETA 1111", -500, 390, "c", "card_settlement_covered"),
                          ("2026-11-02", "LUZ", -110, 280, "c", "expense")])

    def suma(**filtro):
        return sum(float(x) for x in re.findall(r"^T(.+)$", transactions_qif(conn, **filtro)[0], re.M))

    assert suma() == -610 and suma(account="c") == -610 and suma(account="tarjeta ****1111") == -500

    def ids():
        return re.findall(r"<FITID>(.+?)</FITID>", transactions_ofx(conn)[0])

    antes = ids()
    repo.remove_transaction(conn, 1, "duplicado", now="t")
    repo.restore_transaction(conn, repo.removed_transactions(conn)[0]["id"])
    assert sorted(ids()) == sorted(antes) and len(set(antes)) == 4


def test_el_ritmo_no_se_compara_con_un_mes_a_medias(tmp_path):
    from moooney.web.app import month_explorer

    conn = _db(tmp_path, [(d, "SUPER", -50, None, "c", "expense") for d in ("2026-05-20", "2026-06-03", "2026-06-30", "2026-07-04")])
    assert month_explorer(conn, "2026-06", "2026-07-04")["prev"] is None
    assert month_explorer(conn, "2026-07", "2026-07-04")["prev"] is not None


def test_avisos_junta_en_una_linea_lo_que_ya_tocaba(tmp_path, monkeypatch):
    import re
    from pathlib import Path

    from fastapi.testclient import TestClient

    from moooney.config import load_settings
    from moooney.demo import build_demo
    from moooney.web.app import create_app

    monkeypatch.setenv("MOOONEY_OFFLINE", "1")
    cfg = build_demo(tmp_path / "demo", source_config=Path(__file__).resolve().parent.parent / "config", months=6)
    conn = repo.connect(load_settings(cfg).paths.db_path)
    hoy = periods.as_of_date(conn)
    ultimo = periods.add_days(hoy, -20)
    with conn:  # una suscripción semanal en una tarjeta cuyo extracto acaba veinte días antes que el del banco
        for i in range(12):
            conn.execute("INSERT INTO transactions (fingerprint, date, concept, concept_clean, amount, account, created_at, flow_type, category)"
                         " VALUES (?, ?, 'SERIES FALSAS', 'SERIES FALSAS', -5, 'tarjeta ****1111', 't', 'expense', 'Ocio')",
                         (f"s{i}", periods.add_days(ultimo, -7 * i)))
    with TestClient(create_app(cfg)) as c:
        texto = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", c.get("/alerts").text)).replace("\u00a0", " ")
    assert "Ya tocaban en tarjeta ****1111 −10,00 €" in texto and "2 movimientos que aún no se ven: su extracto acaba el" in texto


def _meses_iguales(tmp_path, *mas):
    """Cuatro meses calcados y cinco días del quinto: nómina el día 1 y, repartidos, 1.500 € de compras y 600 € de reembolsos."""
    filas = []
    for m in range(2, 7):
        for d in range(1, 29 if m < 6 else 6):
            dia = f"2026-{m:02d}-{d:02d}"
            filas += [(dia, "NOMINA INVENTADA", 2000, None, "c", "income")] * (d == 1)
            filas += [(dia, f"TIENDA {m} {d}", -1500 / 28, None, "c", "expense"), (dia, f"REEMBOLSO {m} {d}", 600 / 28, None, "c", "income")]
        filas += [(f"2026-{m:02d}-{d}", f"NADA {d}", -0.01, None, "c", "expense") for d in (29, 30, 31) if m in (3, 5) or (m == 4 and d < 31)]
    conn = _db(tmp_path, [*filas, *mas])
    _recurrentes(conn, "2026-06-05")
    return conn


def test_la_prevision_cuenta_lo_que_entra_ademas_de_la_nomina(tmp_path):
    """Contaba todo el gasto habitual y, de lo que entra, solo la nómina: se quedaba siempre corta y avisaba de
    que faltaría dinero. En un mes igual que los anteriores, el día 5 ya tiene que dar el ahorro de siempre."""
    conn = _meses_iguales(tmp_path, ("2026-06-05", "CAFE INVENTADO", -1, 5000, "c", "expense"))
    f = forecast.forecast_month_end(conn, "2026-06-05", first="2026-02-01")
    assert f.income_pending == 0
    assert f.net == pytest.approx(2000 + 600 - 1500, abs=40)
    # y el saldo, el mismo camino: lo de hoy más lo que falta por entrar y salir
    fin = next(p for p in forecast.saldo_previsto(conn, "2026-06-05", first="2026-02-01") if p["date"] == "2026-06-30")
    assert fin["saldo"] == pytest.approx(5000 + f.net - (f.income_so_far - f.spent), abs=1)


def test_un_ingreso_suelto_o_la_nomina_ya_cobrada_no_se_repiten(tmp_path):
    normal = forecast.forecast_month_end(_meses_iguales(tmp_path / "a"), "2026-06-05", first="2026-02-01").income
    herencia = _meses_iguales(tmp_path / "b", ("2026-04-10", "HERENCIA INVENTADA", 30000, None, "c", "income"))
    assert forecast.forecast_month_end(herencia, "2026-06-05", first="2026-02-01").income == pytest.approx(normal)
    # con dos meses no se sabe aún que la nómina se repite: si ya ha llegado, no se vuelve a contar repartida por días
    conn = _db(tmp_path / "c", [(f"2026-{m:02d}-{d:02d}", f"NOMINA {m}" if d == 1 else f"TIENDA {m} {d}", 2000 if d == 1 else -10, None, "c",
                                 "income" if d == 1 else "expense") for m in (4, 5, 6) for d in range(1, 32 if m == 5 else 31 if m == 4 else 6)])
    conn.execute("UPDATE transactions SET subcategory = 'nomina' WHERE flow_type = 'income'")
    assert forecast.forecast_month_end(conn, "2026-06-05", first="2026-04-01").income == 2000
