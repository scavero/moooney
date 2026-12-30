"""Libros que no se parecen a la demo: cortos, a medias, en negativo, solo con tarjeta… Ninguna página se rompe ni enseña algo raro,
y las frases dicen lo que de verdad se calcula."""

import calendar
import random
import re
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

from moooney.analytics import forecast, periods
from moooney.web.app import create_app
from tests.test_coherencia import monta, texto

CATEGORIAS = ("Alimentacion", "Ocio", "Compras", "Transporte", "Suscripciones", "Salud", "Educacion", "Seguros", "Vivienda", "Viajes",
              "Impuestos y tasas", "Comisiones bancarias", None)


def _al_azar(r):
    """Movimientos en céntimos, con la forma de `test_coherencia._libro`."""
    fin = date(r.choice((2025, 2026, 2028)), r.randint(1, 12), r.choice((1, 2, 10, 28)))
    if r.random() < 0.3:
        fin = fin.replace(day=calendar.monthrange(fin.year, fin.month)[1])
    tiendas = [(f"COMERCIO {chr(65 + i) * 2}", r.choice(CATEGORIAS), r.randint(300, 9000)) for i in range(r.randint(1, 25))]
    cuentas = r.choice((["banco"], ["banco", "otro banco"], ["banco", "tarjeta 1234"], ["tarjeta 1234"]))
    sueldo, dia_de_cobro, movs = r.choice((0, 90000, 200000)), r.choice((1, 15, 31)), []
    for n in range(r.choice((0, 12, 45, 200, 500)), -1, -1):
        d = fin - timedelta(days=n)
        ultimo, dia = calendar.monthrange(d.year, d.month)[1], d.isoformat()
        if sueldo and d.day == min(dia_de_cobro, ultimo):
            movs.append((dia, sueldo, "NOMINA", "Ingresos", "income", cuentas[0]))
        if d.day == ultimo:
            movs += [(dia, -50000, "ALQUILER", "Vivienda", "expense", cuentas[0]), (dia, -320, "INTERESES", "Transferencias", "income", cuentas[0])]
        if d.day == 5 and r.random() < 0.5:
            movs.append((dia, r.choice((-20000, 30000)), "FONDO", "Ahorro e inversion", "investment", cuentas[0]))
        for _ in range(r.choice((0, 0, 1, 2))):
            k, cat, base = r.choice(tiendas)
            devuelto = r.random() < 0.06
            movs.append((dia, base * r.choice((1, 3)) if devuelto else -base, "DEVOLUCION " * devuelto + k, cat, "expense", r.choice(cuentas)))
    return movs or [(fin.isoformat(), -100, "COMERCIO", "Ocio", "expense", cuentas[0])]


@pytest.fixture(autouse=True)
def sin_red(monkeypatch):
    monkeypatch.setenv("MOOONEY_OFFLINE", "1")


@pytest.mark.parametrize("semilla", range(12))
def test_ningun_libro_rompe_una_pagina(semilla, tmp_path):
    ajustes, conn = monta(tmp_path / "demo", _al_azar(random.Random(semilla)))
    hoy = periods.as_of_date(conn)
    meses = sorted({hoy[:7], periods.prev_month(hoy[:7]), periods.first_date(conn)[:7]})
    rutas = ["/", *(f"/?month={m}" for m in meses), f"/?period={hoy[:4]}", f"/?period={hoy[:4]}-Q{(int(hoy[5:7]) + 2) // 3}",
             f"/?start={periods.add_days(hoy, -400)}&end={hoy}", "/trends", "/transactions", "/transactions?group=cat", "/merchants", "/recurring",
             "/budgets", "/alerts", "/investments", *(f"/report?month={m}" for m in meses), "/api/summary"]
    with TestClient(create_app(ajustes), base_url="http://127.0.0.1") as c:
        for ruta in rutas:
            t = texto(re.sub(r"<script.*?</script>", " ", c.get(ruta).text, flags=re.S))  # el cliente levanta la excepción de un 500
            assert not (m := re.search(r"\b(?:None|nan|inf|Undefined)\b|(?<![\d.,])[-+−]0\s€", t)), f"{ruta}: {t[max(0, m.start() - 60):m.end() + 30]}"
    saldo = forecast.saldos_diarios(conn, periods.add_days(hoy, -45), hoy)
    assert not saldo or saldo[-1][1] == pytest.approx(forecast.last_balance(conn), abs=0.02)
    if f := forecast.forecast_month_end(conn, hoy, first=periods.first_date(conn)):
        assert f.expenses >= f.spent - 0.01  # lo que queda por gastar nunca resta


