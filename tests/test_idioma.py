"""La página en otro idioma: nada se queda en castellano, el catálogo está completo y en castellano todo sigue igual."""

import html
import json
import re
import sqlite3
from pathlib import Path

import httpx
import pytest
from babel.messages.extract import extract_from_dir
from babel.messages.pofile import read_po
from fastapi.testclient import TestClient

from moooney import idioma, monedas, pais
from moooney.analytics.forecast import last_balance
from moooney.categorize.taxonomy import load_taxonomy, nombre_categoria
from moooney.chat import agent, tools
from moooney.db.repo import connect
from moooney.demo import build_demo
from moooney.dinero import eur
from moooney.llm.client import LLMClient, LLMError, LLMSettings
from moooney.llm.ocultos import a_castellano, al_idioma, visible
from moooney.nombres import legible
from moooney.web.app import create_app, demo_settings_path, mayuscula
from tests.test_bancos import IRLANDES, _espera, _formulario

RAIZ = Path(idioma.__file__).parent
METODOS = [("**.py", "python"), ("**/templates/**.html", "jinja2"), ("**/static/*.js", "javascript")]  # como babel.cfg
IDIOMAS = [c for c in idioma.disponibles() if c != idioma.CASTELLANO]


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("MOOONEY_OFFLINE", "1")
    monkeypatch.delenv(idioma.VARIABLE, raising=False)
    with TestClient(create_app(build_demo(tmp_path / "demo", source_config=RAIZ.parent.parent / "config", months=8))) as c:
        yield c


@pytest.fixture
def ingles(monkeypatch):
    monkeypatch.setenv(idioma.VARIABLE, "en")


# ---------- el catálogo ----------


def _frases() -> set[str | tuple[str, str]]:
    claves = {"_": None, "N_": None, "ngettext": (1, 2)}
    return {m if isinstance(m, str) else tuple(m) for _f, _n, m, _c, _x in extract_from_dir(RAIZ, METODOS, keywords=claves)}


def _huecos(texto: str) -> list[str]:
    return sorted(re.findall(r"\{\w+\}|</?\w+", texto))


@pytest.mark.parametrize("codigo", IDIOMAS)
def test_el_catalogo_tiene_todas_las_frases_y_solo_esas(codigo):
    with (idioma.CARPETA / codigo / "LC_MESSAGES" / "moooney.po").open("rb") as f:
        catalogo = {m.id: m for m in read_po(f, locale=codigo) if m.id}
    assert _frases() == set(catalogo), "pon al día el catálogo: ver «Idiomas» en ARQUITECTURA.md"
    for clave, m in catalogo.items():
        pares = [(clave, m.string)] if isinstance(clave, str) else list(zip(clave, m.string, strict=True))
        for texto, traducido in pares:
            assert traducido and not m.fuzzy, f"sin traducir: {texto}"
            assert _huecos(texto) == _huecos(traducido), f"cambian los huecos o las etiquetas: {texto}"
            # va dentro de atributos, y la parte de delante de «:» es el nombre del comercio (legible_al_principio)
            assert '"' not in re.sub(r"<[^>]*>", "", traducido), f"comillas rectas: {traducido}"
            if delante := re.match(r"\{\w+\}:", texto):
                assert traducido.startswith(delante[0]), f"tiene que empezar igual: {texto}"


def test_la_hoja_de_estilos_no_escribe_palabras():
    """Lo que pone `content:` no pasa por `_`: el texto va en un `data-…` de la plantilla y se lee con `attr()`."""
    for css in (RAIZ / "web" / "static").glob("*.css"):
        reglas = re.findall(r"content:([^;}]*)", re.sub(r"/\*.*?\*/", "", css.read_text(encoding="utf-8"), flags=re.S))
        assert not [t for r in reglas for par in re.findall(r"""(["'])(.*?)\1""", r) if re.search(r"[^\W\d_]{2}", t := par[1])], css.name


# ---------- las páginas ----------

