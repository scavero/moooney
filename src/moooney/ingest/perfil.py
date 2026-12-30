"""Perfil de un banco: qué columna es cada cosa y cómo se escriben sus fechas e importes.

`propone` lo deduce de las filas: los nombres de las columnas, en varios idiomas, y lo que hay en ellas. Cuando el extracto trae
saldo, manda la aritmética: el saldo de partida de cada movimiento tiene que ser el final de otro, y con eso se sabe si el signo,
los decimales y las columnas están bien. `aplica` lee con el perfil ya fijado y es estricto: una celda que no encaja
es un error con su fila. Un perfil no guarda ningún movimiento, así que se puede compartir (`compartible`).
"""

import json
import re
import sqlite3
from collections import Counter

import pandas as pd
import yaml
from pydantic import BaseModel, Field

from moooney.ingest.formatos import solo_euros
from moooney.ingest.operaciones import forma_interna
from moooney.ingest.parse_santander import (
    IBAN_RE,
    TARGET_COLUMNS_FULL,
    InspectResult,
    ParseError,
    extract_account,
    extract_card_account,
    normalize_name,
)
from moooney.ingest.valores import (
    decimal_de,
    es_fecha,
    es_importe,
    lee_fecha,
    lee_importe,
    orden_de_fechas,
)

MAX_CABECERA = 60
MUESTRA = 200

# Nombres de columna, del más al menos concreto: gana el primero que aparezca y que contenga lo que dice.
ALIAS: dict[str, tuple[str, ...]] = {k: tuple(v.split("|")) for k, v in {
    "fecha": "fecha operacion|fecha de operacion|f.operacion|f. operacion|fecha contable|fecha movimiento|fecha|completed date|"
             "booking date|transaction date|posting date|posted date|date|date operation|date de l'operation|date de comptabilisation|"
             "date comptable|buchungstag|buchungsdatum|datum|data operazione|data contabile|data movimento|data mov.|data lancamento|"
             "data|boekdatum|transactiedatum|started date",
    "fecha_valor": "fecha valor|f.valor|f. valor|value date|date valeur|date de valeur|valutadatum|valuta|wertstellung|data valuta|"
                   "data valor|rentedatum",
    "concepto": "concepto|descripcion|detalle|description|transaction description|details|narrative|verwendungszweck|buchungsdetails|"
                "libelle|libelle operation|libelle de l'operation|descrizione|descrizione operazione|causale|descricao|descritivo|"
                "omschrijving|mededelingen|memo|observaciones|payment reference|reference|referencia|text",
    "nombre": "beneficiario|comercio|contraparte|payee|merchant|counterparty|counterparty name|partner name|name|"
              "beguenstigter/zahlungspflichtiger|begunstigter/zahlungspflichtiger|auftraggeber/empfanger|zahlungsempfanger*in|"
              "zahlungsempfanger|empfanger|contrepartie|naam / omschrijving|naam tegenpartij|naam",
    "tipo": "movimiento|tipo de movimiento|tipo movimiento|tipo|transaction type|type|buchungstext|umsatztyp|type d'operation|"
            "tipo operazione|mutatiesoort",
    "importe": "importe|cantidad|monto|amount|transaction amount|betrag|umsatz|montant|importo|montante|valor|bedrag|value",
    "cargo": "cargo|cargos|debe|debito|debitos|gastos|salidas|adeudos|debit|debit amount|paid out|money out|withdrawals|withdrawal|soll|"
             "uscite|dare|addebiti|sorties",
    "abono": "abono|abonos|haber|credito|creditos|ingresos|entradas|credit|credit amount|paid in|money in|deposits|deposit|haben|"
             "entrate|avere|accrediti|entrees",
    "saldo": "saldo|saldo disponible|disponible|balance|running balance|account balance|solde|kontostand|saldo nach buchung|"
             "saldo contabile|saldo contabilistico|saldo na mutatie",
    "sentido": "debit/credit|credit/debit|dr/cr|cr/dr|debe/haber|d/h|soll/haben|af bij|af/bij|sens|signo",
    "comision": "fee|comision|commission|gebuhr",
    "moneda": "divisa|moneda|currency|devise|wahrung|waehrung|moeda|divisa importe",
    "estado": "state|status|estado|etat|stato",
}.items()}
_DESCARTA = re.compile(r"PEND|DECLIN|REVERT|FAIL|CANCEL|RECHAZ|DENEG|REJECT|VORGEMERKT|ANNUL|EN ATTENTE")
_RESTA = {"D", "DR", "DB", "DEBIT", "DBIT", "DEBITO", "DEBE", "CARGO", "AF", "S", "SOLL", "OUT", "-"}
_SUMA = {"C", "CR", "CREDIT", "CRDT", "CREDITO", "H", "HABER", "ABONO", "BIJ", "HABEN", "IN", "+"}


