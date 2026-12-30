"""Los Bizum según su nota. Todo inventado."""

from pathlib import Path

import pytest
import yaml

from moooney.analytics import forecast, recurring
from moooney.analytics.metrics import category_breakdown, monthly_summary
from moooney.analytics.period_summary import period_summary
from moooney.analytics.periods import parse_period
from moooney.categorize.keys import backfill_clean_keys
from moooney.categorize.normalize import TEMAS_BIZUM, clean_concept, nota_bizum
from moooney.categorize.rules import load_rules, match_rules
from moooney.categorize.taxonomy import load_taxonomy
from moooney.db import repo
from moooney.web import service
from moooney.web.graficos import flujo
from moooney.web.queries import income_sources, transactions_totals
from tests.conftest import make_settings

REPO_CONFIG = Path(__file__).resolve().parent.parent / "config"
RECIBIDO, ENVIADO = "BIZUM RECIBIDO", "BIZUM ENVIADO"


def recibido(nota):
    return clean_concept(f"BIZUM DE Persona Inventada CONCEPTO {nota}").removeprefix(RECIBIDO).strip()


def enviado(nota):
    return clean_concept(f"BIZUM A FAVOR DE Persona Inventada CONCEPTO: {nota}").removeprefix(ENVIADO).strip()


# ---------- vocabulario ----------


@pytest.mark.parametrize(("nota", "tema"), [
    ("cena", "RESTAURANTES"), ("Cenita del sábado!!", "RESTAURANTES"), ("CENAAAA", "RESTAURANTES"), ("Cerves", "RESTAURANTES"), ("cañas", "RESTAURANTES"),
    ("café", "RESTAURANTES"), ("xantar", "RESTAURANTES"), ("dinner", "RESTAURANTES"), ("cena Luz", "RESTAURANTES"), ("uber eats", "RESTAURANTES"), ("cena trabajo", "RESTAURANTES"),
    ("gasofa", "GASOLINA"), ("gasolina y peajes", "GASOLINA"), ("taxi", "TRANSPORTE"), ("spoty", "SUSCRIPCION"), ("Netflix octubre", "SUSCRIPCION"),
    ("regalo cumple", "REGALO"), ("agasallo", "REGALO"), ("cena del viaje", "VIAJE"), ("hotel", "VIAJE"), ("pádel", "DEPORTE"), ("entradas concierto", "OCIO"),
    ("compra semanal", "SUPERMERCADO"), ("luz y agua", "HOGAR"), ("luz octubre", "HOGAR"), ("dentista", "SALUD"),
])
def test_de_que_va_por_la_nota(nota, tema):
    assert recibido(nota) == enviado(nota) == tema


@pytest.mark.parametrize("nota", [
    "", "SIN CONCEPTO", "gracias", "casa", "gas", "coche", "mes", "luz", "para Luz", "super", "super bien", "sucena", "supercena", "cenador", "punta cana", "cumple",
    "El Corte Inglés", "Disneyland París", "comida para el gato", "entrada piso", "barco", "busto", "cena y gasolina", "alquiler coche"])
def test_lo_que_no_esta_claro_va_sin_tema(nota):
    assert recibido(nota) == enviado(nota) == ""


@pytest.mark.parametrize(("nota", "tema"), [
    ("clases", "CLASES"), ("clase martes", "CLASES"), ("2 clases de mates", "CLASES"), ("Wallapop", "VENTA"), ("venta bici", "VENTA"), ("trabajo octubre", "TRABAJO"),
    # puede ser algo compartido: no se cuenta como ingreso
    ("clases pádel", ""), ("regalo clase", "REGALO"), ("lotería trabajo", ""), ("devolución clases", ""), ("venta entradas", ""), ("excursión de clase", ""),
    ("feliz cumple, tu regalo", ""), ("alquiler", "")])
def test_lo_que_ganas(nota, tema):
    assert recibido(nota) == tema


def test_lo_que_pagas_tu():
    assert enviado("clases de inglés") == "CLASES" and enviado("alquiler octubre") == enviado("alquiler") == "ALQUILER"
    assert enviado("wallapop") == enviado("trabajo") == ""


