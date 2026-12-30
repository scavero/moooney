"""De lo que escribe cualquier banco a la forma en que moooney escribe un concepto.

Las claves de comercio, las reglas y la separación de personas (categorize/normalize.py) leen conceptos con el tipo de
operación delante: «COMPRA EN …», «RECIBO …», «TRANSFERENCIA A FAVOR DE …, CONCEPTO …». Esa es la forma interna, venga
el extracto de donde venga. Aquí se reconoce la operación por la columna de tipo o por cómo empieza el concepto, en los idiomas de la
zona euro más usados. Lo que no se reconoce se queda como lo escribe el banco.
"""

import re

from moooney.categorize.normalize import operation_type
from moooney.ingest.banks import _sin_acentos, clean_concept

_OPERACIONES = [(op, re.compile(rf"\b(?:{palabras})\b")) for op, palabras in (
    ("cajero", r"CAJERO|REINTEGRO|RETIRADA|EFECTIVO|ATM|CASH ?WITHDRAWAL|CASH|GELDAUTOMAT|BARGELD\w*|AUSZAHLUNG|RETRAIT(?: DAB)?|"
               r"PRELIEVO|LEVANTAMENTO|GELDAUTOMAAT|GELDOPNAME"),
    ("recibo", r"RECIBO|ADEUDO|DOMICILIA\w+|DIRECT ?DEBIT|(?:\w+)?LASTSCHRIFT|PRELEVEMENT|PRLV|ADDEBITO DIRETTO|SDD|DEBITO DIRE[TC]T?O|"
               r"INCASSO"),
    ("compra", r"PAGO CON TARJETA|TARJETA|COMPRA|CARD ?PAYMENT|CARD ?PURCHASE|CARD|POS|(?:PAIEMENT |ACHAT )?(?:PAR )?CARTE|CB|"
               r"KARTENZAHLUNG|KARTENUMSATZ|GIROCARD|PAGOBANCOMAT|BETAALAUTOMAAT|PAGAMENTO POS|CARTA"),
    ("transferencia", r"TRANSFERENCIA|TRANSFER|(?:BANK|SEPA) TRANSFER|CREDIT TRANSFER|(?:\w+)?UE?BERWEISUNG|DAUERAUFTRAG|GUTSCHRIFT|"
                      r"VIREMENT|VIR|BONIFICO|OVERSCHRIJVING|OVERBOEKING"),
    ("nomina", r"NOMINA|SALARY|PAYROLL|WAGES|GEHALT|LOHN|SALAIRE|STIPENDIO|SALARIO|ORDENADO|VENCIMENTO|SALARIS"),
    ("comision", r"COMISION|FEE|CHARGES|COMMISSION|GEBUE?HR(?:EN)?|ENTGELT\w*|FRAIS|COMMISSIONE|COMISSAO|KOSTEN"),
)]
_RELLENO = re.compile(r"^(?:(?:\d\d[/.]\d\d|RECUE?|EMIS|SEPA|EN|DE|A FAVOR DE|A|AT|TO|FROM|AN|VON|BEI|CHEZ|PRESSO|VIA|EM|PARA)\b[ :,.-]*)+")


def _limpia(valor: object) -> str:
    return _sin_acentos(clean_concept(valor or ""))


def forma_interna(concepto: object, nombre: object = None, tipo: object = None, importe: float = 0.0, *,
                  tarjeta: bool = False) -> str:
    """`nombre` es la otra parte, si el banco la da en su propia columna; `tipo`, la de clase de movimiento."""
    c, n, t = _limpia(concepto), _limpia(nombre).replace(",", " "), _limpia(tipo).replace("_", " ")
    if c and not n and (operation_type(c) or c.startswith("DEVOLUCION")):
        return c  # ya viene con esa forma
    op = next((o for o, regex in _OPERACIONES if regex.search(t)), None)
    if op is None:
        for o, regex in _OPERACIONES:
            if m := regex.match(_RELLENO.sub("", c)):
                op, c = o, _RELLENO.sub("", c).removeprefix(m[0]).strip(" :,.-")
                c = _RELLENO.sub("", c)
                break
    if op is None and tarjeta and importe:
        op = "compra"
    quien = n or c
    nota = c if n and c != n else ""
    con_nota = f"{quien}, {nota}" if nota else quien
    if op == "compra":
        return f"{'DEVOLUCION ' if importe > 0 else ''}COMPRA EN {con_nota}".strip()
    if op == "recibo":
        return f"{'DEVOLUCION ' if importe > 0 else ''}RECIBO {con_nota}".strip()
    if op == "transferencia":
        return f"TRANSFERENCIA {'DE' if importe > 0 else 'A FAVOR DE'} {quien}{f', CONCEPTO {nota}' if nota else ''}".strip()
    if op == "cajero":
        return f"{'INGRESO EN CAJERO' if importe > 0 else 'RETIRADA DE EFECTIVO EN CAJERO'} {con_nota}".strip()
    if op == "nomina" and importe > 0:
        return f"NOMINA {con_nota}".strip()
    if op == "comision":
        return f"COMISION {con_nota}".strip()
    return con_nota or t
