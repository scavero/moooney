"""Solvencia estimada (analytics/score.py). Todo sintético: movimientos inventados en tmp_path y la demo."""

from pathlib import Path

import jinja2
import pytest

from moooney.analytics import periods, score
from moooney.analytics.insights import _eur
from moooney.analytics.metrics import MonthSummary
from moooney.db import repo
from moooney.demo import build_demo

AS_OF, FIRST = "2026-09-15", "2026-01-01"
MESES8 = [f"2026-{m:02d}" for m in range(1, 9)]
CUENTA = "****1234"


def _perfil(meses=MESES8, ingreso=2000.0, fijo=600.0, variable=800.0, nomina=True):
    """Filas (fecha, clave, importe, flujo, categoría, subcategoría) de un perfil mensual constante."""
    filas = []
    for m in meses:
        filas.append((f"{m}-01", "NOMINA EMPRESA X" if nomina else "INGRESO CLIENTE X", ingreso, "income",
                      "Ingresos", "nomina" if nomina else "otros ingresos"))
        filas.append((f"{m}-03", "ALQUILER", -fijo, "expense", "Vivienda", "alquiler"))
        filas.append((f"{m}-15", "SUPER", -variable, "expense", "Alimentacion", "supermercado"))
    return filas


def _carga(tmp_path, filas, *, saldo_ini=9800.0, cuenta=CUENTA, con_saldo=True, invertir_dia=None, nombre="x.db"):
    """Inserta las filas con saldo acumulado en orden de fecha. `invertir_dia` inserta al revés las de ese día
    (como exporta el Santander). ALQUILER queda como recurrente activo: es el gasto fijo."""
    conn = repo.connect(tmp_path / nombre)
    filas = sorted(filas, key=lambda f: f[0])
    saldo, con = saldo_ini, []
    for f in filas:
        saldo = round(saldo + f[2], 2)
        con.append((*f, saldo if con_saldo else None))
    if invertir_dia:
        dia = [f for f in con if f[0] == invertir_dia]
        con = [f for f in con if f[0] != invertir_dia] + dia[::-1]
    _inserta(conn, con, cuenta)
    with conn:
        conn.execute("INSERT INTO recurring (key, flow_type, period_days, period_label, n, amount_avg, amount_last,"
                     " amount_cv, first_seen, last_seen, next_expected) VALUES ('ALQUILER', 'expense', 30, 'mensual',"
                     " 8, -600, -600, 0, '2026-01-03', '2026-08-03', '2026-09-03')")
    return conn


def _inserta(conn, filas, cuenta):
    base = conn.execute("SELECT COUNT(*) AS n FROM transactions").fetchone()["n"]
    with conn:
        for i, (d, k, amt, flow, cat, sub, bal) in enumerate(filas):
            conn.execute("INSERT INTO transactions (fingerprint, date, concept, concept_clean, amount, balance, account,"
                         " created_at, flow_type, category, subcategory) VALUES (?, ?, ?, ?, ?, ?, ?, 't', ?, ?, ?)",
                         (f"f{base + i}", d, k, k, amt, bal, cuenta, flow, cat, sub))


def _ms(n=8, income=2000.0, expenses=1400.0, fixed=600.0):
    return [MonthSummary(month=m, income=income, expenses=expenses, fixed_expenses=fixed) for m in MESES8[:n]]


def _pura(ms, balance, **kw):
    nom = {h.month: h.income for h in ms}
    return score.score_from(ms, balance, set(), set(), nom, balance is not None, **kw)


@pytest.fixture(scope="module")
def demo(tmp_path_factory):
    t = tmp_path_factory.mktemp("demo")
    build_demo(t, source_config=Path("config").resolve(), months=14)
    conn = repo.connect(t / "moooney.db")
    yield conn, periods.as_of_date(conn), periods.first_date(conn)
    conn.close()


# 1
def test_curva_extremos_nodos_y_monotonia():
    c = score.CURVAS["ahorro"]
    assert score._curve(-1, c) == 0 and score._curve(5, c) == 100
    assert score._curve(0.10, c) == 60 and score._curve(0.15, c) == pytest.approx(75)
    xs = [i / 100 for i in range(-10, 40)]
    ps = [score._curve(x, c) for x in xs]
    assert ps == sorted(ps)
    e = score.CURVAS["estabilidad"]
    assert score._curve(0, e) == 100 and score._curve(1, e) == 0 and score._curve(0.2, e) == pytest.approx(75)


