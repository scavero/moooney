# /// script
# requires-python = ">=3.12"
# dependencies = ["fonttools", "brotli"]
# ///
"""Genera la portada animada del README en cada idioma, docs/img/portada*.svg: uv run docs/img/portada.py

Cuenta qué es moooney sin leer nada más, con la «o» coral del logo de protagonista: sale de la palabra, descifra el extracto,
recorre el saldo hasta fin de mes, contesta dentro de casa y vuelve a su sitio. Todo lo que se ve es inventado.
Los textos van como trazos: dentro de una imagen, GitHub no carga fuentes.
"""

import re
from functools import cache
from pathlib import Path

from fontTools.pens.boundsPen import BoundsPen
from fontTools.pens.svgPathPen import SVGPathPen
from fontTools.svgLib.path import parse_path
from fontTools.ttLib import TTFont
from fontTools.varLib.instancer import instantiateVariableFont

RAIZ = Path(__file__).resolve().parents[2]
FONDO, PAPEL, SUAVE, MENTA, CORAL = "#0e3b2e", "#ffffff", "#b7cbc1", "#7fcfae", "#ff6b4a"
CASA, GRIS = "#154b3b", "#5f7a6e"
ANCHO, ALTO, MARGEN, CICLO = 1000, 520, 56, 20  # CICLO, en segundos
FUENTES = {"titulo": ("fraunces", 300), "texto": ("work-sans", 400), "codigo": ("work-sans", 500)}
LOGO_X, LOGO_Y, LOGO_K = MARGEN - 6, 95, 1.3

