"""Cifras (auditoría 2026-11, bloque D). Movimientos inventados."""

from moooney.analytics import alerts, forecast, recurring, yearly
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
    assert forecast._pending_recurring(conn, "2026-11-10", "2026-11-30", ("expense",)) == 240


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


def test_febrero_bisiesto():
    assert yearly._shift_year("2029-02-28", -1) == "2028-02-29"
    assert yearly._shift_year("2028-02-28", -1) == "2027-02-28"  # en bisiesto el 28 no es fin de mes
    assert yearly._shift_year("2028-02-29", 1) == "2029-02-28"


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
