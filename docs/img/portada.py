# /// script
# requires-python = ">=3.12"
# dependencies = ["fonttools", "brotli"]
# ///
"""Genera la animación del README en cada idioma, docs/img/portada*.svg: uv run docs/img/portada.py

Los textos van como trazos: dentro de una imagen, GitHub no carga fuentes. Las cifras de la escena 1 están en CHANGELOG 2.3.0;
las monedas salen del código.
"""

import re
import sys
from functools import cache
from pathlib import Path

from fontTools.pens.boundsPen import BoundsPen
from fontTools.pens.svgPathPen import SVGPathPen
from fontTools.svgLib.path import parse_path
from fontTools.ttLib import TTFont
from fontTools.varLib.instancer import instantiateVariableFont

RAIZ = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(RAIZ / "src"))
from moooney.monedas import MONEDAS  # noqa: E402

FONDO, PAPEL, SUAVE, MENTA, CORAL = "#0e3b2e", "#ffffff", "#b7cbc1", "#7fcfae", "#ff6b4a"
PRIMERA, CORREGIDOS, TOTAL = 114, 26, 145
APERTURA, ESCENA = 5, 7  # segundos
CICLO, ANCHO, MARGEN = APERTURA + 3 * ESCENA, 1000, 56
FUENTES = {"titulo": ("fraunces", 300), "texto": ("work-sans", 400), "codigo": ("work-sans", 500)}

N = len(MONEDAS)
IDIOMAS = {
    "portada.svg": {
        "frase": ("Sabe cómo acabarás el mes.", "Tus datos no salen de casa."),
        "extractos": (f"{PRIMERA + CORREGIDOS} de {TOTAL}", "extractos públicos de bancos, bien leídos.",
                      f"{PRIMERA} a la primera y {CORREGIDOS} más tras corregir el lector."),
        "monedas": (f"{N} monedas", "Tu primer extracto decide cuál.", "Dos distintas nunca se suman."),
        "pruebas": ("+900 pruebas", "en cada cambio, antes de publicarlo."),
        "rotulos": [("Cada cifra se", "calcula dos veces"), ("El rango acierta 8", "de 10, de media"),
                    ("Lo que entra es", "lo que sale"), ("Nada se cuenta", "dos veces")],
        "titulo": "moooney en cifras",
        "desc": f"{PRIMERA + CORREGIDOS} de {TOTAL} extractos públicos bien leídos; {N} monedas: {' '.join(MONEDAS)}; más de 900 pruebas.",
    },
    "portada-en.svg": {
        "frase": ("Know how your month ends.", "Your bank data stays home."),
        "extractos": (f"{PRIMERA + CORREGIDOS} of {TOTAL}", "public bank statements, read correctly.",
                      f"{PRIMERA} first time, {CORREGIDOS} more after fixing the reader."),
        "monedas": (f"{N} currencies", "Your first statement decides which.", "Two different ones are never added up."),
        "pruebas": ("900+ tests", "on every change, before it ships."),
        "rotulos": [("Every figure is", "worked out twice"), ("Ranges hold 8 in", "10, on average"),
                    ("What comes in", "is what goes out"), ("Nothing is", "counted twice")],
        "titulo": "moooney in numbers",
        "desc": f"{PRIMERA + CORREGIDOS} of {TOTAL} public statements read correctly; {N} currencies: {' '.join(MONEDAS)}; more than 900 tests.",
    },
}

defs: dict[str, str] = {}


@cache
def fuente(estilo: str):
    nombre, peso = FUENTES[estilo]
    f = TTFont(RAIZ / f"src/moooney/web/static/vendor/fonts/{nombre}-variable-latin.woff2")
    ejes = {e.axisTag: e.defaultValue for e in f["fvar"].axes} | {"wght": peso}
    f = instantiateVariableFont(f, ejes)
    return f.getGlyphSet(), f.getBestCmap(), f["head"].unitsPerEm


