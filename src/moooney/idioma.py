"""El idioma en que se escribe la aplicación: los textos, los números y las fechas.

El castellano es el texto del propio código, y cada frase es la clave de su traducción: sin traducir, sale en castellano. Un idioma
nuevo es una carpeta con su catálogo (`idiomas/<código>/LC_MESSAGES/moooney.po`), sin tocar código; cómo escribe cifras y fechas lo
sabe Babel. Se elige en Ajustes (`MOOONEY_IDIOMA`) y vale para toda la instalación, también para los trabajos y la vigilancia.

`_` y `ngettext` son los nombres que busca Babel para sacar las frases. Los huecos van entre llaves: `_("Día {n}", n=3)`.
"""

import os
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import date
from functools import lru_cache
from pathlib import Path

CARPETA = Path(__file__).resolve().parent / "idiomas"
VARIABLE = "MOOONEY_IDIOMA"
CASTELLANO = "es"
MESES = ("enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre")
DIAS = ("lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo")

_puesto: ContextVar[str | None] = ContextVar("idioma", default=None)


@lru_cache
def disponibles() -> dict[str, str]:
    """{código: nombre en su propio idioma}, con el castellano primero."""
    from babel import Locale

    codigos = sorted(p.parent.parent.name for p in CARPETA.glob("*/LC_MESSAGES/moooney.po"))
    return {c: Locale.parse(c).get_display_name(c).capitalize() for c in (CASTELLANO, *codigos)}


def actual() -> str:
    if puesto := _puesto.get():
        return puesto
    codigo = os.environ.get(VARIABLE) or CASTELLANO
    return codigo if codigo == CASTELLANO or codigo in disponibles() else CASTELLANO


def usa(codigo: str) -> None:
    """Para lo que queda de esta petición."""
    _puesto.set(codigo)


def del_navegador(accept_language: str) -> str | None:
    """El que prefiere el navegador («en-GB,en;q=0.9,es;q=0.8») de los que hay, o None."""
    pedidos = []
    for trozo in accept_language.split(","):
        codigo, _punto, q = trozo.strip().partition(";")
        try:
            pedidos.append((-float(q.strip().removeprefix("q=") or 1), codigo.split("-")[0].strip().lower()))
        except ValueError:
            continue
    return next((c for q, c in sorted(pedidos, key=lambda p: p[0]) if q < 0 and c in disponibles()), None)


def para_un_modelo() -> str:
    """«español», «inglés»: el idioma puesto, dicho en castellano, que es en lo que van las instrucciones de los modelos."""
    from babel import Locale

    return Locale.parse(actual()).get_display_name(CASTELLANO)


@contextmanager
def escribe_en(codigo: str) -> Iterator[None]:
    """Otro idioma para lo que se haga dentro. También vale de decorador: lo que lee un modelo, y las cifras que se
    le comprueban, van en castellano aunque la página vaya en otro."""
    antes = _puesto.set(codigo)
    try:
        yield
    finally:
        _puesto.reset(antes)


@lru_cache
def _catalogo(codigo: str):
    from babel.messages.pofile import read_po

    with (CARPETA / codigo / "LC_MESSAGES" / "moooney.po").open("rb") as f:
        return read_po(f, locale=codigo)


@lru_cache
def _traducciones(codigo: str):
    from io import BytesIO

    from babel.messages.mofile import write_mo
    from babel.support import Translations

    mo = BytesIO()
    write_mo(mo, _catalogo(codigo))
    mo.seek(0)
    return Translations(mo)


def _(texto: str, /, **huecos) -> str:
    if (codigo := actual()) != CASTELLANO:
        texto = _traducciones(codigo).gettext(texto)
    return texto.format(**huecos) if huecos else texto


def ngettext(uno: str, varios: str, n: int, /, **huecos) -> str:
    """La frase que toca para `n`, que ya va en el hueco `{n}` con su separador de miles."""
    if (codigo := actual()) != CASTELLANO:
        texto = _traducciones(codigo).ngettext(uno, varios, n)
    else:
        texto = uno if n == 1 else varios
    return texto.format(n=numero(n), **huecos)


def N_(texto: str) -> str:
    """Marca una frase que se guarda ahora y se traduce al enseñarla."""
    return texto


def para_js() -> dict[str, str]:
    """Las frases que escribe el navegador: las que el catálogo saca de algún `.js`."""
    if (codigo := actual()) == CASTELLANO:
        return {}
    return {m.id: m.string for m in _catalogo(codigo) if isinstance(m.id, str) and any(f.endswith(".js") for f, _n in m.locations)}


# ---------- números ----------

