"""La página en otro idioma: nada se queda en castellano, el catálogo está completo y en castellano todo sigue igual."""

import html
import re
import sqlite3
from pathlib import Path

import pytest
from babel.messages.extract import extract_from_dir
from babel.messages.pofile import read_po
from fastapi.testclient import TestClient

from moooney import idioma, monedas
from moooney.categorize.taxonomy import con_tildes, load_taxonomy
from moooney.demo import build_demo
from moooney.dinero import eur
from moooney.nombres import legible
from moooney.web.app import create_app, mayuscula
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


# ---------- las páginas ----------

PAGINAS = ["/", "/?month=2026-09", "/?period=2026-Q4", "/?period=2026-Q3", "/?period=2026", "/?from=2026-09-05&to=2026-10-04",
           "/transactions", "/transactions?group=cat&month=2026-09", "/transactions?q=zzz", "/pipeline", "/settings"]


FECHA = re.compile(r"\b(Jan|Feb|Mar|Apr|May|June?|July?|Aug|Sept?|Oct|Nov|Dec|January|February|March|April|August|September|October|November|December"
                   r"|(Mon|Tues|Wednes|Thurs|Fri|Satur|Sun)day)\b")
FIJO = {"moooney", "ney", "OFX", "QIF", "English", "Español", "modelo-de-ejemplo", "http://localhost:11434/v1", "nominatim", "“zzz” ×"}


def _de_los_datos(demo: Path) -> set[str]:
    """Lo que no se traduce porque es del usuario: sus comercios, conceptos y ficheros, y las categorías (de momento)."""
    with sqlite3.connect(demo / "moooney.db") as conn:
        conceptos = {x for fila in conn.execute("SELECT DISTINCT concept, concept_clean FROM transactions") for x in fila}
        ficheros = {f for f, in conn.execute("SELECT filename FROM imports")}
    tax = load_taxonomy(demo / "config" / "categories.yaml").categories
    categorias = {con_tildes(c) for c in tax} | {f"{con_tildes(c)} → {con_tildes(s)}" for c, t in tax.items() for s in t.subcategories}
    return conceptos | {legible(c) for c in conceptos} | ficheros | categorias | FIJO


def _suelto(pagina: str, datos: set[str]) -> set[str]:
    """Lo que se lee en la página sin haber pasado por `_`, quitando lo que no se traduce."""
    pagina = re.sub(r"<(script|style|svg|code|textarea|pre)\b.*?</\1>|<!--.*?-->", "", pagina, flags=re.S)
    atributos = re.findall(r'\s(?:title|aria-label|placeholder|data-hint|hx-confirm|hx-prompt|alt)="([^"]*)"', pagina)
    while (sin := re.sub(r"⟦[^⟦⟧]*⟧", " ", pagina)) != pagina:
        pagina = sin
    atributos = [re.sub(r"⟦.*⟧", " ", a, flags=re.S) for a in atributos]
    textos = {re.sub(r"\s+", " ", html.unescape(t)).strip(" ·:()\n") for x in [*re.split(r"<[^>]*>", pagina), *atributos] for t in x.split(" · ")}
    return {t for t in textos - datos if re.search(r"[^\W\d_]{3}", FECHA.sub("", t).replace("moooney", ""))}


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
    datos |= {*IRLANDES.decode().split("\n")[0].lower().split(","), "feb.csv", "a.pdf", "Inventado", "Irlanda", *(f"{mayuscula(monedas.nombre(m))} ({c}" for c, m in monedas.MONEDAS.items())}
    for url, r in paginas.items():
        if s := {t for t in _suelto(r.text, datos) if not re.search("INVENTED|MADE UP|FAKE", t)}:  # los conceptos de IRLANDES
            sueltos[url] = s
    assert not sueltos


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


def test_lo_que_lee_un_modelo_va_en_castellano(client, ingles, tmp_path):
    from moooney.db.repo import connect
    from moooney.report import advice

    conn = connect(tmp_path / "demo" / "moooney.db")
    assert "ingresaste" in advice.informe(conn, "2026-09") and "€1" not in advice.informe(conn, "2026-09")
    assert idioma.actual() == "en"