# 2
def test_sin_meses_suficientes_o_con_demasiado_faltante_no_hay_nota(tmp_path):
    assert _pura(_ms(2), 9800) is None
    conn = _carga(tmp_path, _perfil(MESES8[-2:]))
    assert score.score(conn, AS_OF, "2026-07-01") is None
    assert "Faltan datos" in score.faltan(conn, AS_OF, "2026-07-01")[0]
    # sin saldo (25) y sin fijos (10): faltan 35 > 30
    assert _pura(_ms(fixed=0), None) is None


# 3
def test_mes_en_curso_y_mes_con_hueco_no_alteran_la_nota(tmp_path):
    base = score.score(_carga(tmp_path, _perfil()), AS_OF, FIRST)
    # mes en curso a medias: un cargo y su reintegro el mismo día, el saldo no cambia
    extra = [("2026-09-10", "COMPRA GRANDE", -900.0, "expense", "Otros", "otros"),
             ("2026-09-10", "DEVOLUCION GRANDE", 900.0, "expense", "Otros", "otros")]
    otra = score.score(_carga(tmp_path, _perfil() + extra, nombre="y.db"), AS_OF, FIRST)
    assert otra.total == base.total and otra.months == base.months
    # mayo sin exportar: no entra como un mes de ceros
    hueco = score.score(_carga(tmp_path, _perfil([m for m in MESES8 if m != "2026-05"]), nombre="z.db"), AS_OF, FIRST)
    assert "2026-05" not in hueco.months
    pts = {f.key: f.points for f in hueco.factors}
    assert pts["ahorro"] == 100 and pts["estabilidad"] == 100 and pts["rojos"] == 100


# 4
def test_perfil_ideal_solida_y_deficit_fragil(tmp_path):
    s = score.score(_carga(tmp_path, _perfil()), AS_OF, FIRST)
    assert s.total >= 80 and s.band == "Sólida" and s.cap_reason is None
    d = score.score(_carga(tmp_path, _perfil(ingreso=1000, variable=700, nomina=False), con_saldo=False,
                           nombre="d.db"), AS_OF, FIRST)
    assert d.total < 45


# 5
def test_cuenta_de_tarjeta_no_cuenta_para_colchon_ni_descubiertos(tmp_path):
    conn = _carga(tmp_path, _perfil())
    antes = score.score(conn, AS_OF, FIRST)
    _inserta(conn, [("2026-04-10", "LIQ TARJETA", -1.0, "transfer_internal", "Otros", "otros", -5000.0),
                    ("2026-08-30", "LIQ TARJETA", -1.0, "transfer_internal", "Otros", "otros", 50000.0)],
             "tarjeta ****1111")
    despues = score.score(conn, AS_OF, FIRST)
    assert despues.factors[1].value == antes.factors[1].value
    assert despues.factors[3].points == antes.factors[3].points and despues.cap_reason is None


# 6
def test_sin_saldo_colchon_none_y_confianza_menor(tmp_path):
    con = score.score(_carga(tmp_path, _perfil()), AS_OF, FIRST)
    sin = score.score(_carga(tmp_path, _perfil(), con_saldo=False, nombre="s.db"), AS_OF, FIRST)
    col = sin.factors[1]
    assert col.points is None and "no exporta saldo" in col.detail
    assert score.NIVELES.index(sin.confidence) == score.NIVELES.index(con.confidence) - 1
    assert "no comprobados" in sin.factors[3].detail and sin.factors[3].points == 100
    assert sin.total == 100  # el resto de factores al máximo, con los pesos repartidos


# 7
def test_negativo_intradia_cubierto_no_cuenta_y_cierre_negativo_topa(tmp_path):
    base = score.score(_carga(tmp_path, _perfil()), AS_OF, FIRST)
    cubierto = [("2026-06-20", "TRASPASO SALIDA", -20000.0, "transfer_internal", "Otros", "otros"),
                ("2026-06-20", "TRASPASO ENTRADA", 20000.0, "transfer_internal", "Otros", "otros")]
    s = score.score(_carga(tmp_path, _perfil() + cubierto, invertir_dia="2026-06-20", nombre="c.db"), AS_OF, FIRST)
    assert s.total == base.total and s.cap_reason is None
    rojo = [("2026-07-20", "TRASPASO SALIDA", -20000.0, "transfer_internal", "Otros", "otros"),
            ("2026-07-21", "TRASPASO ENTRADA", 20000.0, "transfer_internal", "Otros", "otros")]
    r = score.score(_carga(tmp_path, _perfil() + rojo, nombre="r.db"), AS_OF, FIRST)
    assert r.factors[3].points == 75
    assert r.total == 59 and "****1234" in r.cap_reason and "20 de julio de 2026" in r.cap_reason
    assert any("se levanta el 31 de enero de 2027" in t for t, _ in r.tips)


