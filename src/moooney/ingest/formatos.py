"""OFX (y QFX) y CAMT.053/052: formatos que ya dicen qué es cada dato, así que no hace falta perfil.

Lo que se pueda comprobar se comprueba: en un CAMT con saldo inicial y final, los movimientos tienen que llevar de uno a
otro. Los mensajes de error no llevan valores del extracto.
"""

import html
import re
import xml.etree.ElementTree as ET

import pandas as pd

from moooney.ingest.operaciones import forma_interna
from moooney.ingest.parse_santander import TARGET_COLUMNS_FULL, InspectResult, ParseError
from moooney.ingest.tablas import texto
from moooney.ingest.valores import lee_fecha, lee_importe


def solo_euros(moneda: str | None) -> None:
    """Sumar monedas distintas como si fueran la misma daría cifras falsas en toda la aplicación."""
    if moneda and moneda.strip().upper() not in ("EUR", "€"):
        raise ParseError(f"trae movimientos en {moneda.strip().upper()[:3]} y moooney todavía solo lleva cuentas en euros")


def etiqueta(numero: str, tarjeta: bool = False) -> str:
    n = re.sub(r"[^A-Z0-9]", "", numero.upper())
    if len(n) < 4:
        raise ParseError("no trae el número de la cuenta")
    return f"{'tarjeta ' if tarjeta else ''}****{n[-4:]}"


# ---------- OFX ----------

_OFX_TIPO = {"POS": "CARD", "ATM": "ATM", "CASH": "ATM", "XFER": "TRANSFER", "DIRECTDEBIT": "DIRECT DEBIT", "REPEATPMT": "DIRECT DEBIT",
             "DIRECTDEP": "TRANSFER", "FEE": "FEE", "SRVCHG": "FEE"}


def _ofx(t: str) -> list[dict]:
    def campo(bloque: str, nombre: str) -> str:
        m = re.search(rf"<{nombre}>([^<\r\n]*)", bloque, re.I)
        return html.unescape(m[1]).strip() if m else ""

    movs = []
    for bloque in re.split(r"(?i)<(?=(?:CC)?STMTRS>)", t)[1:]:
        tarjeta = bloque[:2].upper() == "CC"
        solo_euros(campo(bloque, "CURDEF"))
        cuenta = etiqueta(campo(bloque, "ACCTID"), tarjeta)
        for mov in re.split(r"(?i)<STMTTRN>", bloque)[1:]:
            mov = re.split(r"(?i)</STMTTRN>", mov)[0]
            importe = campo(mov, "TRNAMT")
            importe = lee_importe(importe, "," if "," in importe and "." not in importe else ".")
            movs.append({
                "date": lee_fecha(campo(mov, "DTPOSTED")[:8], "ymd"), "value_date": None,
                "concept": forma_interna(campo(mov, "MEMO"), campo(mov, "NAME") or campo(mov, "PAYEE"),
                                         _OFX_TIPO.get(campo(mov, "TRNTYPE").upper()), importe, tarjeta=tarjeta),
                "amount": importe, "balance": None, "account": cuenta})
    return movs


# ---------- CAMT ----------

def _camt(content: bytes) -> list[dict]:
    if b"<!DOCTYPE" in content or b"<!ENTITY" in content:
        raise ParseError("el XML trae definiciones que un extracto no lleva")
    try:
        raiz = ET.fromstring(content)
    except ET.ParseError:
        raise ParseError("el XML está dañado; descárgalo otra vez del banco") from None
    for e in raiz.iter():
        e.tag = e.tag.rpartition("}")[2]

    def importe(e: ET.Element) -> float:
        amt = e.find("Amt")
        if amt is None or not amt.text:
            raise ParseError("hay un movimiento sin importe")
        solo_euros(amt.get("Ccy"))
        return lee_importe(amt.text, ".") * (-1 if e.findtext("CdtDbtInd") == "DBIT" else 1)

    def dia(e: ET.Element, nombre: str) -> str | None:
        v = e.findtext(f"{nombre}/Dt") or e.findtext(f"{nombre}/DtTm")
        return lee_fecha(v[:10], "ymd") if v else None

    movs = []
    for st in [*raiz.iter("Stmt"), *raiz.iter("Rpt")]:
        cuenta = etiqueta(st.findtext("Acct/Id/IBAN") or st.findtext("Acct/Id/Othr/Id") or "")
        saldos = {b.findtext("Tp/CdOrPrtry/Cd"): importe(b) for b in st.findall("Bal")}
        inicial, final = saldos.get("OPBD", saldos.get("PRCD")), saldos.get("CLBD")
        suyos = []
        for n in st.findall("Ntry"):
            if (n.findtext("Sts/Cd") or n.findtext("Sts") or "BOOK").strip() != "BOOK":
                continue  # pendiente: volverá a salir, quizá con otro importe, cuando se apunte
            v, detalles = importe(n), n.findall("NtryDtls/TxDtls")
            fecha = dia(n, "BookgDt") or dia(n, "ValDt")
            if fecha is None:
                raise ParseError("hay un movimiento sin fecha")
            uno = detalles[0] if len(detalles) == 1 else None
            parte = "Cdtr" if v < 0 else "Dbtr"
            nombre = uno is not None and (uno.findtext(f"RltdPties/{parte}/Nm") or uno.findtext(f"RltdPties/{parte}/Pty/Nm"))
            nota = " ".join(u.text or "" for u in uno.findall("RmtInf/Ustrd")) if uno is not None else ""
            tipo = n.findtext("AddtlNtryInf") or ""
            suyos.append({"date": fecha, "value_date": dia(n, "ValDt"),
                          "concept": forma_interna(nota or tipo, nombre or None, tipo, v) or "SIN CONCEPTO",
                          "amount": v, "balance": None, "account": cuenta})
        if inicial is not None and final is not None:
            if round(inicial + sum(m["amount"] for m in suyos) - final, 2):
                raise ParseError("los movimientos no llevan del saldo inicial al final: falta alguno en el fichero")
            for m in suyos:
                m["balance"] = inicial = round(inicial + m["amount"], 2)
        movs += suyos
    return movs


def lee_formato(content: bytes) -> InspectResult | None:
    """El extracto, o None si no es de ninguno de estos formatos."""
    if content.startswith((b"PK", b"\xd0\xcf", b"%PDF")):
        return None
    cabeza = content[:4000].replace(b"\0", b"").upper()
    if b"<OFX>" in cabeza or b"OFXHEADER" in cabeza:
        nombre, movs = "ofx", _ofx(texto(content))
    elif b"CAMT.05" in cabeza:
        nombre, movs = "camt", _camt(content)
    else:
        return None
    if not movs:
        raise ParseError("no trae ningún movimiento")
    return InspectResult(sheet_name=nombre.upper(), header_row=1, bank=nombre, account_found=True,
                         df=pd.DataFrame(movs, columns=TARGET_COLUMNS_FULL))
