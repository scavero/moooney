"""Tendencia, estacionalidad y previsión con banda: series inventadas."""

from collections import defaultdict
from itertools import pairwise
from random import Random

from moooney.analytics import trends


def _months(n: int, year: int = 2024) -> list[str]:
    return [f"{year + i // 12}-{i % 12 + 1:02d}" for i in range(n)]


AHEAD = ["2026-01", "2026-02", "2026-03"]


def test_con_pocos_meses_no_se_dice_nada():
    assert trends.analyze("X", [100.0] * 5, _months(5), AHEAD) is None
    assert trends.analyze("X", [0.0] * 12, _months(12), AHEAD) is None


def test_serie_plana_es_estable_y_la_banda_se_cierra():
    t = trends.analyze("Vivienda", [800.0] * 24, _months(24), AHEAD)
    assert t.yearly and t.change == 0 and trends.describe(t) == "estable"
    assert t.error == 0 and t.forecast[0] == ("2026-01", 800.0, 800.0, 800.0)


def test_subida_anual_y_pico_de_diciembre():
    xs = [300.0] * 24
    xs[11], xs[23] = 600.0, 660.0                      # dos diciembres altos
    xs = [x * (1.2 if i >= 12 else 1) for i, x in enumerate(xs)]
    t = trends.analyze("Compras", xs, _months(24), AHEAD)
    assert t.yearly and 0.15 < t.change < 0.30 and t.change_eur > 50
    assert [c for c, _ in t.peaks] == [12]
    texto = trends.describe(t)
    assert "sube un" in texto and "en un año" in texto and "pico en diciembre" in texto
    lo, hi = t.forecast[0][2], t.forecast[0][3]
    assert 0 <= lo <= t.forecast[0][1] <= hi


def test_el_patron_del_año_gana_cuando_hay_estacionalidad():
    xs = [100.0 + (400.0 if i % 12 in (6, 7) else 0.0) for i in range(36)]   # verano caro, tres años
    t = trends.analyze("Viajes", xs, _months(36, 2023), ["2026-01", "2026-07"])
    assert t.model == "patrón del año"
    assert t.forecast[1][1] > 2 * t.forecast[0][1]     # julio previsto muy por encima de enero


def test_una_subida_desde_casi_nada_se_dice_en_euros():
    t = trends.analyze("Ocio", [0.1] * 12 + [90.0] * 12, _months(24), AHEAD)
    assert trends.describe(t).startswith("sube en un año, +90\u00a0€ al mes")


def test_con_un_año_la_tendencia_es_provisional():
    t = trends.analyze("Ocio", [50.0] * 9 + [90.0] * 3, _months(12), AHEAD)
    assert not t.yearly and "provisional" in trends.describe(t) and not t.peaks


def test_las_frases_de_la_lectura_llevan_cada_cifra_con_su_nombre():
    """El modelo daba el error de una categoría por su parte de fondo y los euros al mes por anuales."""
    def t(name, **k):
        return trends.Trend(**{"name": name, "n": 24, "level": 100.0, "change": 0.0, "change_eur": 0.0, "yearly": True, "peaks": [], "model": "m",
                               "error": 0.1, "forecast": [("2026-01", 2907.4, 2500.0, 3300.0), ("2026-02", 2702.0, 2300.0, 3100.0)], **k})

    compras = t("Compras", level=400.0, change=0.38, change_eur=92.0, error=0.48, core=0.68, odd=("2025-11", 1445.0), peaks=[(7, 0.4)])
    ocio = t("Ocio", change=-0.25, change_eur=-71.0, core=0.38, peaks=[(1, 0.3), (8, 0.5)])
    f = {k: [x.replace("\u00a0", " ") for x in v]
         for k, v in trends.frases(t("Gasto total"), [compras, ocio, t("Vivienda", core=1.0), t("Luz", step=("2025-07", 60.0, 90.0))]).items()}
    assert f == {
        "Lo que está cambiando": [
            "**Gasto total**: estable.",
            "**Compras**: sube un 38 % en un año, +92 € al mes; pico en julio (+40 %); noviembre de 2025 fue un mes raro: 1.445 € por encima de "
            "lo normal. Es un gasto muy irregular: al preverlo, el error habitual es del 48 %.",
            "**Ocio**: baja un 25 % en un año, -71 € al mes; pico en enero (+30 %) y agosto (+50 %).",
            "**Luz**: subió de escalón en julio de 2025: de 60 € a 90 € al mes."],
        "Lo que viene": [
            "**Gasto total previsto**: 2.907 € en enero de 2026 (entre 2.500 € y 3.300 €); 2.702 € en febrero de 2026 (entre 2.300 € y 3.100 €).",
            "**Ocio**: suele tener pico en enero, un 30 % por encima de su media."],
        "Dónde mirar": [
            "**Compras**: 400 € al mes en los 12 últimos meses. El 68 % va a comercios a los que vuelves casi todos los meses; el resto son compras puntuales.",
            "**Ocio**: 100 € al mes en los 12 últimos meses. El 38 % va a comercios a los que vuelves casi todos los meses; el resto son compras puntuales."]}


