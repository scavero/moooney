# /// script
# requires-python = ">=3.12"
# dependencies = ["fonttools", "brotli"]
# ///
"""Genera las animaciones cortas que separan los apartados del README, docs/img/tira-*.svg: uv run docs/img/tiras.py

Las protagoniza la «o» del logo y no llevan texto: valen para todos los idiomas. Sin animación se ve el final.
"""

import math
import re

from fontTools.pens.boundsPen import BoundsPen
from fontTools.svgLib.path import parse_path
from portada import ANCHO, CORAL, FONDO, MARGEN, MENTA, PAPEL, RAIZ, SUAVE

ALTO, CICLO = 132, 9
LETRA = re.findall(r' d="([^"]+)"', (RAIZ / "docs/img/logo-oscuro.svg").read_text("utf-8"))[1]
pluma = BoundsPen(None)
parse_path(LETRA, pluma)
X0, Y0, X1, Y1 = pluma.bounds


def o(color: str, alto: float, clase: str = "") -> str:
    """La «o» coral del logo, centrada en el (0, 0)."""
    k = alto / (Y1 - Y0)
    return f'<g class="{clase}"><path fill="{color}" transform="scale({k:.3f}) translate({-(X0 + X1) / 2:.2f} {-(Y0 + Y1) / 2:.2f})" d="{LETRA}"/></g>'


def fotogramas(nombre: str, pasos: list[tuple[float, str]]) -> str:
    """`pasos`: (segundo, estilo). Al 100 % se queda el último."""
    return f"@keyframes {nombre}{{" + "".join(f"{100 * s / CICLO:.2f}%{{{e}}}" for s, e in pasos) + f"100%{{{pasos[-1][1]}}}}}"


def rueda(x: float, y: float, giro: float) -> str:
    return f"transform:translate({x:.1f}px,{y:.1f}px) rotate({giro:.0f}deg)"


def saldo() -> tuple[str, str]:
    """La «o» rueda por el saldo; al pasar de hoy, la línea sigue a trazos hasta el fin de mes."""
    radio, hoy, fin = 17, 600, ANCHO - MARGEN - 20

    def y(x: float) -> float:
        t = (x - MARGEN) / (fin - MARGEN)
        return 84 - 22 * math.sin(2 * math.pi * 1.5 * t + 0.5) - 10 * math.sin(2 * math.pi * 3.5 * t)

    def linea(a: float, b: float) -> str:
        return "M" + "L".join(f"{x:.1f} {y(x):.1f}" for x in (a + (b - a) * i / 80 for i in range(81)))

    pasos, dura = [], 5.5
    for i in range(61):
        x = MARGEN + (fin - MARGEN) * i / 60
        pend = (y(x + 1) - y(x - 1)) / 2
        n = math.hypot(1, pend)  # apoyada en la línea, no centrada en ella
        pasos.append((0.4 + dura * i / 60, rueda(x + pend / n * radio, y(x) - radio / n - 2, (x - fin) / radio * 57.3)))
    pasos.insert(0, (0, pasos[0][1]))
    css = (fotogramas("r", pasos) + fotogramas("tapa", [(0, "transform:none"), (0.4, "transform:none"), (0.4 + dura, f"transform:translateX({fin - MARGEN}px)")])
           + fotogramas("aro", [(0, "opacity:0;transform:scale(1)"), (5.9, "opacity:0;transform:scale(1)"), (6, "opacity:.9;transform:scale(1)"), (7, "opacity:0;transform:scale(2.6)")])
           + f".r{{{pasos[-1][1]};animation:r {CICLO}s linear infinite}}.tapa{{transform:translateX({fin - MARGEN}px);animation:tapa {CICLO}s linear infinite}}"
           f".aro{{opacity:0;transform-box:fill-box;transform-origin:center;animation:aro {CICLO}s ease-out infinite}}")
    fx, fy = pasos[-1][1].split("(")[1].split(")")[0].replace("px", "").split(",")
    return css, (f'<path d="{linea(MARGEN, hoy)}" fill="none" stroke="{MENTA}" stroke-width="4" stroke-linecap="round"/>'
                 f'<path d="{linea(hoy + 12, fin)}" fill="none" stroke="{MENTA}" stroke-width="4" stroke-linecap="round" stroke-dasharray="2 11"/>'
                 f'<rect class="tapa" x="{MARGEN}" y="10" width="{ANCHO}" height="{ALTO - 20}" fill="{FONDO}"/>'
                 f'<circle class="aro" cx="{fx}" cy="{fy}" r="{radio}" fill="none" stroke="{CORAL}" stroke-width="3"/>{o(CORAL, 2 * radio, "r")}')