class Perfil(BaseModel):
    banco: str = Field(default="", max_length=60)
    cabecera: list[str] = []  # normalizada; vacía si el fichero no la trae
    columnas: dict[str, int]
    fecha: str = Field(default="dmy", pattern="^(dmy|mdy|ymd)$")
    decimal: str = Field(default=",", pattern="^[.,]$")
    invertir: bool = False  # el banco escribe los gastos en positivo
    tarjeta: bool = False
    cuenta: str = Field(default="", max_length=60)  # "": la dice el propio fichero (IBAN o número de tarjeta)


def vacia(v: object) -> bool:
    return v is None or (isinstance(v, str) and not v.strip())


def _recorta(fila: tuple) -> list:
    f = list(fila)
    while f and vacia(f[-1]):
        f.pop()
    return f


def _titulo(v: object) -> str:
    """«Betrag (EUR)», «Importe EUR» y «Importe (€)» son el mismo nombre de columna."""
    n = normalize_name("" if v is None else v)
    return re.sub(r"\s*(?:\([^)]*\)|\ben euros?\b|\beur\b|€)\s*$", "", n).strip(" :.*") or n


def firma(fila: tuple | list) -> list[str]:
    return [normalize_name("" if v is None else v) for v in _recorta(tuple(fila))]


def _es_movimiento(fila: tuple) -> bool:
    return any(es_fecha(c) for c in fila if not vacia(c)) and any(es_importe(c) for c in fila if not vacia(c))


def busca_cabecera(filas: list[tuple]) -> tuple[int, bool]:
    """(índice del primer movimiento, si la fila de encima es la cabecera)."""
    for i, fila in enumerate(filas[:MAX_CABECERA]):
        if not _es_movimiento(fila):
            continue
        siguiente = next((f for f in filas[i + 1:] if _recorta(f)), None)
        if siguiente is not None and not _es_movimiento(siguiente):
            continue  # «Saldo a 01/02/2026: 1.000,00» suelto encima de la tabla
        previas = [j for j in range(i) if _recorta(filas[j])]
        if previas and len([c for c in filas[previas[-1]] if not vacia(c)]) >= 2 and not any(
                es_fecha(c) or es_importe(c) for c in filas[previas[-1]] if not vacia(c)):
            return i, True
        return i, False
    raise ParseError("no encuentro ninguna fila con una fecha y un importe")


def _columna(filas: list[tuple], i: int) -> list:
    return [f[i] for f in filas if i < len(f) and not vacia(f[i])]


def _vale(objetivo: str, valores: list) -> bool:
    """¿Lo que hay en la columna es lo que dice su nombre?"""
    textos = [normalize_name(v).upper() for v in valores]
    if objetivo in ("fecha", "fecha_valor"):
        return bool(valores) and sum(map(es_fecha, valores)) >= 0.9 * len(valores)
    if objetivo in ("importe", "cargo", "abono", "saldo", "comision"):
        # un cargo o un abono pueden estar enteros en blanco en un extracto corto
        return sum(map(es_importe, valores)) >= 0.9 * len(valores) and (bool(valores) or objetivo not in ("importe", "saldo"))
    if objetivo == "sentido":
        return bool(valores) and all(t in _RESTA | _SUMA for t in textos)
    if objetivo == "moneda":
        return bool(valores) and all(re.fullmatch(r"[A-Z]{3}|€|\$|£", t) for t in textos)
    return bool(valores)


def _por_nombre(cabecera: list, filas: list[tuple]) -> dict[str, int]:
    titulos = [_titulo(c) for c in cabecera]
    out: dict[str, int] = {}
    for objetivo, alias in ALIAS.items():
        if objetivo in ("cargo", "abono") and "importe" in out:
            continue
        for a in alias:
            i = next((i for i, t in enumerate(titulos) if t == a and i not in out.values() and _vale(objetivo, _columna(filas, i))), None)
            if i is not None:
                out[objetivo] = i
                break
    if ("cargo" in out) != ("abono" in out):  # una sola de las dos no dice los ingresos o no dice los gastos
        out.pop("cargo", out.pop("abono", None))
    return out