def test_escalon_sostenido_y_no_dos_meses_caros():
    t = trends.analyze("Suministros", [100.0, 110.0, 95.0, 105.0, 100.0, 108.0, 150.0, 160.0, 155.0, 158.0], _months(10), AHEAD)
    assert t.step == ("2024-07", 103.0, 155.75) and t.odd is None
    assert "subió de escalón en julio de 2024: de 103 € a 156 € al mes" in trends.describe(t).replace("\u00a0", " ")
    # dos meses altos y vuelta a lo de siempre no es un escalón
    assert trends.analyze("X", [100.0] * 6 + [160.0, 160.0, 100.0, 100.0], _months(10), AHEAD).step is None
    # ni una subida pequeña
    assert trends.analyze("X", [100.0] * 6 + [110.0] * 4, _months(10), AHEAD).step is None


def test_mes_raro_y_el_pico_de_temporada_no_lo_es():
    xs = [200.0, 210.0, 190.0, 205.0, 195.0, 200.0, 208.0, 600.0, 198.0, 202.0]
    t = trends.analyze("Hogar", xs, _months(10), AHEAD)
    assert t.step is None and t.odd == ("2024-08", 399.0)
    assert "agosto de 2024 fue un mes raro: 399 € por encima de lo normal" in trends.describe(t).replace("\u00a0", " ")
    assert trends.odd_month(xs, _months(10), {8}) is None            # si agosto es su pico de cada año, se espera
    assert trends.odd_month([200.0] * 3 + [600.0] + [200.0] * 8, _months(12), set()) is None   # hace más de 6 meses
    # un recibo que empezó hace año y medio: lo normal es lo del último año, no los 0 € de antes
    xs = [0.0] * 30 + [100.0, 105.0, 98.0, 102.0, 100.0, 103.0] * 3
    assert trends.odd_month(xs, _months(48), set()) is None
    assert trends.odd_month([*xs[:-1], 400.0], _months(48), set()) == ("2027-12", 299.0)
    # y en un gasto nuevo aún no hay un mes normal con el que comparar
    nuevo = trends.analyze("Cuotas", [0.0] * 22 + [90.0, 90.0], _months(24), AHEAD)
    assert nuevo.step is None and nuevo.change is None and nuevo.odd is None


def test_de_fondo_frente_a_puntual(tmp_path):
    from moooney.db import repo
    from moooney.web.queries import core_share, trends_analysis
    from tests.test_analytics import _tx

    conn = repo.connect(tmp_path / "t.db")
    filas = [(f"2025-{m:02d}-05", "SUPER INVENTADO", -100.0, "Alimentacion", "expense") for m in range(1, 9)]
    filas += [("2025-03-10", "MUEBLES FICTICIOS", -400.0, "Hogar", "expense"),
              ("2025-04-10", "BAR DE PASO", -200.0, "Alimentacion", "expense"),
              ("2025-08-31", "NOMINA", 2000.0, "Ingresos", "income")]
    _tx(conn, filas)
    meses = [f"2025-{m:02d}" for m in range(1, 9)]
    share = core_share(conn, meses)
    assert share["Alimentacion"] == 0.8 and share["Hogar"] == 0.0 and share[""] == 800 / 1400
    tr = trends_analysis(conn, "2025-09-10", "2025-01-01")
    assert tr["total"].core == share[""] and {t.name: t.core for t in tr["trends"]}["Alimentacion"] == 0.8


def test_ni_un_escalon_ni_un_mes_suelto_cuentan_como_pico_de_temporada():
    # dos años planos a 40 € y, desde junio del segundo, 110 €: es un escalón, no un pico en junio-julio
    xs = [40.0] * 17 + [110.0] * 7
    t = trends.analyze("Ocio", xs, _months(24), AHEAD)
    assert t.step is not None and t.peaks == []
    # un agosto con un sofá no es «pico en agosto»: es un mes raro
    xs = [100.0] * 24
    xs[19] = 750.0
    t = trends.analyze("Compras", xs, _months(24), AHEAD)
    assert t.peaks == [] and t.odd == ("2025-08", 650.0)