def test_la_nota_y_los_nombres_no_entran_en_la_clave():
    assert clean_concept("BIZUM DE Cena Regalo Hotel") == RECIBIDO  # se apellide como se apellide
    assert clean_concept("BIZUM RECIBIDO DE Persona Inventada: cena") == RECIBIDO  # no se sabe dónde acaba el nombre
    assert clean_concept("BIZUM RECIBIDO: CENA CON PERSONA INVENTADA") == "BIZUM RECIBIDO RESTAURANTES"
    assert clean_concept("COMPRA BIZUM PIZZERIA EL HORNO CONCEPTO: CENA") == "BIZUM ENVIADO PIZZERIA EL HORNO"
    assert clean_concept("DEVOLUCION DE BIZUM A FAVOR DE Persona Inventada CONCEPTO CENA") == "DEVOLUCION BIZUM ENVIADO RESTAURANTES"
    assert nota_bizum("BIZUM DE Persona Inventada CONCEPTO: Clase, (Pepín)") == "CLASE PEPIN"
    assert nota_bizum("TRANSFERENCIA DE Persona Inventada CONCEPTO CENA") == nota_bizum("BIZUM DE Persona Inventada CONCEPTO SIN CONCEPTO") == ""


# ---------- reglas ----------


def test_cada_tema_tiene_su_regla_en_todos_los_paises():
    tax = load_taxonomy(REPO_CONFIG / "categories.yaml")
    for codigo in ("ES", "PT", None):
        reglas = load_rules(REPO_CONFIG / "rules.yaml", tax, codigo)
        for tema in TEMAS_BIZUM:
            for clave in (f"{RECIBIDO} {tema}", f"{ENVIADO} {tema}"):
                m = match_rules(clave, reglas)
                assert m.flow_type == ("income" if clave.startswith(RECIBIDO) and tema in ("CLASES", "VENTA", "TRABAJO") else "expense")
        assert match_rules(RECIBIDO, reglas).flow_type == "expense"


VIEJAS = """rules:
  - {pattern: '^BIZUM ENVIADO', category: Transferencias, subcategory: bizum enviado, flow_type: expense}
  - {pattern: '^BIZUM RECIBIDO', category: Transferencias, subcategory: bizum recibido, flow_type: income}
"""


def test_quien_tiene_su_copia_de_las_reglas_recibe_las_nuevas_y_las_suyas_mandan(tmp_path):
    (tmp_path / "rules.yaml").write_text(VIEJAS, encoding="utf-8")
    f = tmp_path / "rules.yaml"
    assert match_rules(f"{RECIBIDO} RESTAURANTES", load_rules(f)).category == "Alimentacion"
    assert match_rules(RECIBIDO, load_rules(f)).flow_type == "expense"
    f.write_text(VIEJAS.replace("Transferencias, subcategory: bizum recibido", "Ingresos, subcategory: otros ingresos"), encoding="utf-8")
    assert match_rules(RECIBIDO, load_rules(f)).category == "Ingresos"  # la cambió en su fichero
    (tmp_path / "rules.web.yaml").write_text("rules:\n  - {pattern: 'BIZUM ENVIADO VIAJE', category: Compras, subcategory: online, flow_type: expense}\n", encoding="utf-8")
    assert match_rules(f"{ENVIADO} VIAJE", load_rules(f)).category == "Compras"


def test_una_categoria_que_la_persona_ha_quitado_no_rompe_las_reglas(tmp_path):
    datos = yaml.safe_load((REPO_CONFIG / "categories.yaml").read_text(encoding="utf-8"))
    del datos["categories"]["Ocio"]
    (tmp_path / "categories.yaml").write_text(yaml.safe_dump(datos), encoding="utf-8")
    (tmp_path / "rules.yaml").write_text("rules: []", encoding="utf-8")
    reglas = load_rules(tmp_path / "rules.yaml", load_taxonomy(tmp_path / "categories.yaml"))
    assert match_rules(f"{RECIBIDO} VIAJE", reglas).category == "Transferencias"


# ---------- una base de 2.7.0 ----------

MOVS = [  # (día, concepto, importe)
    (1, "NOMINA EMPRESA INVENTADA", 1500.0),
    (3, "COMPRA EN RESTAURANTE INVENTADO", -90.0),
    (4, "BIZUM DE Persona Uno CONCEPTO CENA", 30.0),
    (4, "BIZUM DE Persona Dos CONCEPTO cenita", 30.0),
    (5, "BIZUM DE Persona Tres CONCEPTO clases", 40.0),
    (6, "BIZUM DE Persona Cuatro CONCEPTO SIN CONCEPTO", 25.0),
    (7, "BIZUM A FAVOR DE Persona Cinco CONCEPTO: gasolina", -20.0),
    (8, "BIZUM A FAVOR DE Persona Seis CONCEPTO: gracias", -10.0),
]
MESES = ("2026-06", "2026-07", "2026-08", "2026-09")