def _por_contenido(out: dict[str, int], filas: list[tuple], ancho: int) -> None:
    """Lo que el nombre no ha aclarado: la primera columna de fechas, la de importes que cuadre con el saldo y el texto más largo."""
    libres = [i for i in range(ancho) if i not in out.values()]
    if "fecha" not in out and (i := next((i for i in libres if _vale("fecha", _columna(filas, i))), None)) is not None:
        out["fecha"] = i
        libres.remove(i)
    if "importe" not in out and "cargo" not in out:
        dinero = [i for i in libres if (c := _columna(filas, i)) and _vale("importe", c)
                  and any(not isinstance(v, str) or re.search(r"[.,]\d", v) for v in c)]
        saldos = [out["saldo"]] if "saldo" in out else dinero
        for imp in dinero:
            for sal in saldos:
                if imp != sal and len(filas) >= 3 and _cuadra_crudo(filas, imp, sal):
                    out["importe"], out["saldo"] = imp, sal
                    break
            if "importe" in out:
                break
        if "importe" not in out and len(dinero) == 1:
            out["importe"] = dinero[0]
        libres = [i for i in libres if i not in out.values()]
    if "concepto" not in out and "nombre" not in out:
        largo = {i: sum(len(str(v)) for v in _columna(filas, i) if isinstance(v, str)) for i in libres
                 if not _vale("importe", _columna(filas, i)) and not _vale("fecha", _columna(filas, i))}
        if largo and max(largo.values()):
            out["concepto"] = max(largo, key=largo.get)


def _cuadra_crudo(filas: list[tuple], imp: int, sal: int) -> bool:
    utiles = [f for f in filas if max(imp, sal) < len(f) and not vacia(f[imp]) and not vacia(f[sal])]
    dec = decimal_de([f[imp] for f in utiles] + [f[sal] for f in utiles])[0]
    try:
        pares = [(lee_importe(f[imp], dec), lee_importe(f[sal], dec)) for f in utiles]
    except ParseError:
        return False
    return len(pares) >= 3 and descuadres(pares) == 0


def descuadres(pares: list[tuple[float, float]]) -> int:
    """Movimientos (importe, saldo) cuyo saldo de partida no es el final de ningún otro, sin contar el primero del extracto. No depende
    del orden de las filas: cada banco las pone a su manera."""
    finales = Counter(round(s * 100) for _, s in pares)
    partidas = Counter(round(s * 100) - round(i * 100) for i, s in pares)
    return max(0, sum((partidas - finales).values()) - 1)


def _iban_de(filas: list[tuple]) -> str:
    """El IBAN de una columna en la que todas las filas llevan el mismo: es el de la cuenta. El de la otra parte cambia."""
    for i in range(max((len(f) for f in filas), default=0)):
        col = {re.sub(r"\s", "", str(v)).upper() for v in _columna(filas, i)}
        if len(col) == 1 and len(filas) >= 2 and len(_columna(filas, i)) == len(filas) and re.fullmatch(r"[A-Z]{2}\d{2}[A-Z0-9]{10,30}", v := col.pop()):
            return f"****{v[-4:]}"
    return ""


def cuenta_del_fichero(antes: list[tuple], filas: list[tuple], tarjeta: bool) -> str:
    """La que dice el propio extracto, o «»."""
    if tarjeta:
        c = extract_card_account(antes)
        return "" if c == "tarjeta" else c
    if any(isinstance(c, str) and IBAN_RE.search(c.upper()) for f in antes for c in f) and (c := extract_account(antes)) != "principal":
        return c
    return _iban_de(filas)


def _moneda_ajena(cabecera: list, columnas: dict[str, int]) -> None:
    for objetivo in ("importe", "cargo", "saldo"):
        i = columnas.get(objetivo)
        if i is not None and i < len(cabecera) and (m := re.search(r"\b(USD|GBP|CHF|SEK|NOK|DKK|PLN|CZK|HUF|RON|MXN|ARS|COP|CLP|BRL)\b|([$£])",
                                                                    str(cabecera[i]).upper())):
            solo_euros(m[1] or {"$": "USD", "£": "GBP"}[m[2]])


def _movimientos(filas: list[tuple], desde: int) -> list[tuple]:
    return [f for f in filas[desde:] if _recorta(f)]


