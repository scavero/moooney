"""Una cifra, un solo valor en toda la app. Todo se recalcula aparte, en céntimos y sin usar el código de moooney, sobre un
libro inventado con lo que más confunde: devoluciones mayores que las compras del mes, meses en negativo, categorías que se
quedan en cero, movimientos sin categoría y un mes sin extracto.

Normas que vigila:
- el gasto es siempre el neto (lo devuelto resta) y las categorías, también las negativas, suman el total;
- los porcentajes son sobre ese total;
- «mes completo» es lo mismo en todas partes;
- el mismo importe se redondea igual en Python y en el navegador (medio euro, hacia arriba);
- ingresos, gastos y ahorro, juntos, cuadran a la vista: con céntimos si son reales y en euros enteros si son previsión o media."""

import html
import json
import random
import re
from calendar import monthrange
from collections import defaultdict

import pytest
from fastapi.testclient import TestClient

from moooney.analytics import budgets, forecast, goals, insights, metrics, periods
from moooney.categorize.taxonomy import con_tildes
from moooney.chat import tools
from moooney.config import load_settings
from moooney.db import repo
from moooney.demo import build_demo
from moooney.dinero import eur as eur_app
from moooney.dinero import redondea
from moooney.report import advice
from moooney.web import queries
from moooney.web.app import create_app
from tests.test_periods import REPO_CONFIG

GASTO = ("expense", "card_settlement")
SIN = "(sin categoría)"


def eur(cent: float) -> str:
    n = int(abs(cent) / 100 + 0.5)
    return f"{'-' if cent < 0 and n else ''}{n:,}".replace(",", ".") + "\u00a0€"


def exacto(cent: int) -> str:
    return f"{cent / 100:,.2f}".translate(str.maketrans(",.", ".,")) + "\u00a0€"


def _cent_de(s):
    """«-1.234,56 €» o «1.234 €» → céntimos."""
    s = re.search(r"-?[\d.]+(?:,\d\d)?(?=\u00a0€)", s)[0].replace(".", "")
    return round(float(s.replace(",", ".")) * 100)


class Libro:
    """Los movimientos y sus cuentas, hechas a mano: [(fecha, céntimos, categoría, flujo, cuenta)]."""

    def __init__(self, movs):
        self.movs = movs
        self.primero, self.ultimo = min(m[0] for m in movs), max(m[0] for m in movs)
        self.crudo = {con_tildes(m[2]): m[2] for m in movs}  # la web enseña los nombres con tildes

    def suma(self, a, b, *flujos, cat=None):
        return sum(c for d, c, k, f, _ in self.movs if a <= d <= b and f in flujos and cat in (None, k))

    def gasto(self, a, b, cat=None):
        return -self.suma(a, b, *GASTO, cat=cat)

    def ingresos(self, a, b):
        return self.suma(a, b, "income")

    def categorias(self, a, b):
        out = defaultdict(int)
        for d, c, k, f, _ in self.movs:
            if a <= d <= b and f in GASTO:
                out[k] -= c
        return {k: v for k, v in out.items() if v}

    def meses(self):
        y, m, out = int(self.primero[:4]), int(self.primero[5:7]), []
        while (mes := f"{y}-{m:02d}") <= self.ultimo[:7]:
            out.append(mes)
            y, m = (y + 1, 1) if m == 12 else (y, m + 1)
        return out

    def completo(self, mes):
        a, b = limites(mes)
        if a < self.primero or b > self.ultimo:
            return False
        for cuenta in {m[4] for m in self.movs if not m[4].startswith("tarjeta")}:
            dias = [m[0] for m in self.movs if m[4] == cuenta]
            if min(dias) < a and max(dias) > b and not any(a <= d <= b for d in dias):
                return False
        return True

    def completos(self, n):
        return [m for m in self.meses() if self.completo(m)][-n:]


def limites(mes):
    return f"{mes}-01", f"{mes}-{monthrange(int(mes[:4]), int(mes[5:]))[1]}"


def texto(h):
    h = re.sub(r'<small class="cts">(,\d\d)</small>', r"\1", h)  # los céntimos en pequeño son parte de la cifra
    return re.sub(r"[ \n\t]+", " ", html.unescape(re.sub(r"<[^>]+>", " ", h))).strip()


def _trozo(t, a, b):
    return t.split(a, 1)[1].split(b, 1)[0] if a in t else ""