# 8
@pytest.mark.parametrize(("concepto", "puntos"), [("COMISION DESCUBIERTO", 75), ("COMISION MANTENIMIENTO", 100)])
def test_comision_de_penalizacion(tmp_path, concepto, puntos):
    fila = [("2026-04-10", concepto, -30.0, "expense", "Comisiones bancarias", "comisiones")]
    s = score.score(_carga(tmp_path, _perfil() + fila), AS_OF, FIRST)
    assert s.factors[3].points == puntos
    assert (s.cap_reason is not None) == (puntos == 75)


# 9
def test_tope_del_colchon_al_numero():
    s = _pura(_ms(), 700.0)  # medio mes de gasto
    assert s.raw_total >= 65 and s.total == 64 and s.band == "Ajustada" and "menos de un mes" in s.cap_reason


# 10
def test_bizum_no_altera_estabilidad_y_sin_nomina_no_hay_maximo(tmp_path):
    sin_nom = score.score(_carga(tmp_path, _perfil(nomina=False)), AS_OF, FIRST)
    bizums = [(f"{m}-20", "BIZUM DE X", 15.0 * (i % 3) + 5, "income", "Transferencias", "bizum recibido")
              for i, m in enumerate(MESES8)]
    con_biz = score.score(_carga(tmp_path, _perfil(nomina=False) + bizums, nombre="b.db"), AS_OF, FIRST)
    assert con_biz.factors[2].value == sin_nom.factors[2].value == 0
    assert sin_nom.factors[2].points == 100
    con_nom = score.score(_carga(tmp_path, _perfil(), nombre="n.db"), AS_OF, FIRST)
    assert score.NIVELES.index(sin_nom.confidence) < score.NIVELES.index(con_nom.confidence)
    assert "sin nómina detectada" in sin_nom.confidence_reasons


def test_una_paga_extra_no_hace_inestable_un_sueldo_y_un_mes_flojo_si(tmp_path):
    """14 pagas daban «tus ingresos varían un 28 %». Lo que cuenta es cuánto bajan; si suben y bajan por igual, el coeficiente de siempre."""
    fijo = score.score(_carga(tmp_path, _perfil()), AS_OF, FIRST)
    extra = [("2026-06-20", "PAGA EXTRA EMPRESA X", 2000.0, "income", "Ingresos", "nomina")]
    con = score.score(_carga(tmp_path, _perfil() + extra, nombre="e.db"), AS_OF, FIRST)
    assert con.factors[2].points == fijo.factors[2].points == 100 and "no bajan ningún mes" in con.factors[2].detail
    ms = [MonthSummary(month=m, income=x, expenses=1000.0, fixed_expenses=300.0) for m, x in zip(MESES8, [1600.0, 2400.0] * 4, strict=True)]
    assert _pura(ms, 9000.0).factors[2].value == pytest.approx(0.2)
    flojo = [MonthSummary(month=m, income=1000.0 if m == "2026-05" else 2000.0, expenses=1000.0, fixed_expenses=300.0) for m in MESES8]
    f = _pura(flojo, 9000.0).factors[2]
    assert 0 < f.points < 100 and "bajan de lo normal en 1 de 8 meses" in f.detail


# 11
def test_sin_datos_del_futuro_e_historico(tmp_path):
    conn = _carga(tmp_path, _perfil())
    antes = score.score(conn, "2026-08-31", FIRST)
    _inserta(conn, [("2026-09-02", "GASTO ENORME", -9000.0, "expense", "Otros", "otros", 3000.0),
                    ("2026-09-03", "COMISION DESCUBIERTO", -30.0, "expense", "Comisiones bancarias", "c", -50.0)],
             CUENTA)
    assert score.score(conn, "2026-08-31", FIRST) == antes
    h = score.history(conn, AS_OF, FIRST)
    assert 0 < len(h) <= 12 and all(t is not None for _, t, _ in h)
    assert h[-1][1] == score.score(conn, "2026-08-31", FIRST).total and h[-1][0] == "2026-08"


