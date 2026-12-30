"""Las gráficas que dibuja el servidor (web/graficos.py) y la previsión del saldo que enseña una de ellas."""

import random
import re

import pytest

from moooney.analytics import forecast, periods
from moooney.db import repo
from moooney.demo import build_demo
from moooney.web import graficos
from tests.test_periods import REPO_CONFIG


def _entrada(nombre, total):
    return {"sub": nombre, "category": "Ingresos", "total": total, "n": 1}


def _gasto(nombre, importe):
    return {"nombre": nombre, "importe": importe, "fijo": 0, "cambio": None}


def _suma(nodos):
    return sum(n["cts"] for n in nodos)


def _tramos(d):
    """Los dos extremos de una cinta: (arriba, abajo) en x = 0 y en x = 100."""
    a0, _, _, b0, b1, _, _, a1 = (float(x) for x in re.fullmatch(
        r"M0 (\S+)C50 (\S+) 50 (\S+) 100 (\S+)V([\d.]+)C50 (\S+) 50 (\S+) 0 (\S+)Z", d).groups())
    return (a0, a1), (b0, b1)


@pytest.mark.parametrize("semilla", range(60))
def test_el_flujo_cuadra_al_centimo_y_las_cintas_no_dejan_huecos(semilla):
    """Meses de todo tipo: con pérdidas, con categorías en negativo, con dinero que vuelve del ahorro y sin ingresos."""
    r = random.Random(semilla)
    ingresos = [_entrada(f"i{i}", round(r.uniform(-50, 2500), 2)) for i in range(r.randint(0, 9))]
    gastos = [_gasto(f"g{i}", round(r.uniform(-300, 900), 2)) for i in range(r.randint(0, 14))]
    f = graficos.flujo(ingresos, gastos, round(r.uniform(-400, 600), 2))
    if f is None:
        assert not any(i["total"] > 0 for i in ingresos) and not any(g["importe"] for g in gastos)
        return
    assert _suma(f["entra"]) == _suma(f["sale"]) == round(f["total"] * 100)
    assert all(n["cts"] > 0 for n in [*f["entra"], *f["sale"]])
    for nodos, lado in ((f["entra"], 1), (f["sale"], 0)):  # por el centro pasan una detrás de otra, sin huecos ni solapes
        y = f["centro"]
        for n in nodos:
            arriba, abajo = _tramos(n["cinta"])[lado]
            assert arriba == pytest.approx(y, abs=0.11) and abajo >= arriba
            y = abajo
        assert y == pytest.approx(f["centro"] + graficos.ALTO, abs=0.2)
    for n in f["entra"] + f["sale"]:
        assert _suma(n["resto"]) == n["cts"] if n.get("resto") else True
    assert len(f["entra"]) <= graficos.MAX_INGRESOS + 3 and len(f["sale"]) <= graficos.MAX_GASTOS + 3
    # lo que no es ingreso no se esconde en «Otras entradas»; un ingreso devuelto no es una categoría de gasto
    assert not {"saldo", "ahorro"} & {x["tipo"] for n in f["entra"] for x in n.get("resto", [])}
    assert all(n["categoria"] == "Ingresos" for n in f["sale"] if n["tipo"] == "quitado")


def test_el_flujo_dice_de_donde_sale_lo_que_falta():
    f = graficos.flujo([_entrada("nomina", 1000)], [_gasto("Ocio", 1300), _gasto("Compras", -40)], 100)
    assert {n["nombre"]: n["importe"] for n in f["entra"]} == {"nomina": 1000, "De lo que ya tenías": 360, "Compras": 40}
    assert {n["nombre"]: n["importe"] for n in f["sale"]} == {"Ocio": 1300, "Apartado": 100}
    f = graficos.flujo([_entrada("nomina", 1000)], [_gasto("Ocio", 1100)], -300)
    assert {n["nombre"]: n["importe"] for n in f["entra"]} == {"nomina": 1000, "De tus ahorros": 300}
    assert {n["nombre"]: n["importe"] for n in f["sale"]} == {"Ocio": 1100, "Te queda": 200}
    assert graficos.flujo([], [], 0) is None and graficos.flujo([], [_gasto("Ocio", 0)], 0) is None


@pytest.mark.parametrize(("lo", "hi"), [(0, 1), (0, 3512), (6290, 9213), (-420, 1800), (-3, 4), (0, 98000), (1200, 1201)])
def test_las_rayas_del_eje_son_pocas_y_redondas(lo, hi):
    ms = graficos.marcas(lo, hi)
    assert 1 <= len(ms) <= 5 and all(lo <= m <= hi for m in ms)
    pasos = {round(b - a, 6) for a, b in zip(ms, ms[1:], strict=False)}
    assert len(pasos) <= 1 and all(re.fullmatch(r"[125]0*", f"{p:g}") for p in pasos)


def test_la_linea_del_saldo_marca_lo_mas_bajo():
    real = [("2026-01-01", 500.0), ("2026-01-02", 120.0), ("2026-01-03", 900.0)]
    s = graficos.saldo(real)
    assert (s["bajo"]["dia"], s["bajo"]["saldo"], s["bajo"]["ultimo"]) == ("2026-01-02", 120.0, False) and s["prevista"] == ""
    previsto = [{"date": "2026-01-04", "cobros": 800.0, "saldo": 700.0}, {"date": "2026-01-05", "cobros": -50.0, "saldo": -90.0}]
    s = graficos.saldo(real, previsto)
    assert s["bajo"]["dia"] == "2026-01-05" and s["bajo"]["ultimo"]  # con previsión, el punto más bajo de lo que viene
    assert any(e["valor"] == 0 for e in s["eje"])
    assert graficos.saldo(real[:1]) is None


