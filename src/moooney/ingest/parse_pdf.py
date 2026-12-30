"""«Extracto de cuentas personales» del Santander en PDF: lo que da el banco para fechas antiguas.

Es un listado de impresora con texto seleccionable. Cada movimiento lleva fecha de operación (solo el
primero del día), de valor y contable, código, concepto (sigue en la línea de abajo si no cabe), importe con
D (debe) o H (haber) y, a veces, el saldo. No hay celdas, así que nada se da por bueno sin comprobarlo: desde
el saldo inicial se suma cada importe y tiene que salir cada saldo impreso. Si no, ParseError.
"""

import re

from moooney.idioma import _, ngettext
from moooney.ingest.banks import clean_concept
from moooney.ingest.letras_pdf import MAX_LETRAS, abre, lineas_pdf
from moooney.ingest.parse_santander import (
    HeaderError,
    InspectResult,
    ParseError,
    parse_date_value,
)

_DIA = r"\d{2}-\d{2}-\d{2}"
_IMPORTE = r"(\d{1,3}(?:\.\d{3})*,\d{2})\s?([DH])"
MOVIMIENTO = re.compile(rf"\s*\d?\s*(?:({_DIA})\s+)?({_DIA})\s+({_DIA})\s+(?:\d{{1,4}}\s+)?(?:\d+\s{{2,}})?(?=\S)")
COLA = re.compile(rf"\s{_IMPORTE}(?:\s+{_IMPORTE})?\s*$")
CUENTA = re.compile(r"^\s*\d?\s*CUENTA\s*:\s*(?:ES)?(\d[\d ./-]*)", re.M)
MARGEN = 3  # columnas que puede bailar el concepto al sacar el texto


def _centimos(importe: str, signo: str) -> int:
    n = int(re.sub(r"\D", "", importe))
    return -n if signo == "D" else n


def _iso(dia: str) -> str:
    d, m, a = dia.split("-")
    return parse_date_value(f"{d}/{m}/20{a}")


def _paginas(content: bytes) -> list[str]:
    try:
        paginas: list[str] = []
        for p in abre(content).pages:
            paginas.append(p.extract_text(extraction_mode="layout"))
            if sum(map(len, paginas)) > MAX_LETRAS:  # rellena los huecos con espacios: una letra muy lejos ocupa miles
                raise ParseError(_("el PDF es demasiado grande para ser un extracto"))
        return paginas
    except ParseError:
        raise
    except Exception:  # un PDF roto falla de muchas formas, y el detalle podría llevar texto del extracto
        raise ParseError(_("el PDF está dañado; descárgalo otra vez del banco")) from None


def inspect_pdf(content: bytes) -> InspectResult:
    if "EXTRACTODECUENTASPERSONALES" not in "".join(p.texto for ln in lineas_pdf(content) for p in ln.palabras):  # esto ya pone los topes
        raise HeaderError(_("el PDF no es un «Extracto de cuentas personales» del Santander"))
    paginas = _paginas(content)
    todo = "\n".join(paginas)
    cuenta = re.sub(r"\D", "", m[1]) if (m := CUENTA.search(todo)) else ""
    if len(cuenta) < 4:
        raise ParseError(_("no encuentro el número de la cuenta en el PDF"))

    movs: list[dict] = []
    saldo: int | None = None
    dia, contable, columna, sin_comprobar = "", "", -1, 0
    for n, pagina in enumerate(paginas, start=1):
        en_tabla = False
        for linea in pagina.splitlines():
            junta = re.sub(r"\s", "", linea).upper()
            cola = COLA.search(linea)
            impreso = None
            if m := MOVIMIENTO.match(linea):
                if saldo is None:
                    raise ParseError(_("hay movimientos antes del saldo inicial (página {n})", n=n))
                if not cola:
                    raise ParseError(_("hay un movimiento sin importe (página {n})", n=n))
                en_tabla, columna = True, m.end()
                if m[1]:
                    dia = _iso(m[1])
                elif m[3] != contable:
                    dia = _iso(m[3])
                contable = m[3]
                importe = _centimos(cola[1], cola[2])
                saldo += importe
                sin_comprobar += 1
                movs.append({"date": dia, "value_date": _iso(m[2]), "concept": linea[m.end():cola.start()].strip(),
                             "amount": importe / 100, "balance": saldo / 100, "account": f"****{cuenta[-4:]}"})
                impreso = _centimos(cola[3], cola[4]) if cola[3] else None
            elif cola and re.match(r"\d?SALDO", junta):
                impreso, columna = _centimos(cola[1], cola[2]), -1  # lo que venga debajo no es de ningún concepto
                saldo = impreso if saldo is None else saldo
            elif "IMPORTEMVTOS" in junta:
                en_tabla = True
            elif en_tabla and junta and not cola and columna >= 0 and abs(len(linea) - len(linea.lstrip()) - columna) <= MARGEN:
                movs[-1]["concept"] += " " + linea.strip()
            if impreso is not None:
                if impreso != saldo:
                    raise ParseError(_("los saldos no cuadran en la página {n}: hay algún movimiento que no sé leer", n=n))
                sin_comprobar = 0
    if saldo is None:
        raise ParseError(_("no encuentro el saldo inicial en el PDF"))
    if sin_comprobar:
        raise ParseError(ngettext("el último movimiento no lleva un saldo con el que comprobarlo",
                                  "los últimos {n} movimientos no llevan un saldo con el que comprobarlos", sin_comprobar))
    for x in movs:
        x["concept"] = clean_concept(x["concept"])
    return InspectResult(sheet_name=f"PDF de {len(paginas)} páginas", header_row=1, account_found=True, moneda="EUR", moneda_escrita="EUR",
                         movs=movs)