def propone(filas: list[tuple]) -> tuple[Perfil, list[str]]:
    """(perfil, qué no está claro: «fecha», «decimal», «signo»). ParseError si no hay por dónde cogerlo."""
    inicio, hay = busca_cabecera(filas)
    cab = next(j for j in range(inicio - 1, -1, -1) if _recorta(filas[j])) if hay else inicio
    cabecera = _recorta(filas[cab]) if hay else []
    muestra = [f for f in _movimientos(filas, inicio) if _es_movimiento(f)][:MUESTRA]  # sin títulos ni totales
    columnas = _por_nombre(cabecera, muestra)
    _por_contenido(columnas, muestra, max(len(f) for f in muestra))
    _moneda_ajena(cabecera, columnas)
    dudas = []
    todas = _movimientos(filas, inicio)
    orden, seguro = orden_de_fechas([v for v in _columna(todas, columnas["fecha"]) if es_fecha(v)]) if "fecha" in columnas else ("dmy", True)
    if not seguro:
        dudas.append("fecha")
    dec, seguro = decimal_de([v for c in ("importe", "cargo", "abono", "saldo", "comision") if c in columnas
                              for v in _columna(todas, columnas[c]) if es_importe(v)])
    if not seguro:
        dudas.append("decimal")
    perfil = Perfil(cabecera=firma(cabecera), columnas=columnas, fecha=orden, decimal=dec)
    if not {"fecha"} <= columnas.keys() or not columnas.keys() & {"importe", "cargo"}:
        return perfil, dudas
    if "saldo" in columnas:
        try:
            if (malo := comprueba(aplica(filas, perfil, "x").df)["descuadres"]) and "sentido" not in columnas:
                al_reves = perfil.model_copy(update={"invertir": True})
                if comprueba(aplica(filas, al_reves, "x").df)["descuadres"] < malo / 2:
                    perfil = al_reves
        except ParseError:
            pass  # lo dirá la vista previa, con su fila
    elif columnas.keys() & {"importe"} and "sentido" not in columnas:
        try:
            if (aplica(filas, perfil, "x").df["amount"] < 0).mean() < 0.5:
                dudas.append("signo")  # en una cuenta hay más gastos que ingresos, y no hay saldo con que comprobarlo
        except ParseError:
            pass
    return perfil, dudas


def localiza(filas: list[tuple], perfil: Perfil) -> int:
    """Índice de la primera fila de movimientos, o ParseError si la cabecera no es la del perfil."""
    if not perfil.cabecera:
        return busca_cabecera(filas)[0]
    for i, f in enumerate(filas[:MAX_CABECERA]):
        if firma(f) == perfil.cabecera:
            return i + 1
    raise ParseError("la cabecera no es la de este banco")


def aplica(filas: list[tuple], perfil: Perfil, cuenta: str = "", hoja: str = "") -> InspectResult:
    """Lee los movimientos. `cuenta` manda sobre la del perfil y esta, sobre la del fichero."""
    inicio, col = localiza(filas, perfil), perfil.columnas
    if "fecha" not in col or not ("importe" in col or {"cargo", "abono"} <= col.keys()) or not col.keys() & {"concepto", "nombre", "tipo"}:
        raise ParseError("falta decir cuál es la columna de la fecha, la del importe o la del concepto")
    antes, cuerpo = filas[:inicio], _movimientos(filas, inicio)
    cuenta = cuenta or perfil.cuenta or cuenta_del_fichero(antes, cuerpo, perfil.tarjeta)
    if not cuenta:
        raise ParseError("no dice de qué cuenta es")

    def celda(f: tuple, objetivo: str):
        i = col.get(objetivo)
        return None if i is None or i >= len(f) or vacia(f[i]) else f[i]

    cargos = [v for f in cuerpo if (v := celda(f, "cargo")) is not None and es_importe(v)]
    # hay bancos que ya escriben los cargos en negativo
    resta = -1 if any(lee_importe(v, perfil.decimal) > 0 for v in cargos) else 1
    movs, incompletas, descartadas = [], 0, 0
    for n, f in enumerate(filas[inicio:], start=inicio + 1):
        if not _recorta(f):
            continue
        if (e := celda(f, "estado")) and _DESCARTA.search(normalize_name(e).upper()):
            descartadas += 1
            continue
        dia = celda(f, "fecha")
        partes = [celda(f, c) for c in (("importe",) if "importe" in col else ("cargo", "abono"))]
        if dia is None or not re.search(r"\d", str(dia)) or all(p is None for p in partes):
            # títulos y totales. Con solo una de las dos cosas podría ser un movimiento: se cuenta y se avisa
            incompletas += (dia is None or not re.search(r"\d", str(dia))) != all(p is None for p in partes)
            continue
        try:
            solo_euros(str(celda(f, "moneda") or ""))
            fecha = lee_fecha(dia, perfil.fecha)
            if "importe" in col:
                importe = lee_importe(partes[0], perfil.decimal)
                if s := celda(f, "sentido"):
                    s = normalize_name(s).upper()
                    if s not in _RESTA | _SUMA:
                        raise ParseError("no entiendo si suma o resta")
                    importe = -abs(importe) if s in _RESTA else abs(importe)
            else:
                cargo, abono = (lee_importe(p, perfil.decimal) if p is not None else 0.0 for p in partes)
                importe = abono + resta * cargo
            if perfil.invertir:
                importe = -importe
            if (c := celda(f, "comision")) is not None:
                importe -= abs(lee_importe(c, perfil.decimal))
            v, s = celda(f, "fecha_valor"), celda(f, "saldo")
            movs.append({
                "date": fecha, "value_date": lee_fecha(v, perfil.fecha) if v is not None and es_fecha(v) else None,
                "concept": forma_interna(celda(f, "concepto"), celda(f, "nombre"), celda(f, "tipo"), importe,
                                         tarjeta=perfil.tarjeta) or "SIN CONCEPTO",
                "amount": round(importe, 2), "balance": None if s is None else lee_importe(s, perfil.decimal), "account": cuenta})
        except ParseError as e:
            raise ParseError(f"{e} (fila {n})") from None
    if not movs:
        raise ParseError("no trae ningún movimiento")
    df = pd.DataFrame(movs, columns=TARGET_COLUMNS_FULL)
    df["balance"] = df["balance"].astype(float)
    return InspectResult(sheet_name=hoja, header_row=inicio, bank=perfil.banco or "otro banco", account_found=not perfil.cuenta,
                         mapping={k: (perfil.cabecera[i] if i < len(perfil.cabecera) else f"columna {i + 1}") for k, i in col.items()},
                         incompletas=incompletas, descartadas=descartadas, df=df)