# 12
def test_consejos_orden_maximo_y_cifras_que_cuadran():
    ms = [MonthSummary(month=m, income=2000.0, expenses=1760.0, fixed_expenses=1100.0) for m in MESES8]
    s = _pura(ms, 880.0)  # 12 % de ahorro, medio mes de colchón, fijos al 55 %
    assert 1 <= len(s.tips) <= 3
    assert s.tips[0][0].startswith("Te faltan")  # el del tope va primero
    y = 1 * 1760.0 - 880.0
    p = _pura(ms, 880.0 + y).total - s.total
    assert s.tips[0][0].startswith(f"Te faltan ~{_eur(y)}") and f"~{p} puntos" in s.tips[0][0]
    ahorro = next(t for t, _ in s.tips if t.startswith("Ahorrar"))
    x = 0.20 * 2000.0 - (2000.0 - 1760.0)
    assert f"~{_eur(x)}/mes" in ahorro and "del 12\u00a0% al 20\u00a0%" in ahorro
    raw = _pura(ms, 880.0, objetivo={"ahorro": 0.20}).raw_total - s.raw_total
    assert f"~{raw} puntos" in ahorro  # con el tope del colchón la nota no se mueve hasta levantarlo
    # sin tope: ordenados por puntos perdidos
    s2 = _pura(ms, 20000.0)
    perd = {f.key: f.weight * (100 - f.points) for f in s2.factors}
    claves = ["ahorro" if t.startswith("Ahorrar") else "carga_fija" if t.startswith("Tus fijos") else "?"
              for t, _ in s2.tips]
    assert claves == sorted(claves, key=lambda k: -perd[k])


# 13
def test_determinista_y_sin_modelos(demo):
    conn, as_of, first = demo
    n = conn.execute("SELECT COUNT(*) AS n FROM llm_calls").fetchone()["n"]
    assert score.score(conn, as_of, first) == score.score(conn, as_of, first)
    assert conn.execute("SELECT COUNT(*) AS n FROM llm_calls").fetchone()["n"] == n


# 14
def test_nota_de_la_demo(demo):
    conn, as_of, first = demo
    assert as_of == "2026-10-10"
    s = score.score(conn, as_of, first)
    assert (s.raw_total, s.total, s.band, s.confidence) == (76, 76, "Estable", "alta")
    assert s.cap_reason is None and s.delta == 1


# 15 (sin cablear app.py: se renderiza el parcial con los filtros de la app)
def test_parcial_se_renderiza(demo):
    from moooney.web import app as webapp

    conn, as_of, first = demo
    env = jinja2.Environment(loader=jinja2.FileSystemLoader(Path(webapp.__file__).parent / "templates"),
                             autoescape=True)
    env.filters.update(eur=webapp.eur, pct=webapp.pct, mes=webapp.mes, fecha=webapp.fecha)
    tpl = env.get_template("partials/solvency.html")
    html = tpl.render(solv=score.score(conn, as_of, first), solv_hist=score.history(conn, as_of, first))
    assert 'id="solvencia"' in html and "Estimación propia de moooney" in html and "/100" in html
    assert "Estable" in html and "Cómo se calcula" in html and "--h: 75%" in html
    assert "850" not in html and "FICO" not in html
    vacio = tpl.render(solv=None, solv_hist=[], solv_faltan=["Faltan datos: hacen falta al menos 3 meses"])
    assert "Faltan datos" in vacio and "Estimación propia de moooney" in vacio


# --- Casos difíciles: un test por fallo ---

def test_r1_tope_que_no_limita_no_se_anuncia():
    deficit = [MonthSummary(month=m, income=1000.0, expenses=1300.0, fixed_expenses=600.0) for m in MESES8]
    s = _pura(deficit, 100.0, incidents=[("2026-08-10", CUENTA)])
    assert s.raw_total < 59 and s.cap_reason is None and s.total == s.raw_total
    s2 = score.score_from(deficit, 100.0, {"2026-08"}, set(), {h.month: 1000.0 for h in deficit}, True)
    assert s2.cap_reason is None