def texto(x: float, y: float, s: str, tam: float, estilo: str = "texto", color: str = PAPEL, centro: bool = False,
          hasta: float = ANCHO - MARGEN + 5) -> str:
    glifos, mapa, em = fuente(estilo)
    usos, avance = [], 0
    for c in s:
        g = mapa[ord(c)]  # un carácter que la fuente no trae debe fallar aquí, no salir en blanco
        clave = f"{estilo}{ord(c)}"
        if clave not in defs:
            pluma = SVGPathPen(glifos, ntos=lambda n: str(round(n)))
            glifos[g].draw(pluma)
            defs[clave] = pluma.getCommands()
        if defs[clave]:
            usos.append(f'<use href="#{clave}" x="{round(avance)}"/>')
        avance += glifos[g].width
    k = tam / em
    x -= avance * k / 2 if centro else 0
    assert x + avance * k <= hasta, f"no cabe: {s}"
    return f'<g fill="{color}" transform="translate({x:.1f} {y}) scale({k:.4f} {-k:.4f})">{"".join(usos)}</g>'


def cabecera(titulo: str, *lineas: str) -> str:
    return texto(MARGEN - 4, 142, titulo, 112, "titulo") + "".join(
        texto(MARGEN, 200 + 38 * i, t, 28, color=SUAVE if i else PAPEL) for i, t in enumerate(lineas))


def apertura(t: dict) -> str:
    """El logo se estira como una goma, «mooooooooney», y al soltarse queda como es, con la frase debajo."""
    claro, coral = re.findall(r' d="([^"]+)"', (RAIZ / "docs/img/logo-oscuro.svg").read_text("utf-8"))

    def bordes(d: str) -> tuple[float, float]:
        pluma = BoundsPen(None)
        parse_path(d, pluma)
        return pluma.bounds[0], pluma.bounds[2]

    k, extra = 1.3, 6
    izq, der = bordes(coral)
    trazos = re.findall(r"M[^M]+", claro)
    fijo = "".join(c for c in trazos if bordes(c)[0] < izq)  # «moo»
    cola = "".join(c for c in trazos if bordes(c)[0] >= izq)  # «ney»
    paso = izq - max(x for x, ancho in ((bordes(c)[0], bordes(c)[1] - bordes(c)[0]) for c in trazos) if abs(ancho - (der - izq)) < 1 and x < izq)
    assert MARGEN + k * (bordes(cola)[1] + extra * paso) <= ANCHO - MARGEN + 5, "el logo estirado no cabe"

    def pieza(d: str, n: int, color: str, clase: str = "g") -> str:
        return f'<path class="{clase}" style="--d:{n * paso:.1f}px" fill="{color}" d="{d}"/>'

    logo = f'<path fill="{PAPEL}" d="{fijo}"/>' + "".join(pieza(coral, n, PAPEL, "g x") for n in range(extra)) + pieza(cola, extra, PAPEL) + pieza(coral, extra, CORAL)
    return (f'<g transform="translate({MARGEN - 6} 135) scale({k})">{logo}</g>'
            + "".join(f'<g class="f f{i}">{texto(MARGEN, 306 + 44 * i, linea, 34, color=SUAVE if i else PAPEL)}</g>' for i, linea in enumerate(t["frase"])))