PAGINAS = ["/", "/?month=2026-09", "/?period=2026-Q4", "/?period=2026-Q3", "/?period=2026", "/?from=2026-09-05&to=2026-10-04",
           "/transactions", "/transactions?group=cat&month=2026-09", "/transactions?q=zzz", "/transactions/duplicates", "/pipeline", "/settings",
           "/trends", "/trends?category=Restauracion", "/budgets", "/budgets?month=2026-09", "/investments", "/alerts", "/alerts?all=1&inactive=1", "/chat",
           "/merchants?mode=all", "/merchants?mode=dudosas&queue=all", "/merchants/rules/preview?text=mer", "/merchants/rules/preview?text=zzz",
           "/report?month=2026-09", "/report?month=2026-10"]


FECHA = re.compile(r"\b(Jan|Feb|Mar|Apr|May|June?|July?|Aug|Sept?|Oct|Nov|Dec|January|February|March|April|August|September|October|November|December"
                   r"|(Mon|Tues|Wednes|Thurs|Fri|Satur|Sun)day)\b")
FIJO = {"moooney", "ney", "OFX", "QIF", "English", "Español", "modelo-de-ejemplo", "http://localhost:11434/v1", "nominatim", "“zzz” ×",
        "nominatim): Tasca del Río: amenity/restaurant (Calle Inventada, Toledo"}  # lo que contesta un buscador, en la demo


def _de_los_datos(demo: Path) -> set[str]:
    """Lo que no se traduce porque es del usuario: sus comercios, conceptos, ficheros, metas y fondos."""
    with sqlite3.connect(demo / "moooney.db") as conn:
        conceptos = {x for fila in conn.execute("SELECT DISTINCT concept, concept_clean FROM transactions") for x in fila}
        ficheros = {f for tabla, campo in (("imports", "filename"), ("goals", "name"), ("investments", "name"))
                    for f, in conn.execute(f"SELECT {campo} FROM {tabla}")}
    return conceptos | {legible(c) for c in conceptos} | ficheros | FIJO


def _suelto(pagina: str, datos: set[str]) -> set[str]:
    """Lo que se lee en la página sin haber pasado por `_`, quitando lo que no se traduce."""
    pagina = re.sub(r'<(script|style|svg|code|textarea|pre)\b.*?</\1>|<!--.*?-->|\shx-on:[\w:-]+="[^"]*"', "", pagina, flags=re.S)
    atributos = re.findall(r'\s(?:title|aria-label|placeholder|data-hint|hx-confirm|hx-prompt|alt|data-rotulo|data-ocupado)="([^"]*)"', pagina)
    while (sin := re.sub(r"⟦[^⟦⟧]*⟧", " ", pagina)) != pagina:
        pagina = sin
    atributos = [re.sub(r"⟦.*⟧", " ", a, flags=re.S) for a in atributos]
    textos = {re.sub(r"\s+", " ", html.unescape(t)).strip(" ·:()€.\n") for x in [*re.split(r"<[^>]*>", pagina), *atributos] for t in x.split(" · ")}
    datos = datos | {d.strip(" ()") for d in datos}
    return {t for t in textos - datos if not {*t.split(", ")} <= datos and re.search(r"[^\W\d_]{3}", FECHA.sub("", t).replace("moooney", ""))}