def mete(conn, movs, *, viejas=False):
    with conn:
        for f, fecha, concepto, importe in movs:
            clave = clean_concept(concepto)
            if viejas and clave.startswith("BIZUM"):
                clave = " ".join(clave.split()[:2])
            conn.execute("INSERT INTO transactions (fingerprint, date, concept, concept_clean, amount, account, import_id, created_at)"
                         " VALUES (?, ?, ?, ?, ?, 'cuenta', (SELECT MAX(id) FROM imports), 't')", (f, fecha, concepto, clave if viejas else None, importe))


@pytest.fixture()
def base(tmp_path):
    """Como la dejaba la 2.7.0: una clave para todos los recibidos, contados como ingreso, y otra para los enviados."""
    settings = make_settings(tmp_path)
    settings.paths.excel_dir.mkdir(exist_ok=True)
    config = tmp_path / "config"
    config.mkdir(exist_ok=True)
    for f in ("categories.yaml", "settings.yaml"):
        (config / f).write_bytes((REPO_CONFIG / f).read_bytes())
    (config / "rules.yaml").write_text(VIEJAS + (REPO_CONFIG / "rules.yaml").read_text(encoding="utf-8").split("rules:\n", 1)[1], encoding="utf-8")
    conn = repo.connect(settings.paths.db_path)
    with conn:
        conn.execute("INSERT INTO imports (id, sha256, filename, imported_at, rows_total, rows_new) VALUES (1, 'x', 'x.xlsx', 't', 1, 1)")
        conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('keys_version', '9:-')")
        conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('pais', 'ES')")
    mete(conn, [(f"{m}-{i}", f"{m}-{d:02d}", c, a) for m in MESES for i, (d, c, a) in enumerate(MOVS)]
          + [("fin", "2026-10-02", "COMPRA EN RESTAURANTE INVENTADO", -5.0)], viejas=True)
    for k, cat, sub, fl, src in [("NOMINA", "Ingresos", "nomina", "income", "rule"), ("RESTAURANTE INVENTADO", "Alimentacion", "restaurantes", "expense", "rule"),
                                 (RECIBIDO, "Transferencias", "bizum recibido", "income", "rule"), (ENVIADO, "Transferencias", "bizum enviado", "expense", "rule")]:
        _pon(conn, k, cat, sub, fl, src)
    yield conn, settings, service.Paths(config)
    conn.close()


def _pon(conn, key, category, subcategory, flow_type, source):
    datos = dict(key=key, category=category, subcategory=subcategory, flow_type=flow_type, confidence=1.0)
    repo.upsert_merchant(conn, **datos, source=source, updated_at="t")
    repo.propagate_to_transactions(conn, **datos)


def cuadre(conn):
    """El ahorro de cada mes, por todos los caminos que lo calculan."""
    out = []
    for m in MESES:
        s = monthly_summary(conn, m)
        p = period_summary(conn, parse_period(m))
        t = transactions_totals(conn, month=m)
        cats = category_breakdown(conn, m)
        assert s.expenses == pytest.approx(sum(c.amount for c in cats)) == pytest.approx(p.totals.expenses) == pytest.approx(t["expenses"])
        assert s.income == pytest.approx(p.totals.income) == pytest.approx(t["income"])
        f = flujo(income_sources(conn, f"{m}-01", f"{m}-31"), [{"nombre": c.category, "importe": c.amount} for c in cats], s.investment)
        assert next(x["cts"] for x in f["sale"] if x["tipo"] == "queda") == round(s.net * 100)
        out.append(round(s.net, 2))
    return out


def cat(conn, huella):
    return tuple(conn.execute("SELECT category, subcategory, flow_type FROM transactions WHERE fingerprint = ?", (huella,)).fetchone())


CENA, CLASE, SIN_NOTA, GASOLINA, GRACIAS = (f"2026-07-{i}" for i in (2, 4, 5, 6, 7))