def test_la_linea_de_cada_categoria_deja_el_hueco_del_mes_a_medias():
    g = graficos.mini([10.0, 20.0, 15.0], [("2026-05", 15.0, 10.0, 20.0), ("2026-06", 15.0, 5.0, 25.0)], 1)
    xs = [float(p.split()[0]) for p in g["linea"][1:].split("L")] + [float(p.split()[0]) for p in g["prevista"][1:].split("L")]
    assert xs == [0, 20, 40, 40, 80, 100]
    for d in (g["linea"], g["prevista"], g["banda"][:-1]):
        assert all(0 <= float(p.split()[1]) <= g["alto"] for p in d[1:].split("L"))
    graficos.mini([0.0] * 6, [("2026-05", 0.0, 0.0, 0.0)])  # una categoría que se ha quedado en nada


@pytest.fixture(scope="module")
def demo(tmp_path_factory):
    t = tmp_path_factory.mktemp("saldo")
    build_demo(t, source_config=REPO_CONFIG)
    conn = repo.connect(t / "moooney.db")
    yield conn, periods.as_of_date(conn), periods.first_date(conn)
    conn.close()


def test_el_saldo_previsto_llega_a_la_misma_cifra_que_la_prevision_del_mes(demo):
    """Dos caminos a la misma cifra: el saldo de hoy más lo que falta por entrar y salir según la previsión de fin de mes."""
    conn, as_of, first = demo
    previsto = forecast.saldo_previsto(conn, as_of, first=first)
    assert [p["date"] for p in previsto] == [periods.add_days(as_of, i) for i in range(1, 31)]
    fin = next(p for p in previsto if p["date"] == periods.month_bounds(as_of[:7])[1])
    fme = forecast.forecast_month_end(conn, as_of, first=first)
    ido = conn.execute("SELECT SUM(amount) FROM transactions WHERE date >= ? AND flow_type != 'investment'", (as_of[:7] + "-01",)).fetchone()[0]
    assert fin["saldo"] == pytest.approx(forecast.last_balance(conn) + fme.net - ido, abs=1)
    assert all(p["saldo"] <= p["cobros"] for p in previsto)


def test_una_cuenta_que_empieza_a_mitad_no_es_dinero_que_entra(tmp_path):
    """La segunda cuenta, con 20.000 €, se conoce desde el día 15: la línea daba un salto y decía «Empezaste con 1.300 €». Y en el primer mes
    de los datos se empieza con lo que había antes del primer movimiento."""
    from tests.test_cifras import _db

    conn = _db(tmp_path, [("2026-06-01", "NOMINA", 2000, 3000, "a", "income"), ("2026-06-10", "SUPER", -700, 2300, "a", "expense"),
                          ("2026-06-15", "GAS", -50, 19950, "b", "expense"), ("2026-06-30", "ALQUILER", -800, 1500, "a", "expense")])
    dias = dict(forecast.saldos_diarios(conn, "2026-05-31", "2026-06-30"))
    assert [dias[d] for d in ("2026-05-31", "2026-06-01", "2026-06-14", "2026-06-15", "2026-06-30")] == [21000, 23000, 22300, 22250, 21450]


def test_la_frase_del_saldo_no_inventa_ingresos_ni_promete_lo_que_ya_ha_pasado(monkeypatch, tmp_path):
    from moooney.web import app
    from tests.test_cifras import _db

    conn = _db(tmp_path, [("2026-06-01", "SUPER", -10, 100, "a", "expense")])

    def frase(hoy, dentro, proximos, otros=0.0):
        monkeypatch.setattr(forecast, "saldos_diarios", lambda *a: [("2026-06-07", 100.0), ("2026-06-08", hoy)])
        monkeypatch.setattr(forecast, "saldo_previsto", lambda *a, **k: [{"date": "2026-06-09", "cobros": 0.0, "otros": otros, "saldo": dentro}])
        monkeypatch.setattr(forecast, "proximos", lambda *a: proximos)
        return app.curva_saldo(conn, "", "", "2026-06-08")["frase_saldo"]

    nomina = [{"key": "NOMINA", "next_expected": "2026-06-09", "amount_avg": 2000.0, "flow_type": "income"}]
    assert frase(500.0, 300.0, nomina) == "Si cobras y gastas como siempre, dentro de 30 días te quedarán unos 300\u00a0€."
    assert frase(500.0, 300.0, []) == "Si gastas como siempre y no entra nada, dentro de 30 días te quedarán unos 300\u00a0€."
    assert frase(500.0, 300.0, [], otros=20.0).startswith("Si cobras y gastas como siempre")  # sin nómina, pero con otros ingresos habituales
    assert "te quedas sin saldo hacia el 9 jun" in frase(50.0, -80.0, nomina)
    assert frase(300.0, 500.0, nomina) == "Si cobras y gastas como siempre, en 30 días no bajarás de lo que tienes hoy."  # decía «no bajarás de unos 500 €»
    assert frase(-150.0, -90.0, nomina) == "Estás en negativo: te faltan 150\u00a0€. Si cobras y gastas como siempre, no irá a más."
    assert frase(-150.0, -400.0, nomina).startswith("Estás en negativo. Si cobras y gastas como siempre, llegarían a faltarte unos 400")


def test_el_saldo_de_cada_dia_es_el_del_extracto(demo):
    conn, as_of, _ = demo
    dias = forecast.saldos_diarios(conn, "2026-08-01", as_of)
    assert len(dias) == periods.dias_entre("2026-08-01", as_of) + 1
    for d, v in dias:
        ultimo = conn.execute("SELECT balance FROM transactions WHERE date <= ? ORDER BY date DESC, id DESC LIMIT 1", (d,)).fetchone()[0]
        assert v == pytest.approx(ultimo, abs=0.01), d