def _inventada(clase: str, n: int, r: Random) -> list[float]:
    nivel, cv = r.uniform(60, 900), r.uniform(0.05, 0.45)
    ruido = lambda c: r.lognormvariate(-c * c / 2, c)  # noqa: E731  # de media 1
    if clase == "tendencia":
        g = r.uniform(-0.015, 0.02)
        return [nivel * (1 + g) ** i * ruido(cv * 0.6) for i in range(n)]
    if clase == "temporada":
        caros = {k: r.uniform(1.4, 2.2) for k in r.sample(range(12), 2)}
        return [nivel * caros.get(i % 12, 1) * ruido(cv * 0.5) for i in range(n)]
    if clase == "deriva":
        out = [nivel]
        while len(out) < n:
            out.append(out[-1] * ruido(cv * 0.35))
        return out
    if clase == "a ratos":
        return [nivel * ruido(0.5) if r.random() < 0.55 else 0.0 for _ in range(n)]
    return [nivel * ruido(cv) for _ in range(n)]


def test_el_rango_acierta_ocho_de_cada_diez():
    """La página dice que el gasto cae en el rango 8 de cada 10 veces: que sea verdad a uno, dos y tres meses vista, con poca y con
    mucha historia y en cada clase de serie. Suponer que el error crece con la raíz del tiempo daba un 72 % a un mes y un 92 % a tres."""
    r, dentro = Random(7), defaultdict(list)
    for clase in ("ruido", "tendencia", "temporada", "deriva", "a ratos"):
        for n in (6, 9, 14, 20, 26, 38):
            for _ in range(60):
                xs = _inventada(clase, n + 4, r)
                t = trends.analyze("X", xs[:n], _months(n), _months(n + 4)[n + 1:])  # entre medias, el mes en curso, que no se conoce
                anchos = [hi - p for _, p, _, hi in t.forecast] if t else []
                assert all(b > a - 1e-6 for a, b in pairwise(anchos))  # más lejos nunca se sabe más
                for h in range(len(anchos)):
                    _, _, lo, hi = t.forecast[h]
                    for grupo in (f"a {h + 1} meses", f"{n} de historia", clase):
                        dentro[grupo].append(lo <= xs[n + 1 + h] <= hi)
    acierto = {g: sum(v) / len(v) for g, v in dentro.items()}
    print({g: f"{a:.1%}" for g, a in acierto.items()})  # se ve con `pytest -s`: es la medida de docs/RELIABILITY.md
    assert all(0.72 <= a <= 0.88 for a in acierto.values()), acierto  # lo más difícil, un gasto que va a la deriva: 73 %
    assert all(0.77 <= acierto[f"a {h} meses"] <= 0.85 for h in (1, 2, 3)), acierto


def test_una_categoria_con_reembolsos_no_rompe_la_pagina():
    """900 € en enero, nada hasta octubre y tres meses de reembolsos: el escalón partía de 0 € y dividía por él."""
    for antes in (0.0, -5.0, 30.0):
        t = trends.analyze("Salud", [900.0, *[antes] * 8, -60.0, -60.0, -60.0], _months(12), ["2025-02", "2025-03"])
        assert all(lo <= p <= hi for _, p, lo, hi in t.forecast)


def test_tras_un_escalón_los_métodos_ven_el_nivel_actual():
    """Saltó el nivel (100 → 160): la previsión se ancla al nivel de después, no a la media arrastrada
    por los meses baratos de antes."""
    xs = [100.0] * 10 + [160.0] * 6
    t = trends.analyze("Suministros", xs, _months(16), ["2026-07", "2026-08", "2026-09"])
    assert t.step is not None
    p = t.forecast[0][1]
    assert p > 130  # con la media arrastrada quedaría cerca de 130; el nivel actual es 160


def test_gana_el_metodo_con_menos_error_cuadrático():
    """El ganador se elige por RMSE (castiga los fallos grandes), no por el error medio: una serie
    con picos estables premia al suavizado frente a la media de 3."""
    xs = [100.0 + (60.0 if i % 3 == 2 else 0.0) for i in range(12)]  # cada 3º mes un pico
    t = trends.analyze("Ocio", xs, _months(12), ["2025-01"])
    assert t.model in trends.MODELS and t.error is not None and t.error >= 0
    assert t.forecast[0][1] >= 0 and t.forecast[0][2] <= t.forecast[0][1] <= t.forecast[0][3]