def test_al_actualizar_el_ahorro_no_cambia_y_cada_bizum_va_a_lo_suyo(base):
    conn, settings, paths = base
    antes = cuadre(conn)
    ingresos = monthly_summary(conn, "2026-07").income
    service.job_categorize(settings, paths, lambda _l: None, no_llm=True)
    assert cuadre(conn) == antes
    assert cat(conn, CENA) == ("Alimentacion", "restaurantes", "expense")
    assert cat(conn, CLASE) == ("Ingresos", "otros ingresos", "income")
    assert cat(conn, SIN_NOTA) == ("Transferencias", "bizum recibido", "expense")
    assert cat(conn, GASOLINA) == ("Transporte", "combustible", "expense")
    assert cat(conn, GRACIAS) == ("Transferencias", "bizum enviado", "expense")
    assert monthly_summary(conn, "2026-07").income == ingresos - 85
    gasto = {c.category: c.amount for c in category_breakdown(conn, "2026-07")}
    assert gasto == {"Alimentacion": 30, "Transporte": 20, "Transferencias": -15}  # lo que devuelven de más, en negativo
    fijas = [tuple(r) for r in conn.execute("SELECT key, category, source FROM merchants ORDER BY key")]
    service.job_categorize(settings, paths, lambda _l: None, no_llm=True)  # repetir no cambia nada
    assert [tuple(r) for r in conn.execute("SELECT key, category, source FROM merchants ORDER BY key")] == fijas


def test_al_actualizar_lo_puesto_a_mano_se_queda_solo_en_los_que_no_tienen_tema(base):
    conn, settings, paths = base
    _pon(conn, RECIBIDO, "Ingresos", "otros ingresos", "income", "user")
    antes = cuadre(conn)
    service.job_categorize(settings, paths, lambda _l: None, no_llm=True, refresh=True)
    assert cat(conn, SIN_NOTA) == ("Ingresos", "otros ingresos", "income")
    assert cat(conn, CENA) == ("Alimentacion", "restaurantes", "expense")
    assert repo.get_merchant(conn, RECIBIDO)["source"] == "user" and repo.get_merchant(conn, f"{RECIBIDO} RESTAURANTES")["source"] == "rule"
    assert cuadre(conn) == antes


def test_la_prevision_sigue_contando_con_lo_que_te_devuelven_cada_mes(base):
    """Transferencias sale en negativo todos los meses: el mes en curso acabará también así."""
    conn, settings, paths = base
    service.refresh_recurring(conn)
    antes = forecast.forecast_month_end(conn, "2026-10-02").net
    service.job_categorize(settings, paths, lambda _l: None, no_llm=True)
    service.refresh_recurring(conn)
    assert forecast.forecast_month_end(conn, "2026-10-02").net == pytest.approx(antes, abs=1)
    al_dia = forecast.variable_al_dia(conn, list(MESES[1:]), set(), set())
    assert al_dia[("cuenta", "Transferencias")] == pytest.approx(-15 / 30.7, abs=0.01)
    # una devolución suelta y grande no se repite
    conn.execute("UPDATE transactions SET amount = -90 WHERE fingerprint LIKE '%-5' AND amount = 25")
    conn.execute("UPDATE transactions SET amount = 900 WHERE fingerprint = '2026-08-5'")
    assert ("cuenta", "Transferencias") not in forecast.variable_al_dia(conn, list(MESES[1:]), set(), set())


def test_unas_cenas_de_cada_semana_no_son_un_recibo(tmp_path):
    conn = repo.connect(tmp_path / "t.db")
    dias = [f"2026-09-{d:02d}" for d in (1, 8, 15, 22, 29)]
    mete(conn, [(f"c{i}", d, "BIZUM A FAVOR DE Persona Uno CONCEPTO cena", -a) for i, (d, a) in enumerate(zip(dias, (12, 30, 18, 45, 22), strict=True))]
          + [(f"s{i}", f"2026-{m:02d}-05", "BIZUM A FAVOR DE Persona Dos CONCEPTO spotify", -3.0) for i, m in enumerate((6, 7, 8, 9))])
    backfill_clean_keys(conn)
    assert [r.key for r in recurring.detect_recurring(conn, "2026-09-30")] == [f"{ENVIADO} SUSCRIPCION"]


def test_volver_a_bizum_recibido_no_lo_saca_de_las_cuentas(base):
    """Transferencias es un traspaso por defecto, pero un Bizum no: contaría en el ahorro de menos."""
    conn, settings, paths = base
    tax = load_taxonomy(REPO_CONFIG / "categories.yaml")
    service.set_merchant_category(conn, tax, RECIBIDO, "Transferencias|bizum recibido", None)
    assert repo.get_merchant(conn, RECIBIDO)["flow_type"] == "expense"
