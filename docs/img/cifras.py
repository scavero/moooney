# /// script
# requires-python = ">=3.12"
# dependencies = ["fonttools", "brotli"]
# ///
"""Genera la animación de las cifras del README en cada idioma, docs/img/cifras*.svg: uv run docs/img/cifras.py

Las cifras de la primera escena están en CHANGELOG 2.3.0; las monedas salen del código.
"""

import re
import sys

from portada import ANCHO, CORAL, MARGEN, MENTA, PAPEL, RAIZ, SUAVE, defs, svg, texto

sys.path.insert(0, str(RAIZ / "src"))
from moooney.monedas import MONEDAS  # noqa: E402

PRIMERA, CORREGIDOS, TOTAL = 114, 26, 145
ESCENA = 7  # segundos
CICLO = 3 * ESCENA

N = len(MONEDAS)
IDIOMAS = {
    "cifras.svg": {
        "extractos": (f"{PRIMERA + CORREGIDOS} de {TOTAL}", "extractos públicos de bancos, bien leídos.",
                      f"{PRIMERA} a la primera y {CORREGIDOS} más tras corregir el lector."),
        "monedas": (f"{N} monedas", "Tu primer extracto decide cuál.", "Dos distintas nunca se suman."),
        "pruebas": ("+900 pruebas", "en cada cambio, antes de publicarlo."),
        "rotulos": [("Cada cifra se", "calcula dos veces"), ("El rango acierta 8", "de 10, de media"),
                    ("Lo que entra es", "lo que sale"), ("Nada se cuenta", "dos veces")],
        "titulo": "moooney en cifras",
        "desc": f"{PRIMERA + CORREGIDOS} de {TOTAL} extractos públicos bien leídos; {N} monedas: {' '.join(MONEDAS)}; más de 900 pruebas.",
    },
    "cifras-en.svg": {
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


def cabecera(titulo: str, *lineas: str) -> str:
    return texto(MARGEN - 4, 142, titulo, 112, "titulo") + "".join(
        texto(MARGEN, 200 + 38 * i, t, 28, color=SUAVE if i else PAPEL) for i, t in enumerate(lineas))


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
INICIOS = [i * ESCENA for i in range(3)]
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
{"".join(f"@keyframes t{i}{{0%,{pct(s)}{{transform:scaleX(0)}}{pct(s + ESCENA)},100%{{transform:none}}}}" for i, s in enumerate(INICIOS))}
.a,.b,.m,.c,.p,.s,.t{{animation:a {CICLO}s ease-out infinite both;transform-box:fill-box;transform-origin:0 50%}}
.b{{animation-name:b}}.m{{animation-name:m}}.c{{animation-name:c}}.p{{animation-name:p;transform-origin:center}}
.s{{animation-name:s}}.t{{animation-timing-function:linear}}{"".join(f".t{i}{{animation-name:t{i}}}" for i in range(3))}
@media(prefers-reduced-motion:reduce){{*{{animation:none!important}}.t{{display:none}}}}:target *{{animation:none!important}}:target .t{{display:none}}
"""


def dibuja(fichero: str, t: dict) -> None:
    defs.clear()
    escenas = [extractos(t), monedas(t), pruebas(t)]
    tramo = (ANCHO - 2 * MARGEN - 24) / 3
    cuerpo, barras = [], []
    for i, e in enumerate(escenas):
        # cada escena es un reloj propio: sus piezas esperan lo mismo que ella más lo suyo
        e = re.sub(r"animation-delay:([\d.]+)s", lambda m, i=i: f"animation-delay:{float(m[1]) + INICIOS[i]:.2f}s", e)
        cuerpo.append(f'<g class="e e{i + 1}" style="animation-delay:{INICIOS[i]}s">{e}</g>')
        x = MARGEN + i * (tramo + 12)
        barras.append(f'<rect x="{x:.1f}" y="478" width="{tramo:.1f}" height="4" rx="2" fill="{SUAVE}" fill-opacity=".3"/>'
                      f'<rect class="t t{i}" x="{x:.1f}" y="478" width="{tramo:.1f}" height="4" rx="2" fill="{CORAL}"/>')
    svg(fichero, t["titulo"], t["desc"], CSS, "".join(cuerpo) + "".join(barras))


if __name__ == "__main__":
    for fichero, textos in IDIOMAS.items():
        dibuja(fichero, textos)
