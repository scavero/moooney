"""OFX (y QFX), CAMT.053/052 y MT940: formatos que ya dicen qué es cada dato, así que no hace falta perfil.

Lo que se pueda comprobar se comprueba: en un CAMT o un MT940 con saldo inicial y final, los movimientos tienen que llevar de uno a
otro. Los mensajes de error no llevan valores del extracto.
"""

import html
import re
import xml.etree.ElementTree as ET

import pandas as pd

from moooney.ingest.operaciones import forma_interna
from moooney.ingest.parse_santander import TARGET_COLUMNS_FULL, InspectResult, ParseError
from moooney.ingest.tablas import texto
from moooney.ingest.valores import lee_fecha, lee_importe, solo_euros


def etiqueta(numero: str, tarjeta: bool = False) -> str:
    n = re.sub(r"[^A-Z0-9]", "", numero.upper())
    if len(n) < 4:
        raise ParseError("no trae el número de la cuenta: si el banco lo da también en CSV o Excel, con ese se puede decir cuál es")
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
                                         _OFX_TIPO.get(campo(mov, "TRNTYPE").upper()), importe, tarjeta=tarjeta) or "SIN CONCEPTO",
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
        movs += _con_saldos(suyos, inicial, final)
    return movs


def _con_saldos(movs: list[dict], inicial: float | None, final: float | None) -> list[dict]:
    if inicial is not None and final is not None:
        if round(inicial + sum(m["amount"] for m in movs) - final, 2):
            raise ParseError("los movimientos no llevan del saldo inicial al final: falta alguno en el fichero")
        for m in movs:
            m["balance"] = inicial = round(inicial + m["amount"], 2)
    return movs


# ---------- MT940 (SWIFT) ----------

_MT_SALDO = re.compile(r"([CD])(\d{6})([A-Z]{3})\s*([\d.]+,?\d*)")
_MT_MOV = re.compile(r"(\d{6})(\d{4})?(R?[CD])([A-Z])?\s*(\d+,?\d*)\s*(?:[A-Z][A-Z0-9]{3})?([^\n]*)\n?(.*)", re.S)
_MT_TIPO = {"DDT": "DIRECT DEBIT", "CHG": "FEE", "COM": "FEE"}  # los demás códigos cada banco los usa a su manera


def _mt_concepto(info: str) -> tuple[str, str, str]:
    """(concepto, la otra parte, clase de operación) del campo :86:, que en Alemania va por subcampos, en los Países Bajos por etiquetas
    y en los demás es texto."""
    info = info.strip()
    junto = info.replace("\n", "")
    if m := re.match(r"\d{3}([^\w\s])(?=\d\d)", junto):
        partes: dict[str, str] = {}
        for p in re.split(rf"{re.escape(m[1])}(?=\d\d)", junto[3:])[1:]:
            partes[p[:2]] = p[2:]
        nota = "".join(v for k, v in partes.items() if k[0] in "26")
        sepa = re.search(r"SVWZ\+(.*?)(?=(?:EREF|KREF|MREF|CRED|DEBT|COAM|OAMT|ABWA|ABWE|IBAN|BIC)\+|$)", nota)
        return (sepa[1] if sepa else nota).strip(), (partes.get("32", "") + partes.get("33", "")).strip(), partes.get("00", "")
    if re.match(r"/[A-Z]{3,4}/", junto):
        campos = dict(re.findall(r"/(TRTP|NAME|REMI|EREF|IBAN|BIC|MARF|CSID|ORDP|BENM|ISDT|RTRN|PREF|SVCL|PURP|ULTD|ULTC|ULTB|CNTP)/(.*?)(?=/(?:"
                                 r"TRTP|NAME|REMI|EREF|IBAN|BIC|MARF|CSID|ORDP|BENM|ISDT|RTRN|PREF|SVCL|PURP|ULTD|ULTC|ULTB|CNTP)/|$)", junto))
        nombre = campos.get("NAME", "")
        if not nombre and campos.get("CNTP"):  # /CNTP/cuenta/BIC/nombre/ciudad/
            nombre = [*campos["CNTP"].split("/"), "", "", ""][2]
        return re.sub(r"^(?:USTD|STRD)?//", "", campos.get("REMI", "")).strip(" /"), nombre.strip(" /"), campos.get("TRTP", "").strip(" /")
    return re.sub(r"\s+", " ", info), "", ""