def extractos(t: dict) -> str:
    paso, lado = (ANCHO - 2 * MARGEN + 6) / 29, 25
    out = [cabecera(*t["extractos"])]
    for i in range(TOTAL):
        x, y = MARGEN + (i // 5) * paso, 284 + (i % 5) * paso
        clase, espera = ("a", i * 0.014) if i < PRIMERA else ("b", 2.6 + (i - PRIMERA) * 0.05)
        caja = f'x="{x:.1f}" y="{y:.1f}" width="{lado}" height="{lado}" rx="5"'
        out.append(f'<rect {caja} fill="none" stroke="{SUAVE}" stroke-opacity=".45"/>')
        if i < PRIMERA + CORREGIDOS:
            out.append(f'<rect class="{clase}" {caja} style="animation-delay:{espera:.2f}s"/>')
    return "".join(out)


def monedas(t: dict) -> str:
    paso = (ANCHO - 2 * MARGEN) / 12
    out = [cabecera(*t["monedas"])]
    for i, codigo in enumerate(MONEDAS):
        fila, col = divmod(i, 12)
        espera = 0.045 * (col + 3 * fila)
        out.append(f'<g class="m" style="animation-delay:{espera:.2f}s">'
                   + texto(MARGEN + paso * (col + 0.5), 296 + fila * 31, codigo, 25, "codigo", centro=True) + "</g>")
    return "".join(out)


def pruebas(t: dict) -> str:
    out = [cabecera(*t["pruebas"])]
    w = (ANCHO - 2 * MARGEN) / 4
    y = 290
    barra = '<rect class="c" x="{}" y="{}" width="{}" height="18" rx="5" fill="{}" style="animation-delay:{}s"/>'
    figuras = [
        # la misma cifra, calculada por dos caminos
        barra.format(0, y + 8, 150, MENTA, 0.3) + barra.format(0, y + 36, 150, PAPEL, 1),
        "".join(f'<circle class="p" cx="{11 + 32 * (i % 5)}" cy="{y + 16 + 32 * (i // 5)}" r="11" '
                + (f'fill="{MENTA}"' if i < 8 else f'fill="none" stroke="{CORAL}" stroke-width="2.5"')
                + f' style="animation-delay:{0.6 + i * 0.12:.2f}s"/>' for i in range(10)),
        barra.format(0, y + 8, 150, MENTA, 0.9) + "".join(
            barra.format(x, y + 36, a, c, 1.6 + j * 0.25) for j, (x, a, c) in enumerate([(0, 80, CORAL), (84, 40, CORAL), (128, 22, PAPEL)])),
        f'<rect x="0" y="{y + 4}" width="104" height="52" rx="7" fill="none" stroke="{MENTA}" stroke-width="2.5"/>'
        f'<rect class="s" x="0" y="{y + 4}" width="104" height="52" rx="7" fill="none" stroke="{CORAL}" stroke-width="2.5" style="animation-delay:1.2s"/>',
    ]
    for i, (fig, (l1, l2)) in enumerate(zip(figuras, t["rotulos"], strict=True)):
        out.append(f'<g transform="translate({MARGEN + i * w:.0f} 0)">{fig}{texto(0, 396, l1, 23, hasta=w - 12)}{texto(0, 426, l2, 23, hasta=w - 12)}</g>')
    return "".join(out)


def pct(s: float) -> str:
    return f"{100 * s / CICLO:.2f}%"


# cada pieza vuelve a su principio al 100 %, con su escena ya oculta: así la segunda vuelta es igual que la primera
INICIOS = [APERTURA + i * ESCENA for i in range(3)]
CSS = f"""
.e{{opacity:0;animation:e {CICLO}s linear infinite both}}.e1{{opacity:1}}
.a,.b{{fill:{MENTA}}}
@keyframes e{{0%{{opacity:0}}{pct(0.35)},{pct(ESCENA - 0.35)}{{opacity:1}}{pct(ESCENA)},100%{{opacity:0}}}}
@keyframes a{{0%{{opacity:0}}{pct(0.3)},{pct(ESCENA)}{{opacity:1}}100%{{opacity:0}}}}
@keyframes b{{0%{{opacity:0;fill:{CORAL}}}{pct(0.3)},{pct(1.1)}{{opacity:1;fill:{CORAL}}}{pct(1.6)},{pct(ESCENA)}{{opacity:1;fill:{MENTA}}}100%{{opacity:0;fill:{CORAL}}}}}
@keyframes m{{0%{{opacity:.2}}{pct(0.3)}{{opacity:1;fill:{CORAL}}}{pct(1.2)},{pct(ESCENA)}{{opacity:1}}100%{{opacity:.2}}}}
@keyframes c{{0%{{transform:scaleX(0)}}{pct(0.7)},{pct(ESCENA)}{{transform:none}}100%{{transform:scaleX(0)}}}}
@keyframes p{{0%{{transform:scale(0)}}{pct(0.3)},{pct(ESCENA)}{{transform:none}}100%{{transform:scale(0)}}}}
@keyframes s{{0%,{pct(0.8)}{{transform:translate(46px,14px)}}{pct(1.8)}{{transform:none;opacity:1}}{pct(2.1)},{pct(ESCENA)}{{opacity:0}}100%{{transform:translate(46px,14px)}}}}
@keyframes h{{0%{{opacity:0}}{pct(0.35)},{pct(APERTURA - 0.35)}{{opacity:1}}{pct(APERTURA)},100%{{opacity:0}}}}
@keyframes g{{0%,{pct(0.6)}{{transform:none;animation-timing-function:cubic-bezier(.3,0,.1,1)}}{pct(1.9)}{{transform:translateX(var(--d));animation-timing-function:cubic-bezier(.6,0,.9,.6)}}{pct(2.35)}{{transform:translateX(calc(var(--d)*-.035))}}{pct(2.5)}{{transform:translateX(calc(var(--d)*.015))}}{pct(2.65)},100%{{transform:none}}}}
@keyframes x{{0%,{pct(0.6)}{{opacity:0}}{pct(0.65)},{pct(2.25)}{{opacity:1}}{pct(2.3)},100%{{opacity:0}}}}
@keyframes f0{{0%,{pct(2.6)}{{opacity:0}}{pct(2.95)},100%{{opacity:1}}}}
@keyframes f1{{0%,{pct(2.9)}{{opacity:0}}{pct(3.25)},100%{{opacity:1}}}}
@keyframes r{{0%,{pct(APERTURA)}{{opacity:0}}{pct(APERTURA + 0.35)},{pct(CICLO - 0.35)}{{opacity:1}}100%{{opacity:0}}}}
{"".join(f"@keyframes t{i}{{0%,{pct(s)}{{transform:scaleX(0)}}{pct(s + ESCENA)},100%{{transform:none}}}}" for i, s in enumerate(INICIOS))}
.h,.g,.f,.r{{animation:h {CICLO}s linear infinite both}}.h{{opacity:0}}.r{{animation-name:r}}.g{{animation-name:g}}.x{{opacity:0;stroke:{FONDO};stroke-width:3;paint-order:stroke;animation-name:g,x}}.f0{{animation-name:f0}}.f1{{animation-name:f1}}
.a,.b,.m,.c,.p,.s,.t{{animation:a {CICLO}s ease-out infinite both;transform-box:fill-box;transform-origin:0 50%}}
.b{{animation-name:b}}.m{{animation-name:m}}.c{{animation-name:c}}.p{{animation-name:p;transform-origin:center}}
.s{{animation-name:s}}.t{{animation-timing-function:linear}}{"".join(f".t{i}{{animation-name:t{i}}}" for i in range(3))}
@media(prefers-reduced-motion:reduce){{*{{animation:none!important}}.t{{display:none}}}}
"""


def dibuja(fichero: str, t: dict) -> None:
    defs.clear()
    escenas = [extractos(t), monedas(t), pruebas(t)]
    tramo = (ANCHO - 2 * MARGEN - 24) / 3
    cuerpo, barras = [f'<g class="h">{apertura(t)}</g>'], []
    for i, e in enumerate(escenas):
        # cada escena es un reloj propio: sus piezas esperan lo mismo que ella más lo suyo
        e = re.sub(r"animation-delay:([\d.]+)s", lambda m, i=i: f"animation-delay:{float(m[1]) + INICIOS[i]:.2f}s", e)
        cuerpo.append(f'<g class="e e{i + 1}" style="animation-delay:{INICIOS[i]}s">{e}</g>')
        x = MARGEN + i * (tramo + 12)
        barras.append(f'<rect x="{x:.1f}" y="478" width="{tramo:.1f}" height="4" rx="2" fill="{SUAVE}" fill-opacity=".3"/>'
                      f'<rect class="t t{i}" x="{x:.1f}" y="478" width="{tramo:.1f}" height="4" rx="2" fill="{CORAL}"/>')
    trazos = "".join(f'<path id="{k}" d="{d}"/>' for k, d in defs.items() if d)
    (RAIZ / "docs/img" / fichero).write_text(
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{ANCHO}" height="520" viewBox="0 0 {ANCHO} 520" role="img" aria-labelledby="t d"><title id="t">{t["titulo"]}</title>'
        f'<desc id="d">{t["desc"]}</desc>'
        f'<style>{CSS.replace(chr(10), "")}</style><defs>{trazos}</defs><rect width="{ANCHO}" height="520" rx="20" fill="{FONDO}"/>{"".join(cuerpo)}<g class="r">{"".join(barras)}</g></svg>\n')


if __name__ == "__main__":
    for fichero, textos in IDIOMAS.items():
        dibuja(fichero, textos)