@lru_cache
def _formato(codigo: str):
    """(patrón de un entero, separador decimal, si la moneda va delante, si lleva espacio)."""
    from babel import Locale
    from babel.numbers import get_decimal_symbol

    loc = Locale.parse(codigo)
    dinero = loc.currency_formats["standard"].pattern
    return loc.decimal_formats[None].pattern.split(".")[0], get_decimal_symbol(loc), dinero.startswith("¤"), dinero.startswith("¤\u00a0")


def numero(valor: float, decimales: int = 0) -> str:
    """1234.5 → «1.234,5»."""
    if (codigo := actual()) == CASTELLANO:
        return f"{valor:z,.{decimales}f}".translate(str.maketrans(",.", ".,"))
    from babel.numbers import format_decimal

    return format_decimal(round(valor, decimales) + 0.0, _formato(codigo)[0] + ("." + "0" * decimales if decimales else ""), codigo)


def decimal() -> str:
    return "," if (codigo := actual()) == CASTELLANO else _formato(codigo)[1]


def moneda_delante() -> bool:
    return (codigo := actual()) != CASTELLANO and _formato(codigo)[2]


def con_moneda(cifra: str, simbolo: str) -> str:
    """«1.235 €» o «€1,235», con espacio duro donde lleve espacio: la cifra no se separa del símbolo al partir la línea."""
    if not moneda_delante():
        return f"{cifra}\u00a0{simbolo}"
    signo, cifra = ("-", cifra[1:]) if cifra.startswith("-") else ("", cifra)
    return f"{signo}{simbolo}{'\u00a0' if _formato(actual())[3] or simbolo[-1].isalpha() else ''}{cifra}"


def por_ciento(valor: float, decimales: int = 0, signo: bool = False) -> str:
    """5.0 → «5 %» o «5%»; con `signo`, «+5 %»."""
    mas = "+" if signo and round(valor, decimales) > 0 else ""
    if (codigo := actual()) == CASTELLANO:
        return f"{mas}{numero(valor, decimales)}\u00a0%"
    return mas + numero(valor, decimales) + _hueco_pct(codigo) + "%"


@lru_cache
def _hueco_pct(codigo: str) -> str:
    from babel import Locale

    return "\u00a0" if "\u00a0%" in Locale.parse(codigo).percent_formats[None].pattern else ""


# ---------- fechas ----------

def _patron(d: date, esqueleto: str) -> str:
    """La fecha con esas partes, en el orden de cada idioma: «MMMd» → «Oct 6»."""
    from babel.dates import format_skeleton

    return format_skeleton(esqueleto, d, locale=actual())


def nombre_mes(n: int, corto: bool = False) -> str:
    """De 1 a 12: «octubre» u «oct»."""
    if (codigo := actual()) == CASTELLANO:
        return MESES[n - 1][:3] if corto else MESES[n - 1]
    from babel.dates import get_month_names

    return get_month_names("abbreviated" if corto else "wide", "stand-alone", codigo)[n]


def inicial_mes(n: int) -> str:
    return nombre_mes(n)[0].upper()


def mes_y_anio(m: str, corto: bool = False, de: bool = False) -> str:
    """'2026-10' → «octubre 2026» u «oct 26»; con `de`, para ir dentro de una frase, «octubre de 2026»."""
    if actual() == CASTELLANO:
        if de:
            return f"{nombre_mes(int(m[5:7]))} de {m[:4]}"
        return f"{nombre_mes(int(m[5:7]), corto)} {m[2:4] if corto else m[:4]}"
    return _patron(date(int(m[:4]), int(m[5:7]), 1), "yMMM" if corto else "yMMMM")


def dia_y_mes(iso: str, con_anio: bool = False, corto: bool = True) -> str:
    """'2026-10-06' → «6 oct» o «6 oct 2026»; sin `corto`, «6 de octubre» o «6 de octubre de 2026»."""
    if actual() == CASTELLANO:
        de = " " if corto else " de "
        return f"{int(iso[8:10])}{de}{nombre_mes(int(iso[5:7]), corto)}" + (f"{de}{iso[:4]}" if con_anio else "")
    return _patron(date.fromisoformat(iso[:10]), ("y" if con_anio else "") + ("MMM" if corto else "MMMM") + "d")


def dia_de_la_semana(iso: str, con_anio: bool = False) -> str:
    """'2026-10-10' → «Sábado 10 de octubre»."""
    n, resto = date.fromisoformat(iso[:10]).weekday(), dia_y_mes(iso, con_anio, corto=False)
    if (codigo := actual()) == CASTELLANO:
        return f"{DIAS[n].capitalize()} {resto}"
    from babel.dates import get_day_names

    return f"{get_day_names('wide', 'stand-alone', codigo)[n].capitalize()}, {resto}"


def trimestre(n: int, anio: str = "") -> str:
    """«T4 2026»."""
    return _("T{n} {año}", n=n, año=anio) if anio else _("T{n}", n=n)
