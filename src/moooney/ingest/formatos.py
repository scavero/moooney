"""OFX (y QFX), CAMT.053/052, MT940 y Norma 43: formatos que ya dicen qué es cada dato, así que no hace falta perfil.

Lo que se pueda comprobar se comprueba: en un CAMT, un MT940 o un Norma 43 con saldo inicial y final, los movimientos tienen que
llevar de uno a otro. Los mensajes de error no llevan valores del extracto.
"""

import html
import re
import xml.etree.ElementTree as ET

import pandas as pd

from moooney.categorize.normalize import operation_type
from moooney.idioma import _
from moooney.ingest.operaciones import forma_interna
from moooney.ingest.parse_santander import TARGET_COLUMNS_FULL, InspectResult, ParseError
from moooney.ingest.tablas import texto
from moooney.ingest.valores import codigo_de, lee_fecha, lee_importe, una_moneda


def etiqueta(numero: str, tarjeta: bool = False) -> str:
    n = re.sub(r"[^A-Z0-9]", "", numero.upper())
    if len(n) < 4:
        raise ParseError(_("no trae el número de la cuenta: si el banco lo da también en CSV o Excel, con ese se puede decir cuál es"))
    return f"{'tarjeta ' if tarjeta else ''}****{n[-4:]}"


# ---------- OFX ----------

_OFX_TIPO = {"POS": "CARD", "ATM": "ATM", "CASH": "ATM", "XFER": "TRANSFER", "DIRECTDEBIT": "DIRECT DEBIT", "REPEATPMT": "DIRECT DEBIT",
             "DIRECTDEP": "TRANSFER", "FEE": "FEE", "SRVCHG": "FEE"}


def _ofx(t: str, monedas: set) -> list[dict]:
    def campo(bloque: str, nombre: str) -> str:
        m = re.search(rf"<{nombre}>([^<\r\n]*)", bloque, re.I)
        return html.unescape(m[1]).strip() if m else ""

    movs = []
    for bloque in re.split(r"(?i)<(?=(?:CC)?STMTRS>)", t)[1:]:
        tarjeta = bloque[:2].upper() == "CC"
        monedas.add(codigo_de(campo(bloque, "CURDEF")))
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

def _camt(content: bytes, monedas: set) -> list[dict]:
    if b"<!DOCTYPE" in content or b"<!ENTITY" in content:
        raise ParseError(_("el XML trae definiciones que un extracto no lleva"))
    try:
        raiz = ET.fromstring(content)
    except ET.ParseError:
        raise ParseError(_("el XML está dañado; descárgalo otra vez del banco")) from None
    for e in raiz.iter():
        e.tag = e.tag.rpartition("}")[2]

    def importe(e: ET.Element) -> float:
        amt = e.find("Amt")
        if amt is None or not amt.text:
            raise ParseError(_("hay un movimiento sin importe"))
        monedas.add(codigo_de(amt.get("Ccy")))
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
                raise ParseError(_("hay un movimiento sin fecha"))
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
            raise ParseError(_("los movimientos no llevan del saldo inicial al final: falta alguno en el fichero"))
        for m in movs:
            m["balance"] = inicial = round(inicial + m["amount"], 2)
    return movs


# ---------- MT940 (SWIFT) ----------

_MT_SALDO = re.compile(r"([CD])(\d{6})([A-Z]{3})\s*([\d.]+,?\d*)")
_MT_MOV = re.compile(r"(\d{6})(\d{4})?(R?[CDcd])([A-Z])?\s*(\d+,?\d*)\s*(?:[A-Z][A-Z0-9]{3})?([^\n]*)\n?(.*)", re.S)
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


def _mt940(t: str, monedas: set) -> list[dict]:
    """Un fichero trae un mensaje por día y, a veces, varios por día: cada uno con su saldo inicial y final."""
    movs: list[dict] = []
    cuenta, inicial, suyos = "", None, []

    def saldo(valor: str) -> float:
        m = _MT_SALDO.match(valor)
        if not m:
            raise ParseError(_("hay un saldo que no entiendo"))
        monedas.add(codigo_de(m[3]))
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
                raise ParseError(_("hay un movimiento que no entiendo"))
            valor_dia = lee_fecha("20" + m[1], "ymd")
            dia = valor_dia
            if m[2]:  # el día del apunte viene sin año: el más cercano a la fecha de valor
                a = int(valor_dia[:4]) + ((int(valor_dia[5:7]) - int(m[2][:2])) > 6) - ((int(m[2][:2]) - int(valor_dia[5:7])) > 6)
                dia = lee_fecha(f"{a}{m[2]}", "ymd")
            v = lee_importe(m[5], ",") * (1 if m[3].upper() in ("C", "RD") else -1)  # R: anula uno del signo contrario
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


# ---------- Norma 43 (Cuaderno 43 de la AEB) ----------

_N43 = re.compile(r"11\d{18}\d{12}[12]\d{14}\d{3}")
_N43_DIVISA = {"978": "EUR", "840": "USD", "826": "GBP", "756": "CHF", "392": "JPY", "752": "SEK", "578": "NOK", "208": "DKK", "124": "CAD", "036": "AUD",
               "985": "PLN", "484": "MXN"}