def _prev(xs, n_ahead=3, year=2024):
    """La serie `xs` desde enero de `year`, y la previsión de los meses siguientes."""
    todos = _months(len(xs) + n_ahead, year)
    return trends.analyze("X", xs, todos[:len(xs)], todos[len(xs):])


def test_el_backtest_solo_sabe_lo_que_se_sabía_cada_mes():
    """Ni siquiera el escalón: a los dos meses de subir aún no se puede llamar escalón."""
    xs = [100.0] * 10 + [160.0] * 6
    vistos = []

    def spy(pref_xs, pref_months, target):
        vistos.append((len(pref_xs), pref_xs[0]))
        return pref_xs[-1]

    trends._fallos(spy, xs, _months(16))
    assert vistos == [(10, 100.0), (11, 100.0), (12, 100.0), (13, 160.0), (14, 160.0), (15, 160.0)]
    vistos.clear()
    trends._fallos(spy, xs, _months(16), 3)  # a tres meses vista se sabe lo de tres meses antes
    assert [n for n, _ in vistos] == [8, 9, 10, 11, 12, 13]


def test_tras_un_escalón_se_prevé_el_nivel_de_ahora():
    for antes, ahora in ((100.0, 200.0), (200.0, 100.0), (10.0, 300.0)):  # arriba, abajo y desde casi nada
        t = _prev([antes] * 21 + [ahora] * 3)
        assert t.step == ("2025-10", antes, ahora)
        assert [round(p, 2) for _, p, _, _ in t.forecast] == [ahora] * 3
    # si se deja de gastar, se prevé 0 €, pero con la banda de lo que falló al preverlo
    t = _prev([100.0] * 18 + [0.0] * 6)
    assert t.forecast[0][1] == 0 and t.forecast[0][3] > 20 and t.error is None
    # dos escalones seguidos: cuenta el último
    assert _prev([100.0] * 5 + [500.0] * 6 + [150.0] * 3).step == ("2024-12", 500.0, 150.0)


def test_un_final_de_año_caro_de_siempre_no_es_un_escalón():
    xs = ([100.0] * 9 + [300.0] * 3) * 2
    t = _prev(xs)
    assert t.step is None and t.peaks and all(c >= 10 for c, _ in t.peaks)
    assert t.odd is None  # el tercer mes caro no sale entre los dos picos que se enseñan, pero también se espera
    # con un solo año aún no se puede saber, y se dice lo que se ve
    assert _prev(xs[:12]).step == ("2024-10", 100.0, 300.0)


def test_el_índice_del_mes_no_depende_de_por_dónde_se_corta_la_serie():
    """Con 25 meses, el mes repetido tres veces subía la media de todos y bajaba la previsión de los demás."""
    año = [100.0] * 11 + [700.0]
    for n in (24, 25, 30, 36):
        xs, ms = (año * 3)[:n], _months(n)
        k = 2 if n < 36 else 3
        assert round(trends._estacional(xs, ms, "2030-02"), 2) == round(150 * (1 + (100 / 150 - 1) * (3 if n >= 26 else k) / ((3 if n >= 26 else k) + 1)), 2)


def test_un_gasto_que_va_y_viene_no_es_un_mes_raro():
    t = _prev([0.0, 0.0, 300.0] * 6)  # trimestral
    assert t.odd is None
    assert _prev([20.0] * 10 + [300.0, 20.0]).odd == ("2024-11", 280.0)


def test_el_pico_que_se_anuncia_se_prevé():
    """De septiembre de 2024 a octubre de 2026, con las compras al triple cada diciembre: se probaban solo los 6 últimos meses, sin
    ningún diciembre, y ganaba la media de 3."""
    meses = _months(34, 2024)[8:]
    xs = [(420.0 if m.endswith("-12") else 140.0) + (i * 37 % 23) - 11 for i, m in enumerate(meses)]
    t = trends.analyze("Compras", xs, meses, ["2026-11", "2026-12"])
    assert [c for c, _ in t.peaks] == [12] and t.model == "patrón del año" and t.forecast[1][1] > 280