def _paginas(tmp_path, movs, *rutas):
    ajustes, conn = monta(tmp_path / "demo", movs)
    conn.close()
    with TestClient(create_app(ajustes), base_url="http://127.0.0.1") as c:
        return [texto(c.get(r).text) for r in rutas]


def _doce_meses(ultimo="2026-10-31"):
    """Un año de nómina, alquiler y compra, iguales todos los meses, hasta `ultimo`."""
    meses = [f"2025-{m:02d}" for m in (11, 12)] + [f"2026-{m:02d}" for m in range(1, 11)]
    movs = [(f"{m}-{d}", c, k, cat, f, "banco") for m in meses
            for d, c, k, cat, f in (("01", 200000, "NOMINA", "Ingresos", "income"), ("02", -80000, "ALQUILER", "Vivienda", "expense"),
                                    ("28", -20000, "SUPER", "Alimentacion", "expense"))]
    return [m for m in movs if m[0] <= ultimo] + [(ultimo, -1000, "SUPER", "Alimentacion", "expense", "banco")]


def test_un_ingreso_en_negativo_se_pliega_con_las_demas_categorias(tmp_path):
    movs = _doce_meses() + [("2026-10-09", -5000 - i, f"TIENDA {i}", cat, "expense", "banco") for i, cat in enumerate(CATEGORIAS[:-1])]
    [mes, anio] = _paginas(tmp_path, [*movs, ("2026-10-31", -320, "INTERESES", "Transferencias", "income", "banco")], "/?month=2026-10", "/?period=2026")
    assert "Otras" in mes and ", devuelto" in mes.lower() and ", devuelto" in anio.lower()


def test_con_el_mes_completo_ya_no_se_preve(tmp_path):
    [cerrado] = _paginas(tmp_path / "a", _doce_meses(), "/")
    assert "Mes cerrado" in cerrado and "Ahorro del mes" in cerrado and "Vas camino" not in cerrado and "a fin de mes" not in cerrado
    [abierto] = _paginas(tmp_path / "b", _doce_meses("2026-10-30"), "/")
    assert "A día 30 de 31" in abierto and "Vas camino" in abierto


def test_lo_que_encarecio_un_mes_es_la_misma_cifra_en_el_mes_y_en_el_periodo(tmp_path):
    movs = _doce_meses() + [(f"2026-{m:02d}-15", -c, "CINE", "Ocio", "expense", "banco") for m, c in ((3, 4000), (6, 9000), (8, 60000), (9, 5000))]
    [mes, trimestre, anio] = _paginas(tmp_path, movs, "/?month=2026-08", "/?period=2026-Q3", "/?period=2026")
    cifras = {re.search(r"([\d.]+\s€) más de lo normal en Ocio", t)[1] for t in (mes, trimestre, anio)}
    assert cifras == {"578\u00a0€"}  # 600 € menos la media de los seis meses anteriores


def test_la_linea_del_saldo_no_inventa_dias_ni_se_deja_el_anio(tmp_path):
    from moooney.web.app import curva_saldo
    from tests.test_cifras import _db

    filas = [("2024-09-01", "NOMINA", 2000, 3000, "a", "income"), ("2024-11-28", "SUPER", -2900, 100, "a", "expense"),
             ("2024-12-01", "NOMINA", 2000, 2100, "a", "income"), ("2026-09-30", "SUPER", -10, 2090, "a", "expense")]
    conn = _db(tmp_path, filas)
    assert "el 28 nov 2024" in curva_saldo(conn, "2024-09-01", "2026-09-30", first="2024-09-01")["frase_saldo"]
    assert "el 28 nov." in curva_saldo(conn, "2024-09-01", "2024-12-31", first="2024-09-01")["frase_saldo"]
    assert curva_saldo(conn, "2024-09-01", "2024-09-30", "2024-09-12", "2024-09-01")["curva"]["datos"]["dias"][0] == "2024-08-31"


def test_una_devolucion_grande_no_se_espera_todos_los_meses(tmp_path):
    """Con más devuelto que gastado en los tres últimos meses, salía «llevas 870 € de 838 € previstos»."""
    movs = [m for m in _doce_meses() if m[0] < "2026-10-10"] + [("2026-10-10", -1000, "SUPER", "Alimentacion", "expense", "banco")]
    movs += [(f"2026-{m:02d}-20", 150000, "DEVOLUCION TIENDA", "Compras", "expense", "banco") for m in (7, 8, 9)]
    _, conn = monta(tmp_path / "demo", movs)
    f = forecast.forecast_month_end(conn, "2026-10-10", first="2025-11-01")
    assert f.spent == 810 and f.variable_expected_rest > 0 and f.expenses > f.spent