def test_nada_se_queda_sin_traducir(client, ingles, monkeypatch, tmp_path):
    """Cada frase traducida sale entre ⟦ ⟧: lo que quede fuera es texto que se ha escrito sin `_`."""
    class Marcas:
        gettext = staticmethod(lambda t: f"⟦{t}⟧")
        ngettext = staticmethod(lambda uno, varios, n: f"⟦{uno if n == 1 else varios}⟧")

    monkeypatch.setattr(idioma, "_traducciones", lambda _codigo: Marcas)
    datos = _de_los_datos(tmp_path / "demo")
    sueltos = {}
    paginas = {url: client.get(url) for url in PAGINAS}
    assert {r.status_code for r in paginas.values()} == {200}
    # un banco nuevo, desde que se sube hasta que acaba el trabajo, y lo que se dice cuando algo no vale
    paginas["subir"] = client.post("/pipeline/upload", files=[("files", ("feb.csv", IRLANDES, "text/csv"))])
    paginas["banco"] = client.get(paginas["subir"].headers["HX-Redirect"])
    destino, campos = paginas["subir"].headers["HX-Redirect"], _formulario(paginas["banco"].text)
    paginas["vista"] = client.post(f"{destino}/vista", data={**campos, "col_cargo": "3", "col_abono": "2"})
    paginas["sin cuenta"] = client.post(destino, data={**campos, "cuenta": " "})
    client.post(destino, data={**campos, "banco": "Inventado", "cuenta": "Irlanda"})
    _espera(client)
    paginas["trabajo"] = client.get("/pipeline/jobs/current")
    paginas["importado"] = client.get("/pipeline")
    paginas["mal fichero"] = client.post("/pipeline/upload", files=[("files", ("a.pdf", b"nada", "application/pdf"))])
    paginas["404"] = client.get("/no-existe", headers={"accept": "text/html"})
    datos |= {*IRLANDES.decode().split("\n")[0].lower().split(","), "feb.csv", "a.pdf", "Inventado", "Irlanda", *(f"{mayuscula(monedas.nombre(m))} ({c}" for c, m in monedas.MONEDAS.items()), *(n for _c, n in pais.lista())}
    for url, r in paginas.items():
        if s := {t for t in _suelto(r.text, datos) if not re.search("INVENTED|MADE UP|FAKE", t)}:  # los conceptos de IRLANDES
            sueltos[url] = s
    assert not sueltos, "\n".join(f"{u}: {t}" for u, s in sueltos.items() for t in s)