def test_un_gasto_que_vuelve_dice_cuántos_meses_estuvo_parado_y_uno_nuevo_no_es_irregular():
    t = trends.analyze("Viajes", [50.0] * 8 + [0.0] * 18 + [40.0] * 6, _months(32), AHEAD)
    assert trends.describe(t).startswith("vuelve a haber gasto después de 18 meses sin él")
    nuevo = trends.analyze("Curso", [0.0] * 21 + [25.0] * 4, _months(25), AHEAD)
    lectura = " ".join(trends.frases(nuevo, [nuevo])["Lo que está cambiando"])
    assert "gasto nuevo" in lectura and "irregular" not in lectura
    suelto = trends.analyze("Efectivo", [300.0, 100.0] * 6 + [0.0, 0.0, 0.0, 0.0, 0.0, 200.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0], _months(24), AHEAD)
    suelto.error = 5.02  # decía «el error habitual es del 502 %»
    assert "tan irregular que no se puede prever" in trends.frases(suelto, [suelto])["Lo que está cambiando"][0]


def test_sin_periodo_anterior_se_dice_lo_que_pasa():
    def dice(xs):
        return trends.describe(_prev(xs)).replace("\u00a0", " ")

    assert dice([0.0] * 12 + [90.0] * 12) == "gasto nuevo, sin periodo anterior con el que comparar"
    assert dice([90.0] * 12 + [0.0] * 12 + [90.0] * 12) == "vuelve a haber gasto después de 12 meses sin él"
    assert dice([90.0] + [0.0] * 24) == "sin gasto en los últimos 24 meses"
    assert not trends.cambian([_prev([90.0] + [0.0] * 24)])
    # solo devoluciones: ni es un gasto nuevo ni sube, y no hay nada donde mirar
    devuelto = _prev([0.0, 600.0, 0.0, 0.0, -200.0, 0.0, 0.0, 0.0, 0.0])
    assert trends.describe(devuelto).startswith("sin gasto en los últimos 3 meses") and not trends.cambian([devuelto])
    devuelto.core = 0.2
    assert trends.frases(devuelto, [devuelto])["Dónde mirar"] == ["Todo tu gasto va a comercios a los que vuelves casi todos los meses."]
    assert "%" not in dice([100.0] * 6 + [-50.0] * 3)  # «baja un 150 %»


def test_la_frase_del_ahorro_la_escribe_la_app():
    meses = _months(14)

    def frase(ahorrado, invertido, cuenta, n=14):
        return trends.frase_ahorro({"months": meses[-n:], "completo": "2025-02", "ahorrado": ahorrado, "invertido": invertido, "cuenta": cuenta}).replace("\u00a0", " ")

    sube = [500.0 * i for i in range(1, 15)]  # 500 € al mes: 7.000 en total y 6.000 en los 12 últimos
    hasta = "Hasta febrero de 2025, último mes completo, "
    assert frase(sube, [0.0] * 14, sube) == hasta + "has ahorrado 7.000 € desde enero de 2024; en los últimos 12 meses, 6.000 € ahorrados."
    assert frase(sube, [1000.0] + [8000.0] * 13, [-1000.0] * 14) == hasta + (
        "has ahorrado 7.000 € desde enero de 2024; en los últimos 12 meses, 6.000 € ahorrados. En ese tiempo has aportado 8.000 € a inversión; "
        "en los últimos 12 meses, 0 € aportados. Entre inversión y ahorro aparte has apartado 1.000 € más de lo que has ahorrado.")
    baja = [100.0, 900.0] + [900.0 - 100 * i for i in range(1, 13)]
    assert frase(baja, [500.0] * 13 + [-200.0], baja) == hasta + (
        "has gastado 300 € más de lo que has ingresado desde enero de 2024; en los últimos 12 meses, 1.200 € gastados de más. "
        "En ese tiempo has sacado de inversión 200 € más de lo que has aportado; en los últimos 12 meses, 700 € sacados.")
    # menos de un año: no se compara
    assert frase([10.0, 20.0], [0.0, 0.0], [10.0, 20.0], n=2) == hasta + "has ahorrado 20 € desde enero de 2025."


def test_la_frase_del_ahorro_no_cuenta_el_mes_a_medias():
    """El mes en curso, sin la nómina, hundía lo ahorrado en el último año."""
    track = {"months": _months(14), "completo": "2025-01", "ahorrado": [500.0 * i for i in range(1, 14)] + [2000.0], "invertido": [0.0] * 13 + [900.0],
             "cuenta": [500.0 * i for i in range(1, 14)] + [-1.0]}
    assert trends.frase_ahorro(track).replace("\u00a0", " ") == (
        "Hasta enero de 2025, último mes completo, has ahorrado 6.500 € desde enero de 2024; en los últimos 12 meses, 6.000 € ahorrados.")
    assert trends.frase_ahorro({**track, "months": ["2025-02"]}) == ""