def test_r2_ahorro_muy_negativo_apunta_a_un_nodo_que_suma():
    deficit = [MonthSummary(month=m, income=1000.0, expenses=1300.0, fixed_expenses=300.0) for m in MESES8]
    s = _pura(deficit, 50000.0)
    assert s.cap_reason is None
    assert not any("~0 puntos" in t or "se levante el tope" in t for t, _ in s.tips)
    ahorro = next(t for t, _ in s.tips if t.startswith("Ahorrar"))
    assert "al 0\u00a0%" in ahorro and "te subiría" in ahorro


def test_r3_consejo_de_colchon_con_tope_de_incidencia():
    ms = _ms()
    s = score.score_from(ms, 2800.0, {"2026-08"}, set(), {h.month: h.income for h in ms}, True,
                         incidents=[("2026-08-10", CUENTA)])
    assert s.total == 59 and s.raw_total > 59
    col = next(t for t, _ in s.tips if t.startswith("Te faltan"))
    assert "en cuanto se levante el tope" in col and "~0 puntos" not in col


def test_r4_la_barra_del_mes_incluye_ese_mes_y_sus_incidencias(tmp_path):
    rojo = [("2026-07-20", "TRASPASO SALIDA", -20000.0, "transfer_internal", "Otros", "otros"),
            ("2026-07-21", "TRASPASO ENTRADA", 20000.0, "transfer_internal", "Otros", "otros")]
    conn = _carga(tmp_path, _perfil() + rojo)
    assert score.score(conn, "2026-07-31", FIRST).months[-1] == "2026-07"
    h = {m: t for m, t, _ in score.history(conn, AS_OF, FIRST)}
    assert h["2026-07"] == 59 and h["2026-06"] == 100


def test_r5_ventana_de_incidencias_en_calendario():
    meses = ["2026-01", "2026-02", "2026-03", "2026-04", "2026-08"]  # mayo-julio sin exportar
    ms = [MonthSummary(month=m, income=2000.0, expenses=1400.0, fixed_expenses=600.0) for m in meses]
    s = _pura(ms, 20000.0, incidents=[("2026-02-10", CUENTA)], ancla="2026-08")
    assert s.cap_reason is None  # febrero queda fuera de marzo-agosto aunque esté entre los 6 últimos de ms
    # la fecha prometida cuadra con la ventana: el 31 de enero de 2027 el ancla pasa a enero y el tope cae
    ms2 = [MonthSummary(month=m, income=2000.0, expenses=1400.0, fixed_expenses=600.0)
           for m in ["2026-07", "2026-08", "2026-09", "2026-10", "2026-11", "2026-12", "2027-01"]]
    inc = [("2026-07-20", CUENTA)]
    antes = _pura(ms2[:-1], 20000.0, incidents=inc, ancla="2026-12")
    assert antes.cap_reason and any("se levanta el 31 de enero de 2027" in t for t, _ in antes.tips)
    assert _pura(ms2, 20000.0, incidents=inc, ancla="2027-01").cap_reason is None


def test_r6_hueco_mirado_solo_hasta_as_of(tmp_path):
    conn = _carga(tmp_path, _perfil(MESES8[:4]))
    _inserta(conn, [("2026-01-20", "TRASPASO", -1.0, "transfer_internal", "Otros", "otros", 500.0)], "****5678")
    antes = score.score(conn, "2026-04-30", FIRST)
    _inserta(conn, [("2026-06-20", "TRASPASO", -1.0, "transfer_internal", "Otros", "otros", 499.0)], "****5678")
    assert score.score(conn, "2026-04-30", FIRST) == antes and len(antes.months) == 4


def test_r7_mes_sin_nomina_pero_con_ingresos_no_es_mes_sin_ingresos():
    ms = _ms()
    nom = {h.month: 2000.0 for h in ms[:5]}  # 3 meses cobrados por otra vía
    s = score.score_from(ms, 20000.0, set(), set(), nom, True)
    assert "no entró nada" not in s.factors[2].detail
    ms[2] = MonthSummary(month=ms[2].month, income=0.0, expenses=1400.0, fixed_expenses=600.0)
    s0 = score.score_from(ms, 20000.0, set(), set(), {h.month: h.income for h in ms}, True)
    assert "no entró nada" in s0.factors[2].detail and s0.factors[2].points <= 50