def comprueba(df: pd.DataFrame) -> dict:
    """Lo que se puede asegurar de lo leído: cuántos, de cuándo, cuánto entra y sale y si los saldos encadenan."""
    con = df[df["balance"].notna()]
    return {
        "n": len(df), "desde": df["date"].min(), "hasta": df["date"].max(),
        "ingresos": round(float(df.loc[df["amount"] > 0, "amount"].sum()), 2),
        "gastos": round(float(-df.loc[df["amount"] < 0, "amount"].sum()), 2),
        "con_saldo": len(con),
        "descuadres": sum(descuadres(list(zip(g["amount"], g["balance"], strict=True))) for _, g in con.groupby("account")),
    }


# ---------- lo aprendido ----------

def guarda(conn: sqlite3.Connection, sha256: str, perfil: Perfil, cuenta: str) -> None:
    """Con qué se leyó este fichero, para que releerlo dé siempre lo mismo, y cómo escribe el banco, para reconocer el siguiente.
    Sin cabecera no hay con qué reconocerlo: solo se guarda lo primero."""
    conn.execute("INSERT OR REPLACE INTO import_profiles (sha256, profile) VALUES (?, ?)",
                 (sha256, perfil.model_copy(update={"cuenta": cuenta}).model_dump_json()))
    if perfil.cabecera:
        conn.execute("INSERT OR REPLACE INTO bank_profiles (header, profile) VALUES (?, ?)",
                     (json.dumps(perfil.cabecera, ensure_ascii=False), perfil.model_dump_json()))
    conn.commit()


def del_fichero(conn: sqlite3.Connection, sha256: str) -> Perfil | None:
    r = conn.execute("SELECT profile FROM import_profiles WHERE sha256 = ?", (sha256,)).fetchone()
    return Perfil.model_validate_json(r[0]) if r else None


def conocido(conn: sqlite3.Connection, filas: list[tuple]) -> Perfil | None:
    """El perfil guardado cuya cabecera, idéntica, está en estas filas."""
    guardados = {tuple(json.loads(h)): p for h, p in conn.execute("SELECT header, profile FROM bank_profiles")}
    for f in filas[:MAX_CABECERA] if guardados else []:
        if p := guardados.get(tuple(firma(f))):
            return Perfil.model_validate_json(p)
    return None


def compartible(perfil: Perfil) -> str:
    """El perfil en YAML para enseñárselo a otros: sin la cuenta y con cualquier número largo de la cabecera tapado."""
    d = perfil.model_dump(exclude={"cuenta"})
    d["cabecera"] = [re.sub(r"\d{3,}", "…", c) for c in d["cabecera"]]
    return yaml.safe_dump(d, allow_unicode=True, sort_keys=False)