_N43_TIPO = {"03": "RECIBO", "04": "TRANSFERENCIA", "11": "CAJERO", "12": "TARJETA", "15": "NOMINA"}  # los demás mezclan operaciones distintas


def _norma43(t: str, monedas: set) -> list[dict]:
    """El de los bancos españoles: líneas de 80 posiciones. Abre la cuenta la 11, cada movimiento es una 22 con sus conceptos en las 23,
    y la 33 la cierra con el número de apuntes, los totales y el saldo final."""
    if re.search(r"[¤¥]", t):  # la ñ y la Ñ de MS-DOS, leídas como si fueran de Windows
        t = t.encode("cp1252", "replace").decode("cp850")
    lineas = t.splitlines()
    if len(lineas) == 1:  # hay bancos que no ponen saltos de línea
        lineas = [t[i:i + 80] for i in range(0, len(t), 80)]
    movs: list[dict] = []
    suyos: list[dict] | None = None
    cuenta, inicial = "", 0.0

    def importe(signo: str, cifras: str) -> float:
        if signo not in ("1", "2") or not re.fullmatch(r"\d{14}", cifras):
            raise ParseError(_("hay un importe que no entiendo"))
        return (-1 if signo == "1" else 1) * int(cifras) / 100  # 1, debe; 2, haber

    def cierra(linea: str) -> list[dict]:
        apuntes = linea[20:25] + linea[39:44]
        if not apuntes.isdigit() or int(apuntes[:5]) + int(apuntes[5:]) != len(suyos):
            raise ParseError(_("no están todos los movimientos que el fichero dice traer"))
        for m in suyos:
            nota = re.sub(r"\s+", " ", m["concept"]).strip()
            tipo = m.pop("tipo")
            concepto = forma_interna(nota, None, None, m["amount"])
            m["concept"] = (concepto if operation_type(concepto) else forma_interna(nota, None, _N43_TIPO.get(tipo), m["amount"])) or "SIN CONCEPTO"
        return _con_saldos(suyos, inicial, importe(linea[58:59], linea[59:73]))

    for linea in lineas:
        clase = linea[:2]
        if clase == "11":
            if suyos is not None:
                break
            monedas.add(codigo_de(_N43_DIVISA.get(linea[47:50], linea[47:50])))
            cuenta, inicial, suyos = etiqueta(linea[10:20]), importe(linea[32:33], linea[33:47]), []
        elif clase == "22" and suyos is not None:
            suyos.append({"date": lee_fecha(f"20{linea[10:16]}", "ymd"), 
                          "value_date": lee_fecha(f"20{linea[16:22]}", "ymd") if linea[16:22].strip(" 0") else None,
                          "concept": "", "tipo": linea[22:24], "amount": importe(linea[27:28], linea[28:42]), "balance": None, "account": cuenta})
        elif clase == "23" and suyos:
            suyos[-1]["concept"] += linea[4:80].ljust(76)  # dos campos de 38 seguidos: una palabra puede empezar en uno y acabar en el otro
        elif clase == "33" and suyos is not None:
            movs += cierra(linea)
            suyos = None
    if suyos is not None:
        raise ParseError(_("el fichero está cortado: le falta el final de una cuenta"))
    return movs


def lee_formato(content: bytes) -> InspectResult | None:
    """El extracto, o None si no es de ninguno de estos formatos."""
    if content.startswith((b"PK", b"\xd0\xcf", b"%PDF")):
        return None
    monedas: set[str | None] = set()  # las que va encontrando
    cabeza = content[:4000].replace(b"\0", b"").upper()
    if b"<OFX>" in cabeza or b"OFXHEADER" in cabeza:
        nombre, movs = "ofx", _ofx(texto(content), monedas)
    elif b":60F:" in cabeza or b":60M:" in cabeza:
        nombre, movs = "mt940", _mt940(texto(content), monedas)
    elif _N43.match(cabeza.removeprefix(b"\xef\xbb\xbf").decode("latin-1").lstrip()):
        nombre, movs = "norma43", _norma43(texto(content).lstrip(), monedas)
    elif re.search(rb"(?m)^:20:", cabeza) and re.search(rb"(?m)^:61:", content):
        raise ParseError(_("no trae el saldo inicial: es un aviso del día (MT942) o un MT940 a medias; pídele al banco el MT940"))
    elif b"CAMT.054" in cabeza:
        raise ParseError(_("es un aviso de abonos (CAMT.054), no un extracto: pídele al banco el CAMT.053"))
    elif b"CAMT.05" in cabeza:
        nombre, movs = "camt", _camt(content, monedas)
    else:
        return None
    if not movs and b"<INVSTMT" in content.upper():
        raise ParseError(_("es de una cuenta de inversión: moooney lee los movimientos de cuentas y tarjetas"))
    if not movs:
        raise ParseError(_("no trae ningún movimiento"))
    moneda = una_moneda(monedas)
    return InspectResult(sheet_name=nombre.upper(), header_row=1, bank=nombre, account_found=True, moneda=moneda, moneda_escrita=moneda,
                         df=pd.DataFrame(movs, columns=TARGET_COLUMNS_FULL))