def reparto() -> tuple[str, str]:
    """Los movimientos llegan revueltos, pasan por la «o» y salen cada uno a su sitio."""
    centro, medio, css, cuerpo = ANCHO / 2, ALTO / 2, "", ""
    carriles = [(medio - 34, PAPEL), (medio, MENTA), (medio + 34, CORAL)]
    llenos = [0.0, 0.0, 0.0]
    for i, (c, largo) in enumerate(zip([1, 0, 2, 1, 2, 0, 1, 1, 0, 2, 1, 0], [64, 48, 92, 52, 44, 84, 60, 46, 62, 72, 80, 54], strict=True)):
        y, color = carriles[c]
        x, sale = centro + 110 + llenos[c], 0.3 + 0.42 * i
        llenos[c] += largo + 8
        entra = medio + [-30, 18, -8, 34, -22, 8][i % 6]
        fuera = f"transform:translate({-20 - largo - x:.0f}px,{entra - y:.0f}px);fill:{SUAVE}"
        boca = f"transform:translate({centro - largo / 2 - x:.0f}px,{medio - y:.0f}px) scaleX(.3)"
        css += fotogramas(f"b{i}", [(0, fuera), (sale, fuera), (sale + 1.1, f"{boca};fill:{SUAVE}"), (sale + 1.15, f"{boca};fill:{color}"), (sale + 1.8, f"transform:none;fill:{color}")])
        css += f".b{i}{{animation:b{i} {CICLO}s ease-in-out infinite}}"
        cuerpo += f'<rect class="b{i} b" x="{x:.0f}" y="{y - 7:.0f}" width="{largo}" height="14" rx="7" fill="{color}"/>'
    late = [(0, "transform:none")] + [(1.4 + 0.42 * i + d, f"transform:scale({k})") for i in range(12) for d, k in ((-0.14, 1), (0.02, 1.09), (0.22, 1))]
    css += fotogramas("late", late) + f".b{{transform-box:fill-box;transform-origin:center}}.late{{animation:late {CICLO}s ease-in-out infinite}}"
    return css, f'{cuerpo}<g transform="translate({centro:.0f} {medio:.0f})"><circle r="38" fill="{FONDO}"/>{o(CORAL, 88, "late")}</g>'


def dos_veces() -> tuple[str, str]:
    """La misma cifra por dos caminos: las dos «oes» se encuentran y son una."""
    centro, medio, radio = ANCHO / 2, ALTO / 2, 42
    lejos = centro - MARGEN - radio
    giro = lejos / radio * 57.3
    vuelve = "opacity:0"
    css = "".join(
        fotogramas(n, [(0, f"{rueda(s * lejos, 0, s * giro)};opacity:0"), (0.4, f"{rueda(s * lejos, 0, s * giro)};opacity:1"), (3, f"{rueda(0, 0, 0)};opacity:1"), (3.3, f"{rueda(0, 0, 0)};{vuelve}")])
        + f".{n}{{opacity:0;animation:{n} {CICLO}s cubic-bezier(.5,0,.3,1) infinite}}" for n, s in (("iz", -1), ("de", 1)))
    css += (fotogramas("una", [(0, "opacity:0;transform:none"), (2.9, "opacity:0;transform:none"), (3.05, "opacity:1;transform:scale(1.18)"), (3.6, "opacity:1;transform:none")])
            + fotogramas("aro", [(0, "opacity:0;transform:none"), (3, "opacity:0;transform:none"), (3.05, "opacity:.9;transform:none"), (4.4, "opacity:0;transform:scale(2.4)")])
            + f".una{{animation:una {CICLO}s ease-out infinite}}.aro{{opacity:0;animation:aro {CICLO}s ease-out infinite}}"
            + fotogramas("via", [(0, "transform:scaleX(0)"), (0.4, "transform:scaleX(0)"), (3, "transform:none")])
            + f".via{{transform-box:fill-box;animation:via {CICLO}s cubic-bezier(.5,0,.3,1) infinite}}")
    vias = "".join(f'<rect class="via" style="transform-origin:{lado}" x="{x:.0f}" y="{medio - 2:.0f}" width="{lejos - radio - 14:.0f}" height="4" rx="2" fill="{c}"/>'
                   for lado, x, c in (("0 50%", MARGEN + radio, PAPEL), ("100% 50%", centro + radio + 14, MENTA)))
    return css, (f'{vias}<g transform="translate({centro:.0f} {medio:.0f})">{o(PAPEL, 2 * radio, "iz")}{o(MENTA, 2 * radio, "de")}'
                 f'<circle class="aro" r="{radio}" fill="none" stroke="{CORAL}" stroke-width="3"/>{o(CORAL, 2 * radio, "una")}</g>')


if __name__ == "__main__":
    for nombre, (css, cuerpo) in {"saldo": saldo(), "reparto": reparto(), "dos-veces": dos_veces()}.items():
        # cada vuelta se apaga y se enciende: así no se ve el salto
        css += (fotogramas("vuelta", [(0, "opacity:0"), (0.3, "opacity:1"), (CICLO - 0.5, "opacity:1"), (CICLO - 0.05, "opacity:0")])
                + f".vuelta{{animation:vuelta {CICLO}s linear infinite}}@media(prefers-reduced-motion:reduce){{*{{animation:none!important}}}}")
        (RAIZ / f"docs/img/tira-{nombre}.svg").write_text(
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{ANCHO}" height="{ALTO}" viewBox="0 0 {ANCHO} {ALTO}" aria-hidden="true"><style>{css}</style>'
            f'<clipPath id="c"><rect width="{ANCHO}" height="{ALTO}" rx="20"/></clipPath><rect width="{ANCHO}" height="{ALTO}" rx="20" fill="{FONDO}"/>'
            f'<g clip-path="url(#c)"><g class="vuelta">{cuerpo}</g></g></svg>\n', encoding="utf-8")