def _tabla(t):
    return [[texto(c) for c in re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", tr, re.S)] for tr in re.findall(r"<tr.*?</tr>", t, re.S)]


def _euros(s):
    return m[0] if (m := re.match(r"-?[\d.]+\u00a0€", s)) else s


def audita(get, libro, meses=14):
    """Fallos de la web frente al libro: lista vacía si todo cuadra. `get(ruta)` devuelve el HTML, así que sirve igual para
    la web de las pruebas que para la de verdad."""
    malas = []

    def igual(donde, sale, debe):
        if sale != debe:
            malas.append(f"{donde}: sale {sale}, debe ser {debe}")

    todos = libro.meses()
    vistas = [(f"/?month={m}", *limites(m)) for m in todos[-meses:]]
    for clave in sorted({f"{m[:4]}-Q{(int(m[5:]) + 2) // 3}" for m in todos}):
        q = int(clave[-1])
        vistas.append((f"/?period={clave}", f"{clave[:4]}-{q * 3 - 2:02d}-01", limites(f"{clave[:4]}-{q * 3:02d}")[1]))
    vistas += [(f"/?period={y}", f"{y}-01-01", f"{y}-12-31") for y in sorted({m[:4] for m in todos})]
    vistas.append((f"/?start={todos[-5]}-08&end={todos[-2]}-19", f"{todos[-5]}-08", f"{todos[-2]}-19"))
    for ruta, a, b in vistas:
        t, gasto, entra, cats = get(ruta), libro.gasto(a, b), libro.ingresos(a, b), libro.categorias(a, b)
        if 'id="explorer-data"' not in t:
            continue
        d = json.loads(_trozo(t, '<script id="explorer-data" type="application/json">', "</script>"))
        serie = d["daily" if d["kind"] == "month" else "by_month"]
        igual(f"{ruta} partes del gráfico", {c: sum(round(x * 100) for x in serie[c]) for c in d["cats"]}, {k: v for k, v in cats.items() if v > 0})
        igual(f"{ruta} serie", sum(round(x * 100) for xs in serie.values() for x in xs), gasto)
        fichas = [texto(x) for x in re.findall(r'<span class="value [a-z]*">(.*?)</span>', _trozo(t, 'class="flow-strip"', "flow-inv"))]
        igual(f"{ruta} fichas", fichas, [exacto(entra), exacto(gasto)])
        titular = texto(_trozo(t, 'class="verdict-figure cents', "</div>") or _trozo(t, "Ahorro del periodo ", "<") or _trozo(t, "Ahorro hasta hoy ", "·"))
        igual(f"{ruta} ahorro", _cent_de(titular), entra - gasto)
        # el flujo: cada categoría en su sitio (la que ha devuelto más de lo que gastó, a la izquierda) y lo que entra, igual a lo que sale
        filas = [f for f in _tabla(_trozo(t, '<table class="flujo-tabla"', "</table>")) if len(f) > 4 and f[2]]
        izquierda = [re.fullmatch(r"(.*) (\S+\u00a0€)", texto(li)).groups() for li in
                     re.findall(r"<li.*?</li>", _trozo(t, 'class="flujo-entra"', "</ul>"), re.S)]
        nombre = lambda f: libro.crudo.get(re.split(r" [\d.]+\u00a0€ fijos$", f[1])[0])  # noqa: E731
        desglose = {nombre(f): f[2] for f in filas if nombre(f)}
        desglose |= {libro.crudo[n.removesuffix(", devuelto")]: "-" + v for n, v in izquierda if n.endswith(", devuelto")}
        igual(f"{ruta} desglose", desglose, {k: eur(v) for k, v in cats.items()})
        aparta = -libro.suma(a, b, "investment")
        queda = entra - gasto - aparta
        sueltos = dict(izquierda) | {f[1]: f[2] for f in filas}
        for n, v in (("Te queda", queda), ("De lo que ya tenías", -queda), ("Apartado", aparta), ("De tus ahorros", -aparta)):
            igual(f"{ruta} {n}", sueltos.get(n), eur(v) if v > 0 else None)
        visibles = _tabla(_trozo(t, '<table class="flujo-tabla"', '<tbody class="flujo-resto"' if "data-flujo-resto" in t else "</table>"))
        lados = [[_cent_de(v) for _, v in izquierda], [_cent_de(f[2]) for f in visibles if len(f) > 4 and "€" in f[2]]]
        if abs(sum(lados[0]) - sum(lados[1])) > 50 * (len(lados[0]) + len(lados[1])):
            malas.append(f"{ruta} flujo: entran {sum(lados[0])} y salen {sum(lados[1])}")
        for ancho in re.findall(r'(?:width:|--[hsp]:)([-\d.]+)', t):
            if not 0 <= float(ancho) <= 100:
                malas.append(f"{ruta}: barra del {ancho} %")
        if d["kind"] == "month" and gasto > 0:
            pcts = {nombre(f): int(re.search(r"(\d+)\s%", f[3])[1]) for f in filas if nombre(f)}
            for k, v in cats.items():
                if v > 0 and abs(pcts.get(k, 1e9) - v / gasto * 100) > 0.501:
                    malas.append(f"{ruta} % de {k}: sale {pcts.get(k)}, debe ser {v / gasto * 100:.1f}")
        for m, i, g, n in re.findall(r'href="/\?month=(\d{4}-\d\d)" aria-label="[^:"]*: ingresos ([^€"]*€), gastos ([^€"]*€), ahorro ([^€"]*€)', html.unescape(t)):
            if d["kind"] == "month":
                x, y = libro.ingresos(*limites(m)), libro.gasto(*limites(m))
                igual(f"{ruta} barra de {m}", (i, g, n), (exacto(x), exacto(y), exacto(x - y)))
        if d["kind"] == "period":
            for f in _tabla(_trozo(t, 'data-more="12"', "</table>"))[1:]:
                m = next(x for x in d["months"] if texto(get.mes(x)) in f[0].lower())
                x, y = max(a, limites(m)[0]), min(b, limites(m)[1])
                igual(f"{ruta} mes {m}", (f[1], f[2]), (eur(libro.ingresos(x, y)), eur(libro.gasto(x, y))))
                if x == limites(m)[0] and y == limites(m)[1]:
                    igual(f"{ruta} mes {m} a medias", "a medias" in f[0], not libro.completo(m))

    for m in todos[-meses:]:
        a, b = limites(m)
        t = texto(_trozo(get(f"/transactions?month={m}"), "<h1>Movimientos</h1>", "</div>"))
        cifras = re.findall(r"(?:ingresos|gastos|neto) \+?(\S+)", t.replace("\u00a0", "~"))
        igual(f"movimientos de {m}", [c.replace("~", "\u00a0") for c in cifras],
              [exacto(libro.ingresos(a, b)), exacto(libro.gasto(a, b)), exacto(libro.ingresos(a, b) - libro.gasto(a, b))])
        for f in _tabla(_trozo(get(f"/budgets?month={m}"), 'id="budget-rows"', "</tbody>")):
            if len(f) > 3:
                gasto = libro.gasto(a, b, libro.crudo.get(f[0], f[0]))
                igual(f"presupuesto de {f[0]} en {m}", _euros(f[1].removeprefix("Te han devuelto ")), eur(abs(gasto)))

    # previsión y mes medio: estimaciones en euros enteros, pero la resta de lo que se ve también cuadra
    t, comp = get("/trends"), libro.completos(12)
    for donde, pag, entra, sale, queda in (
            ("previsión", t, "Ahorro previsto fin de mes</div>.*?con ", "Gasto previsto fin de mes</div>", "Ahorro previsto fin de mes</div>"),
            ("mes medio", get("/budgets"), "Entra al mes</div>", "Sale al mes</div>", "Ahorras al mes</div>")):
        if sale in pag:
            i, g, n = (_cent_de(re.search(x + r"(.*)", pag, re.S)[1]) for x in (entra, sale, queda))
            igual(f"{donde}, ahorro", n, i - g)
    # gasto fijo: lo que enseña cada recibo en Avisos, por las veces que llega al año, es lo que Plan dice que cuesta al mes
    avisos, plan, veces = get("/alerts"), get("/budgets"), {"mensual": 12, "bimestral": 6, "trimestral": 4, "anual": 1}
    recibos = {texto(k): (p, _cent_de(texto(v))) for k, p, v in re.findall(
        r'class="name"[^>]*>(.*?)</a>.*?nowrap">(\w+)</td>\s*<td class="num[^>]*>(.*?€)', _trozo(avisos, "Recurrentes activos", "</table>"), re.S)}
    fijos = {texto(k): _cent_de(texto(v)) for k, v in re.findall(r'<span>([^<]*?) <span class="muted">· (.*?€) al mes', plan)}
    ficha = texto(_trozo(avisos, "Gasto fijo mensual</div>", "suscripci"))
    igual("gasto fijo, recibos", len(fijos), min(10, int(re.search(r"(\d+) recibo", ficha)[1])))
    igual("gasto fijo, Plan y Avisos", _euros(ficha), _euros(texto(_trozo(plan, "Sale al mes</div>", " en recurrentes").rsplit(">", 1)[-1])))
    for k, v in fijos.items():
        if (cada := veces.get(recibos[k][0])) and abs(v + recibos[k][1] * cada / 12) > 1:
            malas.append(f"gasto fijo, {k}: sale {exacto(v)} al mes y llega {cada} veces al año por {exacto(-recibos[k][1])}")
    if len(fijos) < 10 and abs(_cent_de(ficha) - sum(fijos.values())) > 50 + len(fijos):
        malas.append(f"gasto fijo, suma: sale {ficha}, sus recibos suman {exacto(sum(fijos.values()))}")

    dentro = [m for m in comp if m >= todos[-13:][0]]
    mapa = _tabla(_trozo(t, 'class="heat-table"', "</table>"))
    columnas = todos[-(len(mapa[0]) - 2):]
    for f in mapa[1:]:
        igual(f"mapa, {f[0]}", f[1:-1], [eur(v) if (v := libro.gasto(*limites(m), libro.crudo.get(f[0], f[0]))) else "·" for m in columnas])
    igual("mapa, a medias", ["a medias" in c for c in mapa[0][1:-1]], [not libro.completo(m) for m in columnas])
    por_mes = [libro.gasto(*limites(m)) for m in dentro]
    igual("mapa, gasto medio", texto(_trozo(_trozo(t, 'id="mapa"', "</summary>"), '<strong class="jvalue">', "</strong>")),
          eur(sum(por_mes) / len(por_mes)))
    for f in _tabla(_trozo(_trozo(t, "Dónde se ha ido", "</details>"), "<table", "</table>"))[1:]:
        nombre = libro.crudo[re.sub(r" -?\d+\s%$", "", f[0])]
        v = sum(libro.gasto(*limites(m), nombre) for m in dentro)
        igual(f"reparto, {nombre}", (f[1], f[2]), (eur(v), eur(v / len(dentro))))
    return malas


def _libro(seed, rng_meses=27):
    r = random.Random(seed)
    movs, meses = [], [f"{2024 + (9 + i) // 12}-{(9 + i) % 12 + 1:02d}" for i in range(rng_meses)]
    tiendas = [("SUPER FALSO", "Alimentacion"), ("CINE FALSO", "Ocio"), ("ROPA FALSA", "Compras"), ("TREN FALSO", "Transporte"),
               ("APP FALSA", "Suscripciones"), ("COBRO INVENTADO", "Tarjeta de credito"), ("RARO FALSO", None)]
    for i, m in enumerate(meses):
        ultimo = 18 if i == rng_meses - 1 else limites(m)[1][-2:]
        dia = lambda: f"{m}-{r.randint(1, int(ultimo)):02d}"  # noqa: B023, E731
        if i == 11:  # sin extracto de la segunda cuenta: no es un mes completo
            movs.append((f"{m}-05", -4550, "SUPER FALSO", "Alimentacion", "expense", "banco A"))
            continue
        movs += [(f"{m}-01", -65000, "ALQUILER FALSO", "Vivienda", "expense", "banco A"),
                 (f"{m}-02", r.choice([210050, 180000]), "NOMINA", "Ingresos", "income", "banco A"),
                 (f"{m}-{ultimo}", -r.randint(100, 900), "PAN FALSO", "Alimentacion", "expense", "banco B")]
        for _ in range(r.randint(4, 9)):
            k, c = r.choice(tiendas)
            movs.append((dia(), -r.randint(2, 300) * 50, k, c, "card_settlement" if "COBRO" in k else "expense", "banco A"))
        if r.random() < 0.45 or i == rng_meses - 1:  # devuelto más de lo comprado ese mes
            k, c = r.choice(tiendas)
            movs.append((dia(), r.randint(100, 900) * 50, "DEVOLUCION " + k, c, "expense" if c else "income", "banco B"))
        if r.random() < 0.3:  # comprado y devuelto: la categoría queda en cero
            movs += [(dia(), s * 7950, p + "CURSO FALSO", "Educacion", "expense", "banco A") for s, p in ((-1, ""), (1, "DEVOLUCION "))]
        if r.random() < 0.3:
            movs.append((dia(), -r.randint(1, 60) * 1000, "NOMINA", "Ingresos", "income", "banco A"))  # nómina corregida
        movs += [(dia(), r.choice([-20000, -10000, 45000]), "FONDO FALSO", "Ahorro e inversion", "investment", "banco A"),
                 (dia(), -r.randint(1, 500) * 100, "TRASPASO", "Transferencias", "transfer_internal", "banco A"),
                 (dia(), -12345, "LIQUIDACION", "Tarjeta de credito", "card_settlement_covered", "banco A")]
        if i == 6:  # un mes en el que se devuelve más de lo que se gasta
            movs.append((dia(), 400000, "DEVOLUCION ROPA FALSA", "Compras", "expense", "banco A"))
    return movs


def monta(carpeta, movs):
    """(ajustes, conexión) con la base de la demo vaciada y los movimientos `movs` dentro, como los de `_libro`."""
    ajustes = build_demo(carpeta, source_config=REPO_CONFIG, months=2)
    conn = repo.connect(load_settings(ajustes).paths.db_path)
    with conn:
        for tabla in ("transactions", "recurring", "alerts", "budgets", "investments"):
            conn.execute(f"DELETE FROM {tabla}")
        conn.executemany(
            "INSERT INTO transactions (fingerprint, date, concept, concept_clean, amount, account, created_at, category, flow_type,"
            " confidence) VALUES (?, ?, 'X', ?, ?, ?, 't', ?, ?, 1.0)",
            [(f"f{i}", d, k, c / 100, cta, cat, f) for i, (d, c, k, cat, f, cta) in enumerate((*m[:4], m[4] if m[3] else None, m[5]) for m in movs)])  # sin categoría, el flujo lo pone la base
    return ajustes, conn


@pytest.fixture(params=[1, 2, 3])
def caso(request, tmp_path, monkeypatch):
    """(Libro, ajustes, conexión) de un libro inventado."""
    monkeypatch.setenv("MOOONEY_OFFLINE", "1")
    movs = _libro(request.param)
    ajustes, conn = monta(tmp_path / "demo", movs)
    budgets.save_budgets_config(ajustes.parent / "budgets.yaml", dict.fromkeys(
        ("Alimentacion", "Compras", "Ocio", "Suscripciones", "Transporte"), 100.0))
    yield Libro([(d, c, cat or SIN, f, cta) for d, c, _, cat, f, cta in movs]), ajustes, conn
    conn.close()


def test_todas_las_pantallas_dicen_lo_mismo(caso):
    libro, ajustes, _ = caso
    with TestClient(create_app(ajustes)) as c:
        malas = audita(_get(lambda ruta: c.get(ruta).text), libro)
    assert not malas, "\n".join(malas[:40])


class _get:
    """La función que pide páginas, recordando las ya vistas y sabiendo escribir un mes como la web."""

    def __init__(self, pide):
        self.pide, self.vistas = pide, {}

    def __call__(self, ruta):
        if ruta not in self.vistas:
            self.vistas[ruta] = self.pide(ruta).replace("−", "-")  # el menos tipográfico es solo para verlo
        return self.vistas[ruta]

    @staticmethod
    def mes(m):
        nombres = "enero febrero marzo abril mayo junio julio agosto septiembre octubre noviembre diciembre".split()
        return f"{nombres[int(m[5:]) - 1]} {m[:4]}"


def _cent(x):
    return round(x * 100)


def test_el_asistente_el_informe_y_los_calculos_dicen_lo_mismo(caso):
    libro, _, conn = caso
    ctx, comp = tools.Context(conn), libro.completos(99)
    first, hoy, meses = libro.primero, libro.ultimo, libro.meses()
    euros = lambda c: int(eur(c)[:-2].replace(".", ""))  # noqa: E731
    assert sorted(periods.full_months(conn, hoy, first)) == comp and len(comp) < len(meses) - 1
    for m in meses:
        a, b = limites(m)
        gasto, cats = libro.gasto(a, b), libro.categorias(a, b)
        rep = metrics.build_report(conn, m)
        assert (_cent(rep.summary.expenses), _cent(rep.summary.income)) == (gasto, libro.ingresos(a, b)), m
        assert _cent(rep.summary.investment) == -libro.suma(a, b, "investment") and rep.summary.full_month == (m in comp)
        assert {c.category: _cent(c.amount) for c in rep.categories if _cent(c.amount)} == cats
        if gasto > 0:
            assert sum(c.pct for c in rep.categories) == pytest.approx(100)
        antes = [x for x in meses[max(meses.index(m) - 6, 0):meses.index(m)] if x in comp]
        for c in rep.categories if antes else []:
            assert _cent(c.avg_prev) == pytest.approx(sum(libro.gasto(*limites(x), c.category) for x in antes) / len(antes), abs=1)
        # lo que recibe el asistente y el informe
        r = tools.resumen_mes(ctx, {"mes": m})
        assert [_cent(r[k]) for k in ("ingresos", "gastos", "ahorro")] == [libro.ingresos(a, b), gasto, libro.ingresos(a, b) - gasto]
        g = tools.gasto_por_categoria(ctx, {"mes": m})
        assert g["gasto_total"] == euros(gasto)
        assert {c["categoria"]: c["importe"] for c in g["categorias"] if c["importe"]} == {k: e for k, v in cats.items() if (e := euros(v))}
        p = advice.build_payload(conn, m)
        assert _cent(p["resumen"]["gastos"]) == gasto and {c["categoria"] for c in p["categorias"]} >= set(cats)
        texto = advice.informe(conn, m)
        entra, sale, queda = (_cent_de(x) for x in re.findall(r"[-\d.,]+\u00a0€", texto)[:3])
        assert (entra, sale, queda) == (libro.ingresos(a, b), gasto, abs(entra - sale)), m
        assert all(f"**{con_tildes(k)}**: {eur(v)}, el " in texto for k, v in sorted(cats.items(), key=lambda x: -x[1])[:5] if v > 0)
    doce = tools.gasto_por_categoria(ctx, {"categoria": "Suscripciones"})["ultimos_12_meses"]
    assert doce == [{"mes": m, "gasto": euros(libro.gasto(*limites(m), "Suscripciones"))} for m in meses[-12:]]
    for args, a, b in (({"periodo": "2025"}, "2025-01-01", "2025-12-31"), ({"periodo": "2026-Q2"}, "2026-04-01", "2026-06-30")):
        r = tools.resumen_periodo(ctx, args)
        assert _cent(r["totales"]["gastos"]) == libro.gasto(a, b)
        assert {c["categoria"]: c["importe"] for c in r["categorias"] if c["importe"]} == {
            k: e for k, v in libro.categorias(a, b).items() if (e := euros(v))}
    r = tools.resumen_anio(ctx, {"anio": 2025})
    assert _cent(r["este_anio"]["gastos"]) == libro.gasto("2025-01-01", "2025-12-31")
    assert {x["mes"] for x in r["meses"] if x["completo"]} == {m for m in comp if m[:4] == "2025"}
    # lo ahorrado desde el primer dato es todo lo ingresado menos todo lo gastado
    ahorro = forecast.savings_track(conn, hoy, first=first)
    assert _cent(ahorro["ahorrado"][-1]) == libro.ingresos(first, hoy) - libro.gasto(first, hoy)
    # el mes medio de Metas, el reparto y las tendencias salen de los mismos meses completos y de la misma suma
    base, seis = goals.baseline(conn), comp[-6:]
    assert base.months == seis and _cent(base.expenses) == pytest.approx(sum(libro.gasto(*limites(m)) for m in seis) / 6, abs=1)
    assert sum(c.total for c in base.categories) == pytest.approx(base.expenses)
    assert sum(v for _, v, _ in insights.spend_share(conn, comp)) * 100 == pytest.approx(sum(libro.gasto(*limites(m)) for m in comp))
    total = queries.trends_analysis(conn, hoy, first)["total"]
    ultimos = comp[-12 if total.yearly else -3:]
    assert (total.n, _cent(total.level)) == (len(comp), pytest.approx(sum(libro.gasto(*limites(m)) for m in ultimos) / len(ultimos), abs=1))
    # con límite en todas las categorías, la proyección de los presupuestos suma la previsión de fin de mes
    filas = budgets.budget_status(conn, meses[-1], dict.fromkeys(libro.categorias(first, hoy), 100.0), as_of=hoy)
    assert sum(f.projected for f in filas) == pytest.approx(forecast.forecast_month_end(conn, hoy, first=first).expenses)


def test_el_medio_euro_se_redondea_como_en_el_navegador():
    assert [eur_app(x) for x in (2088.5, 2088.4999999999995, 2089.5, -2.5, -0.4, 0.5)] == [
        f"{x}\u00a0€" for x in ("2.089", "2.089", "2.090", "-3", "0", "1")]
    assert (eur_app(None), eur_app(1234.5, 2), redondea(12.0)) == ("—", "1.234,50\u00a0€", 12)