IDIOMAS = {
    "portada.svg": {
        "banco": "Esto es lo que dice tu banco.",
        "claro": "Esto es lo que significa.",
        "filas": [("COMPRA 4B*0098 SUPLAPLAZA 28", "La Plaza", "Supermercado", "−43,20 €"),
                  ("RCBO SEPA 00312 LUZNRT COM", "Luznorte", "9 € más que en mayo", "−61,80 €"),
                  ("ABONO NOM 0626 REF 88120", "Nómina", "Ingreso", "+1.850,00 €"),
                  ("TRJ SQ*BARLAESQ 4471 ES", "Bar La Esquina", "Restaurantes", "−18,50 €")],
        "mes": "Sabe cómo acabarás el mes.",
        "hoy": "Hoy", "fin": "1.284 €", "dia": "el día 30",
        "casa": "Pregúntale. La IA trabaja en tu casa.",
        "pregunta": "¿Cuánto llevo en restaurantes?",
        "respuesta": "148 €. Son 21 € menos que en mayo.",
        "frase": ("Tus cuentas, claras.", "Tus datos no salen de casa.", "Gratis y de código abierto."),
        "titulo": "moooney: tus cuentas, claras, y tus datos en casa",
        "desc": "moooney lee el extracto del banco y dice en qué se va el dinero, prevé cómo acabará el mes y contesta preguntas "
                "con una IA que funciona en tu ordenador. Es gratis y de código abierto.",
    },
    "portada-en.svg": {
        "banco": "This is what your bank says.",
        "claro": "This is what it means.",
        "filas": [("CRD 0098 LAPLAZASPRMKT 28", "La Plaza", "Groceries", "−€43.20"),
                  ("DD SEPA 00312 NRTHLGHT EN", "Northlight", "€9 more than in May", "−€61.80"),
                  ("BGC SAL 0626 REF 88120", "Salary", "Income", "+€1,850.00"),
                  ("POS SQ*THECRNR 4471 GB", "The Corner", "Eating out", "−€18.50")],
        "mes": "Know how your month ends.",
        "hoy": "Today", "fin": "€1,284", "dia": "on the 30th",
        "casa": "Ask it. The AI works in your home.",
        "pregunta": "How much on eating out?",
        "respuesta": "€148. That is €21 less than in May.",
        "frase": ("Your money, made clear.", "Your bank data stays home.", "Free and open source."),
        "titulo": "moooney: your money made clear, your data at home",
        "desc": "moooney reads your bank statement and tells you where the money goes, forecasts how your month ends and answers "
                "questions with an AI that runs on your own computer. Free and open source.",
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
          derecha: bool = False, hasta: float = ANCHO - MARGEN + 5) -> str:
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
    x -= avance * k / 2 if centro else avance * k if derecha else 0
    assert x + avance * k <= hasta, f"no cabe: {s}"
    return f'<g fill="{color}" transform="translate({x:.1f} {y}) scale({k:.4f} {-k:.4f})">{"".join(usos)}</g>'


def ancho(s: str, tam: float, estilo: str = "texto") -> float:
    glifos, mapa, em = fuente(estilo)
    return sum(glifos[mapa[ord(c)]].width for c in s) * tam / em


def svg(fichero: str, titulo: str, desc: str, css: str, cuerpo: str) -> None:
    """El `id` es para el botón «Parar» de la página de presentación: con `#quieta` en la dirección, la imagen no se mueve."""
    trazos = "".join(f'<path id="{k}" d="{d}"/>' for k, d in defs.items() if d)
    (RAIZ / "docs/img" / fichero).write_text(
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{ANCHO}" height="{ALTO}" viewBox="0 0 {ANCHO} {ALTO}" id="quieta" role="img" aria-labelledby="t d"><title id="t">{titulo}</title>'
        f'<desc id="d">{desc}</desc>'
        f'<style>{css.replace(chr(10), "")}</style><defs>{trazos}</defs><rect width="{ANCHO}" height="{ALTO}" rx="20" fill="{FONDO}"/>{cuerpo}</svg>\n')


class Pelicula:
    """Todas las piezas comparten un reloj de CICLO segundos: cada una dice qué es en cada instante."""

    def __init__(self) -> None:
        self.css: list[str] = []

    def anima(self, dentro: str, *claves: tuple[float, str], extra: str = "") -> str:
        """`claves`: (segundo, propiedades). Antes de la primera y después de la última, se queda como están."""
        n = f"k{len(self.css)}"
        claves = ((0, claves[0][1]), *claves, (CICLO, claves[-1][1]))
        self.css.append(f"@keyframes {n}{{" + "".join(f"{100 * s / CICLO:.2f}%{{{p}}}" for s, p in claves) + "}"
                        + f".{n}{{animation-name:{n}}}")
        return f'<g class="k {n}"{extra}>{dentro}</g>'

    def entre(self, dentro: str, desde: float, hasta: float, clase: str = "", fundido: float = 0.3) -> str:
        """Visible solo entre dos instantes. `clase`: qué hacer con ella cuando no hay movimiento."""
        o0, o1 = "opacity:0", "opacity:1"
        return self.anima(dentro, (desde, o0), (desde + fundido, o1), (hasta - fundido, o1), (hasta, o0), extra=clase or ' data-q=""')


def bordes(d: str) -> tuple[float, float, float, float]:
    pluma = BoundsPen(None)
    parse_path(d, pluma)
    return pluma.bounds


# ---- el guion, en segundos
SUELTA, LEE, MES, PREGUNTA, VUELVE = 2.6, 4.0, 8.2, 12.0, 16.0
FILA, ALTO_FILA = 176, 74
# el saldo del mes: (x, y); a partir de HOY es previsión
SALDO = [(56, 318), (130, 336), (185, 330), (240, 372), (300, 388), (352, 236), (415, 252), (470, 290), (530, 300),
         (600, 326), (660, 318), (715, 352), (775, 346), (830, 330)]
HOY = 8


def dibuja(fichero: str, t: dict) -> None:
    defs.clear()
    p = Pelicula()
    claro, coral = re.findall(r' d="([^"]+)"', (RAIZ / "docs/img/logo-oscuro.svg").read_text("utf-8"))
    izq, abajo, der, arriba = bordes(coral)
    cx, cy = (izq + der) / 2, (abajo + arriba) / 2
    trazos = re.findall(r"M[^M]+", claro)
    moo = [c for c in trazos if bordes(c)[0] < izq]
    ney = "".join(c for c in trazos if bordes(c)[0] >= izq)
    oes = [bordes(c)[0] for c in moo if abs(bordes(c)[2] - bordes(c)[0] - (der - izq)) < 1]
    paso, extra = izq - max(oes), 6
    assert LOGO_X + LOGO_K * (bordes(ney)[2] + extra * paso) <= ANCHO - MARGEN + 5, "el logo estirado no cabe"
    casa = (LOGO_X + LOGO_K * cx, LOGO_Y + LOGO_K * cy)  # el sitio de la «o» en el logo

    def goma(n: int) -> list[tuple[float, float]]:
        d = n * paso
        return [(0.4, 0), (1.4, d), (1.7, d), (2.0, -0.035 * d), (2.15, 0.015 * d), (2.3, 0)]

    suave, fuerte = "animation-timing-function:cubic-bezier(.5,0,.2,1)", "animation-timing-function:cubic-bezier(.3,0,.1,1)"

    def estira(dentro: str, n: int) -> str:
        return p.anima(dentro, *((s, f"transform:translateX({d:.1f}px);{fuerte}") for s, d in goma(n)))

    # 1 y 5. el logo: se estira, suelta la «o» y al final la recibe
    copias = "".join(estira(f'<path fill="{PAPEL}" stroke="{FONDO}" stroke-width="3" paint-order="stroke" d="{coral}"/>', n) for n in range(extra))
    copias = p.anima(copias, (0.4, "opacity:0"), (0.45, "opacity:1"), (1.95, "opacity:1"), (2.0, "opacity:0"), extra=' data-q=""')
    letras = f'<path fill="{PAPEL}" d="{"".join(moo)}"/>' + copias + estira(f'<path fill="{PAPEL}" d="{ney}"/>', extra)
    logo = p.anima(f'<g transform="translate({LOGO_X} {LOGO_Y}) scale({LOGO_K})">{letras}</g>',
                   (SUELTA, "opacity:1"), (SUELTA + 0.4, "opacity:0"), (VUELVE + 0.4, "opacity:0"), (VUELVE + 0.9, "opacity:1"))
    frases = "".join(
        p.anima(texto(MARGEN, 300 + 52 * i, linea, 40, color=PAPEL if i < 2 else MENTA),
                (SUELTA, "opacity:1"), (SUELTA + 0.3, "opacity:0"), (VUELVE + 0.8 + 0.3 * i, "opacity:0"), (VUELVE + 1.2 + 0.3 * i, "opacity:1"))
        for i, linea in enumerate(t["frase"]))

    def titular(s: str, desde: float, hasta: float) -> str:
        return p.entre(texto(MARGEN - 2, 104, s, 54, "titulo"), desde, hasta)

    # 2. el extracto: la «o» baja por las filas y cada una se entiende a su paso
    pasa = [LEE + 1.0 + 0.55 * i for i in range(4)]
    filas = f'<rect x="{MARGEN}" y="{FILA - 24}" width="{ANCHO - 2 * MARGEN}" height="{4 * ALTO_FILA + 16}" rx="16" fill="{PAPEL}"/>'
    colores = (MENTA, CORAL, FONDO, MENTA)
    for i, (jerga, nombre, que, cuanto) in enumerate(t["filas"]):
        y = FILA + i * ALTO_FILA + 29
        s = pasa[i]
        if i:
            filas += f'<path d="M{MARGEN + 24} {y - 45}H{ANCHO - MARGEN - 24}" stroke="{FONDO}" stroke-opacity=".12"/>'
        filas += p.anima(texto(MARGEN + 78, y, jerga, 27, "codigo", GRIS), (s, "opacity:1"), (s + 0.15, "opacity:0"))
        aviso = que[0].isdigit() or que[1:2].isdigit()
        filas += p.anima(
            f'<circle cx="{MARGEN + 42}" cy="{y - 9}" r="11" fill="{colores[i]}"/>'
            + texto(MARGEN + 78, y, nombre, 31, "codigo", FONDO) + texto(410, y, que, 27, color="#c23c1e" if aviso else GRIS),
            (s, "opacity:0;transform:translateX(-10px)"), (s + 0.3, "opacity:1;transform:none"))
        filas += texto(ANCHO - MARGEN - 24, y, cuanto, 29, "codigo", FONDO, derecha=True)
    leido = pasa[-1] + 0.1
    extracto = (titular(t["banco"], SUELTA + 0.4, leido) + titular(t["claro"], leido, MES)
                + p.entre(filas, SUELTA + 0.4, MES))

    # 3. el saldo: la «o» lo recorre, de lo que ha pasado a lo que va a pasar
    ini, fin = MES + 0.7, MES + 2.6
    tiempo = [ini + (fin - ini) * (x - SALDO[0][0]) / (SALDO[-1][0] - SALDO[0][0]) for x, _ in SALDO]

    def linea(puntos: list[tuple[int, int]], resto: str) -> str:
        return f'<path d="M{"L".join(f"{x} {y}" for x, y in puntos)}" fill="none" stroke-width="6" stroke-linejoin="round" stroke-linecap="round" {resto}/>'

    futuro = SALDO[HOY:]
    banda = "M" + "L".join(f"{x} {y - 4 * i}" for i, (x, y) in enumerate(futuro)) + "L" + "L".join(
        f"{x} {y + 4 * i}" for i, (x, y) in reversed(list(enumerate(futuro)))) + "Z"
    telon = p.anima(f'<rect x="{SALDO[0][0]}" y="150" width="{ANCHO - SALDO[0][0] - 8}" height="330" fill="{FONDO}"/>',
                    (ini, "transform:none"), (fin, f"transform:translateX({SALDO[-1][0] - SALDO[0][0]}px)"),
                    (fin + 0.02, f"transform:translateX({ANCHO}px)"), extra=' data-q=""')
    x, y = SALDO[HOY]
    grafica = (
        f'<path d="M{MARGEN} 440H{ANCHO - MARGEN}" stroke="{SUAVE}" stroke-opacity=".35" stroke-width="2"/>'
        + f'<path d="{banda}" fill="{MENTA}" fill-opacity=".2"/>'
        + f'<path d="M{x} 190V440" stroke="{SUAVE}" stroke-width="2" stroke-dasharray="2 7" stroke-linecap="round"/>'
        + linea(SALDO[:HOY + 1], f'stroke="{PAPEL}"') + linea(futuro, f'stroke="{MENTA}" stroke-dasharray="1 13"')
        + texto(x, 474, t["hoy"], 26, color=SUAVE, centro=True) + telon
        + p.anima(texto(ANCHO - MARGEN, 218, t["fin"], 72, "titulo", derecha=True) + texto(ANCHO - MARGEN, 258, t["dia"], 28, color=SUAVE, derecha=True),
                  (fin, "opacity:0;transform:translateY(12px)"), (fin + 0.35, "opacity:1;transform:none")))
    mes = titular(t["mes"], MES, PREGUNTA) + p.entre(grafica, MES, PREGUNTA)

    # 4. la casa: pregunta y respuesta, dentro
    contesta = PREGUNTA + 1.9
    globo = '<rect x="{}" y="{}" width="{}" height="68" rx="{}" fill="{}"/>'
    a1, a2 = ancho(t["pregunta"], 31) + 52, ancho(t["respuesta"], 31) + 52
    dentro = (
        f'<path d="M118 250L500 146L882 250V482H118Z" fill="{CASA}"/><path d="M74 262L500 146L926 262M118 250V482H882V250" fill="none" stroke="{MENTA}" stroke-width="5" stroke-linejoin="round" stroke-linecap="round"/>'
        + p.anima(globo.format(846 - a1, 262, a1, 24, MENTA) + texto(846 - a1 + 26, 307, t["pregunta"], 31, color=FONDO),
                  (PREGUNTA + 0.6, "opacity:0;transform:translateY(12px)"), (PREGUNTA + 0.9, "opacity:1;transform:none"))
        + p.anima(globo.format(222, 366, a2, 24, PAPEL) + texto(248, 411, t["respuesta"], 31, color=FONDO),
                  (contesta, "opacity:0;transform:translateX(-12px)"), (contesta + 0.3, "opacity:1;transform:none")))
    assert 222 + a2 <= 860, "la respuesta no cabe en casa"
    hogar = titular(t["casa"], PREGUNTA, VUELVE + 0.4) + p.entre(dentro, PREGUNTA, VUELVE + 0.4)

    # la «o», de principio a fin
    def en(s: float, x: float, y: float, k: float, ritmo: str = suave) -> tuple[float, str]:
        return s, f"transform:translate({x:.1f}px,{y:.1f}px) scale({k});{ritmo}"

    recto = "animation-timing-function:linear"
    margen = MARGEN + 42
    viaje = [en(s, casa[0] + LOGO_K * d, casa[1], LOGO_K, fuerte) for s, d in goma(extra)]
    viaje += [en(SUELTA, *casa, LOGO_K), en(SUELTA + 0.9, margen, FILA - 40, 0.62)]
    viaje += [en(s, margen, FILA + i * ALTO_FILA + 20, 0.62) for i, s in enumerate(pasa)]
    viaje += [en(leido + 0.5, margen, FILA + 4 * ALTO_FILA + 20, 0.62), en(MES, margen, FILA + 4 * ALTO_FILA + 20, 0.62)]
    viaje += [en(s, x, y, 0.62, recto) for s, (x, y) in zip(tiempo, SALDO, strict=True)]
    viaje += [en(PREGUNTA, *SALDO[-1], 0.62), en(PREGUNTA + 0.8, 176, 400, 0.8)]
    viaje += [en(contesta - 0.75, 176, 400, 0.8), en(contesta - 0.5, 176, 384, 0.8), en(contesta - 0.25, 176, 400, 0.8)]
    viaje += [en(VUELVE, 176, 400, 0.8), en(VUELVE + 0.8, *casa, LOGO_K)]
    o = p.anima(f'<path fill="{CORAL}" transform="translate({-cx:.2f} {-cy:.2f})" d="{coral}"/>', *viaje,
                extra=f' style="transform:translate({casa[0]:.1f}px,{casa[1]:.1f}px) scale({LOGO_K})"')

    css = (f".k{{animation:x {CICLO}s linear infinite both}}" + "".join(p.css)
           # sin movimiento queda el final: el logo y lo que es
           + "@media(prefers-reduced-motion:reduce){.k{animation:none}[data-q]{display:none}}:target .k{animation:none}:target [data-q]{display:none}")
    svg(fichero, t["titulo"], t["desc"], css, extracto + mes + hogar + logo + frases + o)


if __name__ == "__main__":
    for fichero, textos in IDIOMAS.items():
        dibuja(fichero, textos)