def test_ajustes_cambia_el_idioma_y_se_queda(client):
    assert '<html lang="es"' in client.get("/").text and "TEXTOS = {}" in client.get("/").text
    assert client.post("/settings/idioma", data={"codigo": "xx"}).status_code == 400
    r = client.post("/settings/idioma", data={"codigo": "en"}, headers={"referer": "http://testserver/settings"}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/settings"
    r = client.get("/")
    assert '<html lang="en"' in r.text and "Month-end forecast" in r.text and "Previsión a fin de mes" not in r.text
    assert "October 2026" in r.text and re.search(r"€\d,\d{3}", r.text) and "data-delante" in r.text
    assert '"Gastos": "Spending"' in r.text  # lo que escribe summary.js
    client.post("/settings/idioma", data={"codigo": "es"})
    assert "Previsión a fin de mes" in client.get("/").text


# ---------- las categorías ----------


def test_todas_las_categorias_que_trae_moooney_tienen_nombre(ingles, monkeypatch):
    tax = load_taxonomy(RAIZ.parent.parent / "config" / "categories.yaml").categories
    claves = {*tax, *(s for spec in tax.values() for s in spec.subcategories)}
    monkeypatch.setattr("moooney.categorize.taxonomy._", lambda t: f"⟦{t}⟧")
    assert not {c for c in claves if not nombre_categoria(c).startswith("⟦")}
    assert nombre_categoria("Mis perros") == "Mis perros" and nombre_categoria(None) is None
    monkeypatch.setenv(idioma.VARIABLE, "es")
    assert {nombre_categoria(c) for c in claves} == claves


def test_se_traduce_el_nombre_y_no_la_clave(client, ingles, tmp_path):
    """Un comercio que se llama como una categoría sigue igual; formularios, enlaces y filtros mandan la clave."""
    demo = tmp_path / "demo"
    with sqlite3.connect(demo / "moooney.db") as conn:
        for de, a in (("NETFLIX", "Ocio"), ("SPOTIFY", "Salud")):
            conn.execute("UPDATE transactions SET concept = ?, concept_clean = ? WHERE concept_clean = ?", (a, a, de))
            conn.execute("UPDATE merchants SET key = ? WHERE key = ?", (a, de))
        conn.execute("UPDATE transactions SET category = 'Mis perros' WHERE concept_clean = 'AMAZON'")
    movs = client.get("/transactions?q=ocio").text
    assert re.search(r">\s*Ocio\s*<", movs) and "Category and subcategory of Ocio" in movs  # el comercio
    assert '<option value="Ocio" >Leisure</option>' in movs and 'value="Suscripciones|streaming" selected>Subscriptions → streaming<' in movs
    assert '<optgroup label="Food" data-cat="Alimentacion"><option value="Alimentacion|supermercado">Food → groceries<' in movs
    assert "Mis perros" in client.get("/transactions?group=cat").text
    filtro = client.get("/transactions?category=Alimentacion&month=2026-09").text
    assert "Food ×" in filtro and "Tesco" not in filtro and "Mercadona" in filtro
    resumen = client.get("/?month=2026-09").text
    assert 'data-cat-row="Alimentacion"' in resumen and "category=Alimentacion" in resumen and ">Food</button>" in resumen and "category=Food" not in resumen
    plan = client.get("/budgets").text
    assert 'hx-post="/budgets/Alimentacion"' in plan and "Limit for Food" in plan
    avisos = client.get("/alerts").text
    assert re.search(r'">Food</span>: €[^<]*<a href="/transactions\?month=2026-10&category=Alimentacion"', re.sub(r"\s+<a", "<a", avisos))
    # corregir un comercio desde la página inglesa guarda la clave
    assert client.post("/merchants/Salud/category", data={"category": "Ocio|cultura"}).status_code == 200
    with sqlite3.connect(demo / "moooney.db") as conn:
        assert conn.execute("SELECT category, subcategory FROM merchants WHERE key = 'Salud'").fetchone() == ("Ocio", "cultura")
    csv = client.get("/transactions/export.csv?category=Alimentacion").text
    assert ";Alimentacion;supermercado;" in csv  # lo leen otros programas: no depende del idioma de la página


def test_pregunta_entiende_el_nombre_traducido(client, ingles, tmp_path):
    conn = connect(tmp_path / "demo" / "moooney.db")
    ctx = tools.Context(conn)
    prompt = agent._instrucciones(ctx)
    assert '"Alimentacion": "Food"' in prompt and '"categorias": ["Ahorro e inversion", "Alimentacion"' in prompt
    por_nombre, por_clave = (agent.run_tool(ctx, "gasto_por_categoria", {"categoria": c}) for c in ("food", "Alimentacion"))
    assert por_nombre == por_clave and '"categoria":"Alimentacion"' in por_clave
    client.get("/")  # guarda los avisos en inglés: el modelo lee la clave
    conn.execute("INSERT INTO alerts (type, severity, date, message, dedup_key) VALUES ('budget_100', 'critical', '2026-10-01',"
                 " 'Leisure: €130 of the €120 limit in October', 'budget_100|Ocio|2026-10|x')")
    assert "Ocio: 130 €" in agent.a_castellano(agent.run_tool(ctx, "alertas", {}))


def test_la_demo_en_ingles_lleva_nombres_ingleses_y_las_mismas_cifras(tmp_path, ingles, monkeypatch):
    from moooney import demo
    from moooney.config import load_settings

    usados = {r["concept"] for r in demo.generate_transactions(26)}
    assert not {c for c in usados - {"NETFLIX", "SPOTIFY"} if c not in demo.EN_INGLES}
    datos = {}
    ajustes = build_demo(tmp_path / "base", source_config=RAIZ.parent.parent / "config", months=2)
    for codigo in ("en", "es"):
        monkeypatch.setenv(idioma.VARIABLE, codigo)
        ruta = demo_settings_path(load_settings(ajustes), RAIZ.parent.parent / "config")
        with sqlite3.connect(ruta.parent.parent / "moooney.db") as conn:
            datos[codigo] = conn.execute("SELECT concept_clean, date, amount, category FROM transactions ORDER BY id").fetchall()
    assert [f[1:] for f in datos["en"]] == [f[1:] for f in datos["es"]]
    assert "TESCO" in {f[0] for f in datos["en"]} and "MERCADONA" in {f[0] for f in datos["es"]}


def test_los_avisos_se_reescriben_en_el_idioma_de_la_pagina(client, tmp_path):
    def avisos() -> list[str]:
        client.get("/")
        with sqlite3.connect(tmp_path / "demo" / "moooney.db") as conn:
            return [m for m, in conn.execute("SELECT message FROM alerts WHERE NOT acknowledged ORDER BY id")]
    antes = avisos()
    client.post("/settings/idioma", data={"codigo": "en"})
    ahora = avisos()
    assert antes and len(antes) == len(ahora) and any("since" in m or "charged twice" in m for m in ahora) and not any("desde el" in m for m in ahora)


# ---------- números y fechas ----------


def test_cifras_y_fechas_en_ingles(ingles, monkeypatch):
    assert (eur(1234.6), eur(-42.1, 2), idioma.numero(-0.2)) == ("€1,235", "-€42.10", "0")
    assert (idioma.por_ciento(5.2), idioma.por_ciento(5.2, 1, signo=True)) == ("5%", "+5.2%")
    assert (idioma.mes_y_anio("2026-10"), idioma.mes_y_anio("2026-10", corto=True)) == ("October 2026", "Oct 2026")
    assert (idioma.dia_y_mes("2026-10-06"), idioma.dia_y_mes("2026-10-06", True)) == ("Oct 6", "Oct 6, 2026")
    assert (idioma.dia_de_la_semana("2026-10-10"), idioma.trimestre(4, "2026")) == ("Saturday, October 10", "Q4 2026")
    assert idioma.ngettext("{n} movimiento", "{n} movimientos", 1234) == "1,234 transactions"
    monkeypatch.setenv(idioma.VARIABLE, "xx")  # uno que no está: castellano
    assert (eur(1234.6), idioma.dia_y_mes("2026-10-06", corto=False)) == ("1.235\u00a0€", "6 de octubre")


def test_un_modelo_lee_en_castellano_y_responde_en_el_idioma_de_la_pagina(client, ingles, monkeypatch, tmp_path):
    client.get("/")  # los avisos se guardan en inglés, con sus importes: «€350»
    conn = connect(tmp_path / "demo" / "moooney.db")
    monkeypatch.delenv("MOOONEY_OFFLINE")
    monkeypatch.setenv("LITELLM_API_KEY", "clave-falsa")
    ajustes = LLMSettings(base_url="http://falso/v1", models={"redaccion": "modelo-test"})
    vistos: list = []

    def llama(nombre: str) -> dict:
        return {"content": None, "tool_calls": [{"id": "c1", "type": "function", "function": {"name": nombre, "arguments": "{}"}}]}

    def pregunta(*respuestas: dict) -> str:
        it = iter(respuestas)

        def modelo(request: httpx.Request) -> httpx.Response:
            vistos.append(json.loads(request.content)["messages"])
            return httpx.Response(200, json={"choices": [{"message": next(it)}]})
        cliente = LLMClient(ajustes, transport=httpx.MockTransport(modelo))
        return agent.ask(cliente, ajustes, tools.Context(conn), "Can I spend €1,234.50?").content

    saldo = eur(last_balance(conn))
    r = pregunta(llama("ahorro"), {"content": "You have {{saldo_real_cuenta}}, more than 1.234,50 € (5,2 %)."})
    assert visible(r) == f"You have {saldo}, more than €1,234.50 (5.2 %)." and saldo.startswith("€")
    assert "Respondes en inglés" in vistos[0][0]["content"] and vistos[0][-1]["content"] == "Can I spend 1.234,50 €?"
    # uno inventado no pasa por estar escrito a la inglesa
    with pytest.raises(LLMError, match="don’t come from your data"):
        pregunta(llama("ahorro"), *[{"content": "You have €987,654."}] * 2)
    pregunta(llama("alertas"), {"content": "Nothing."})
    assert re.search(r"\d €", vistos[-1][-1]["content"]) and "€1" not in vistos[-1][-1]["content"]
    assert idioma.actual() == "en"


def test_las_cifras_de_un_modelo_van_y_vuelven(ingles, monkeypatch):
    assert a_castellano("€1,234.50, 20 € y -€3") == "1.234,50 €, 20 € y -3 €"
    assert al_idioma("entre 1.200 y 1.400 €, 5,2 %, el 2026-10-06, 1,234 y 5.2%") == "entre 1,200 y €1,400, 5.2 %, el 2026-10-06, 1,234 y 5.2%"
    monkeypatch.setenv(idioma.VARIABLE, "es")
    assert a_castellano("€1,234.50") == "€1,234.50" and al_idioma("1.400 €") == "1.400 €"


def test_lo_que_se_traduce_con_html_va_marcado():
    """El extractor no conoce `_html`: sin `N_` la frase no llega al catálogo y sale en castellano."""
    fuente = (Path(__file__).parents[1] / "src/moooney/web/app.py").read_text("utf-8")
    assert not re.findall(r"\b_html(?:_n)?\(\s*f?[\"'].*", fuente)