def _mt940(t: str) -> list[dict]:
    """Un fichero trae un mensaje por día y, a veces, varios por día: cada uno con su saldo inicial y final."""
    movs: list[dict] = []
    cuenta, inicial, suyos = "", None, []

    def saldo(valor: str) -> float:
        m = _MT_SALDO.match(valor)
        if not m:
            raise ParseError("hay un saldo que no entiendo")
        solo_euros(m[3])
        return lee_importe(m[4], ",") * (-1 if m[1] == "D" else 1)

    # lo que no es de ningún campo (sobres de SWIFT, separadores) va antes del primero o en una línea que empieza por «-» o «{»
    limpio = re.sub(r"(?m)^(?:-\}?.*|\{.*)$", "", t.replace("\r", ""))
    campos = re.findall(r"(?ms)^:(\d\d[A-Z]?):(.*?)(?=^:\d{2,3}[A-Z]?:|\Z)", limpio)
    for i, (campo, valor) in enumerate(campos):
        if campo == "25":
            cuenta = etiqueta(re.sub(r"(?<=\d)\s*[A-Z]{3}\s*$", "", valor.strip().split("\n")[0]))
        elif campo in ("60F", "60M"):
            inicial, suyos = saldo(valor), []
        elif campo == "61":
            if not (m := _MT_MOV.match(valor)):
                raise ParseError("hay un movimiento que no entiendo")
            valor_dia = lee_fecha("20" + m[1], "ymd")
            dia = valor_dia
            if m[2]:  # el día del apunte viene sin año: el más cercano a la fecha de valor
                a = int(valor_dia[:4]) + ((int(valor_dia[5:7]) - int(m[2][:2])) > 6) - ((int(m[2][:2]) - int(valor_dia[5:7])) > 6)
                dia = lee_fecha(f"{a}{m[2]}", "ymd")
            v = lee_importe(m[5], ",") * (1 if m[3] in ("C", "RD") else -1)  # R: anula uno del signo contrario
            info = []
            for c, x in campos[i + 1:]:
                if c != "86":
                    break
                info.append(x.strip())
            nota, nombre, tipo = _mt_concepto("\n".join(info))
            if not nota and not nombre:
                nota = re.sub(r"\s+", " ", m[7]) or m[6].strip()
            codigo = re.search(r",\d*\s*[NFS]([A-Z]{3})", valor)
            suyos.append({"date": dia, "value_date": valor_dia,
                          "concept": forma_interna(nota, nombre or None, tipo or _MT_TIPO.get(codigo[1] if codigo else ""), v) or "SIN CONCEPTO",
                          "amount": v, "balance": None, "account": cuenta})
        elif campo in ("62F", "62M"):
            movs += _con_saldos(suyos, inicial, saldo(valor))
            inicial, suyos = None, []
    return movs + suyos


def lee_formato(content: bytes) -> InspectResult | None:
    """El extracto, o None si no es de ninguno de estos formatos."""
    if content.startswith((b"PK", b"\xd0\xcf", b"%PDF")):
        return None
    cabeza = content[:4000].replace(b"\0", b"").upper()
    if b"<OFX>" in cabeza or b"OFXHEADER" in cabeza:
        nombre, movs = "ofx", _ofx(texto(content))
    elif b":60F:" in cabeza or b":60M:" in cabeza:
        nombre, movs = "mt940", _mt940(texto(content))
    elif b"CAMT.054" in cabeza:
        raise ParseError("es un aviso de abonos (CAMT.054), no un extracto: pídele al banco el CAMT.053")
    elif b"CAMT.05" in cabeza:
        nombre, movs = "camt", _camt(content)
    else:
        return None
    if not movs and b"<INVSTMT" in content.upper():
        raise ParseError("es de una cuenta de inversión: moooney lee los movimientos de cuentas y tarjetas")
    if not movs:
        raise ParseError("no trae ningún movimiento")
    return InspectResult(sheet_name=nombre.upper(), header_row=1, bank=nombre, account_found=True,
                         df=pd.DataFrame(movs, columns=TARGET_COLUMNS_FULL))