def test_r8_colchon_sin_gasto_reciente():
    ms = _ms()
    for i in (5, 6, 7):
        ms[i] = MonthSummary(month=ms[i].month, income=2000.0, expenses=0.0, fixed_expenses=0.0)
    s = _pura(ms, 1750.0)  # gasto medio de la ventana: 5 × 1400 / 8 = 875
    assert s.factors[1].value == pytest.approx(2.0) and "99" not in s.factors[1].detail
    cero = [MonthSummary(month=m, income=2000.0, expenses=0.0) for m in MESES8]
    col = score._factores(cero, 1000.0, set(), set(), None, True, None, {})[0][1]
    assert col.points is None and "No hay gastos" in col.detail


# --- Deuda: solo puntúa si el usuario declara que se ve entera ---

def _con_deuda(cuota=700.0, liquidacion=800.0):
    filas = _perfil(ingreso=3000.0)
    for m in MESES8:
        filas.append((f"{m}-05", "PRESTAMO X", -cuota, "expense", "Vivienda", "hipoteca y prestamo"))
        # cubierta: las compras ya cuentan por su cuenta, pero la liquidación sigue midiendo el uso
        filas.append((f"{m}-06", "LIQUIDACION X", -liquidacion, "card_settlement_covered", "Tarjeta de credito", "l"))
    return filas


def test_deuda_no_puntua_sin_declararla(tmp_path, monkeypatch):
    monkeypatch.delenv("MOOONEY_DEBTS_COMPLETE", raising=False)
    monkeypatch.setenv("MOOONEY_CARD_LIMIT", "2000")
    s = score.score(_carga(tmp_path, _con_deuda()), AS_OF, FIRST)
    assert [f.key for f in s.factors] == list(score.PESOS) and s.debt_note


@pytest.mark.parametrize(("limite", "puntos"), [
    ("2000", 0.6 * 100 * (0.5 - 700 / 3000) / 0.3 + 0.4 * 80 * (1 - 0.1 / 0.7)),  # uso: 40 %
    ("", 100 * (0.5 - 700 / 3000) / 0.3), ("ocho mil", 100 * (0.5 - 700 / 3000) / 0.3)])
def test_deuda_declarada_puntua(tmp_path, monkeypatch, limite, puntos):
    monkeypatch.setenv("MOOONEY_DEBTS_COMPLETE", "1")
    monkeypatch.setenv("MOOONEY_CARD_LIMIT", limite)
    s = score.score(_carga(tmp_path, _con_deuda()), AS_OF, FIRST)
    f = s.factors[-1]
    assert f.key == "deuda" and f.points == pytest.approx(puntos) and s.debt_note is None
    assert ("40\u00a0% de su límite" in f.detail) == (limite == "2000")
    assert sum(x.weight for x in s.factors) == 100 == sum(score.PESOS.values())


def test_deuda_sin_liquidaciones_no_regala_el_uso_y_se_pinta(demo, tmp_path, monkeypatch):
    from moooney.web import app as webapp

    monkeypatch.setenv("MOOONEY_DEBTS_COMPLETE", "1")
    monkeypatch.setenv("MOOONEY_CARD_LIMIT", "2000")
    sin = score.score(_carga(tmp_path, _perfil()), AS_OF, FIRST).factors[-1]
    assert sin.points == 100 and "su uso no se mide" in sin.detail  # solo por no tener cuotas
    conn, as_of, first = demo
    env = jinja2.Environment(loader=jinja2.FileSystemLoader(Path(webapp.__file__).parent / "templates"),
                             autoescape=True)
    env.filters.update(eur=webapp.eur, mes=webapp.mes)
    s = score.score(conn, as_of, first)
    html = env.get_template("partials/solvency.html").render(solv=s, solv_hist=[])
    for f in s.factors:  # los pesos de «Cómo se calcula» son los del código
        assert f"{f.label} ({f.weight} %)" in html
    assert "Las deudas no puntúan" not in html


def test_consejo_de_ahorro_promete_lo_mismo_con_deuda():
    ms = _ms(expenses=1760.0)
    d = score.Deuda({h.month: 800.0 for h in ms}, {}, None)
    s = _pura(ms, 20000.0, deuda=d)
    gana = _pura(ms, 20000.0, deuda=d, objetivo={"ahorro": 0.20}).total - s.total
    assert any(t.startswith("Ahorrar") and f"~{gana} puntos" in t for t, _ in s.tips)
