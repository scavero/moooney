"""Datos públicos para las inversiones: qué fondo es, a qué precio está y el IPC.

Fuentes, sin clave: Financial Times (fondos, ETF y acciones, por nombre o ISIN), quefondos.com (planes de
pensiones por código DGS y fondos españoles que el FT no tenga) y, para el IPC, el INE en España, la ONS en Reino Unido, la BLS en
Estados Unidos y Eurostat en los demás. Solo salen el nombre limpio del fondo o su código, y el código del país: nunca importes, fechas de tus movimientos ni participaciones. El rango de precios pedido
empieza el 1 de enero para no revelar cuándo empezaste. Cada consulta queda en web_calls.
El FT y quefondos no ofrecen una API documentada: si cambian la página, esto da ProviderError, no datos malos.
"""

import html
import json
import re
import sqlite3
from dataclasses import asdict, dataclass
from datetime import date, datetime
from math import prod

import httpx

from moooney import pais
from moooney.db import repo
from moooney.enrich.providers import ProviderError, RateLimiter, _HttpProvider
from moooney.enrich.settings import EnrichmentSettings
from moooney.monedas import guardada

ISIN = re.compile(r"[A-Z]{2}[A-Z0-9]{9}\d")
DGS = re.compile(r"N\d{1,5}")
MAX_CANDIDATOS = 6
_FT = "https://markets.ft.com/data"
_QF = "https://www.quefondos.com/es"
_INE = "https://servicios.ine.es/wstempus/js/ES/DATOS_SERIE/IPC290751"  # IPC nacional, índice general
# Desde febrero de 2026 este conjunto releva a prc_hicp_midx, que acaba en diciembre de 2025. Va con una sola base: nunca se mezclan dos.
_EUROSTAT = "https://ec.europa.eu/eurostat/api/dissemination/statistics/1.0/data/prc_hicp_minr"
_ONS = "https://www.ons.gov.uk/economy/inflationandpriceindices/timeseries/d7bt/mm23/data"  # CPI, todos los artículos
_BLS = "https://api.bls.gov/publicAPI/v2/timeseries/data/CUUR0000SA0"  # CPI-U, media de las ciudades, sin desestacionalizar
_MESES_EN = ("JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC")
_FT_FILA = re.compile(r'small-below">\w+, (\w+ \d{1,2}, \d{4})</span>.*?</td>'
                      r"<td>[^<]*</td><td>[^<]*</td><td>[^<]*</td><td>([\d.,]+)</td>", re.S)


@dataclass
class Candidato:
    ref: str  # «ft:<id>», «qf:planes/<código>» o «qf:fondos/<ISIN>»: de dónde se bajan los precios
    code: str
    name: str


def normaliza_codigo(texto: str) -> str | None:
    """ISIN o código DGS en limpio, o None si no lo es (lo que no lo sea no sale a Internet)."""
    code = re.sub(r"[\s-]", "", texto).upper()
    return code if DGS.fullmatch(code) or ISIN.fullmatch(code) and _digito_ok(code) else None


def _digito_ok(isin: str) -> bool:
    """El último dígito del ISIN comprueba los demás (Luhn, con las letras como números: A = 10)."""
    digitos = "".join(str(int(c, 36)) for c in isin)
    return sum(sum(divmod(int(d) * (1 + i % 2), 10)) for i, d in enumerate(reversed(digitos))) % 10 == 0


class Mercados(_HttpProvider):
    name = "mercados"

    def __init__(self, conn: sqlite3.Connection, transport: httpx.BaseTransport | None = None,
                 seconds: float = 0.5) -> None:
        super().__init__(EnrichmentSettings(), RateLimiter(seconds), transport)
        self.conn = conn
        self.moneda = guardada(conn)  # solo valen precios en la de las cuentas: otra exigiría el tipo de cambio

    def __enter__(self) -> "Mercados":
        return self

    def __exit__(self, *_exc) -> None:
        self.close()

    def _pide(self, provider: str, query: str, url: str, params: dict, lee):
        """Una consulta registrada en web_calls. `lee` convierte la respuesta; vacío es «miss»."""
        estado = "error"
        try:
            try:
                out = lee(self._get(url, params))
            except (ValueError, KeyError, TypeError, AttributeError) as exc:
                raise ProviderError(f"{provider}: respuesta inesperada") from exc
            estado = "hit" if out else "miss"
            return out
        finally:
            repo.insert_web_call(self.conn, ts=datetime.now().isoformat(timespec="seconds"), provider=provider,
                                 query=query, status=estado, payload_hash=None)

    # ---------- qué fondo es ----------

    def _busca_ft(self, texto: str) -> list[Candidato]:
        def lee(r: httpx.Response) -> list[Candidato]:
            out = []
            for s in r.json()["data"]["security"] or []:
                partes = s["symbol"].split(":")
                if partes[-1] == self.moneda and str(s["xid"]).isdigit():
                    out.append(Candidato(f"ft:{s['xid']}", ":".join(partes[:-1]), s["name"]))
            return out
        return self._pide("ft", texto, f"{_FT}/searchapi/searchsecurities", {"query": texto}, lee)

    def _ficha_qf(self, ruta: str) -> tuple[str, list[tuple[str, float]]] | None:
        tipo, code = ruta.split("/")

        def lee(r: httpx.Response):
            serie = re.search(r"var fondo = (\[\[.*?\]\]);", r.text)
            nombre = re.search(r'var label_fondo = "([^"]+)"', r.text)
            if not serie or not nombre or not re.search(r"Valor liquidativo: </span><span[^>]*>[\d.,]+ EUR", r.text):
                return None
            puntos = [(f"{d[6:]}-{d[:2]}-{d[3:5]}", float(p)) for d, p in json.loads(serie.group(1))]
            return html.unescape(nombre.group(1)), puntos
        return self._pide("quefondos", code, f"{_QF}/{tipo}/ficha/index.html", {"isin": code}, lee)

    def busca_nombre(self, texto: str) -> list[Candidato]:
        """Candidatos por nombre, el más parecido primero. El banco corta los nombres: si no sale nada, se
        prueba quitando la última palabra, hasta quedarse en dos."""
        palabras = texto.split()
        while len(palabras) >= 2:
            hay = self._busca_ft(" ".join(palabras))
            if hay:
                pedidas = {p.lower() for p in texto.split()}
                hay.sort(key=lambda c: -len(pedidas & set(c.name.lower().split())))
                return hay[:MAX_CANDIDATOS]
            palabras.pop()
        return []

    def busca_codigo(self, code: str) -> list[Candidato]:
        plan = DGS.fullmatch(code)
        if self.moneda == "EUR" and (plan or code.startswith("ES")):
            ruta = f"{'planes' if plan else 'fondos'}/{code}"
            if ficha := self._ficha_qf(ruta):
                return [Candidato(f"qf:{ruta}", code, ficha[0])]
        return [] if plan else self._busca_isin(code)

    def _busca_isin(self, isin: str) -> list[Candidato]:
        """Si el FT no conoce el código, devuelve otros que se le parecen: solo vale lo que lleve ese ISIN. Los fondos lo
        traen; de un ETF da el símbolo de cada bolsa y el ISIN está en su ficha."""
        hay = self._busca_ft(isin)
        if suyos := [c for c in hay if c.code == isin]:
            return suyos[:MAX_CANDIDATOS]
        if not hay or ISIN.fullmatch(hay[0].code):
            return []
        es_el = self._pide("ft", isin, f"{_FT}/etfs/tearsheet/summary", {"s": f"{hay[0].code}:{self.moneda}"},
                           lambda r: f"<td>{isin}</td>" in r.text)
        return [Candidato(hay[0].ref, isin, hay[0].name)] if es_el else []  # una bolsa basta: en la misma moneda valen lo mismo

    # ---------- precios e IPC ----------

    def precios(self, ref: str, desde: str) -> list[tuple[str, float]]:
        fuente, _, resto = ref.partition(":")
        if fuente == "qf":
            ficha = self._ficha_qf(resto)
            return ficha[1] if ficha else []
        if fuente != "ft":  # el fondo inventado de la demo
            return []

        def lee(r: httpx.Response) -> list[tuple[str, float]]:
            return [(datetime.strptime(d, "%B %d, %Y").date().isoformat(), float(p.replace(",", "")))
                    for d, p in _FT_FILA.findall(r.json()["html"])]
        return self._pide("ft", resto, f"{_FT}/equities/ajax/get-historical-prices",
                          {"startDate": desde.replace("-", "/"), "endDate": date.today().strftime("%Y/%m/%d"),
                           "symbol": resto}, lee)

    def ipc(self, codigo: str, meses: int) -> list[tuple[str, float]]:
        """El índice de precios de un país, mes a mes. Solo el INE recibe cuántos meses; los demás dan siempre lo mismo."""
        if codigo == "GB":
            return self._pide("ons", "IPC", _ONS, {}, lambda r: [
                (f"{m['year']}-{_MESES_EN.index(m['date'][5:8]) + 1:02d}", float(m["value"])) for m in r.json()["months"]])
        if codigo == "US":
            este = date.today().year  # shortcut: 20 años, en dos veces porque sin clave da 10 como mucho; con inversiones más antiguas, otra más
            return [x for fin in (este - 10, este) for x in self._ipc_bls(fin - 9, fin)]
        if codigo != pais.ESPANA:
            return self._ipc_eurostat("EL" if codigo == "GR" else codigo)
        return self._pide("ine", "IPC general", _INE, {"nult": meses}, lambda r: [
            (f"{d['Anyo']}-{d['FK_Periodo']:02d}", float(d["Valor"])) for d in r.json()["Data"]])

    def _ipc_eurostat(self, geo: str) -> list[tuple[str, float]]:
        def lee(r: httpx.Response) -> list[tuple[str, float]]:
            d = r.json()
            meses = d["dimension"]["time"]["category"]["index"]
            if len(meses) != prod(d["size"]):  # más de una serie: no se sabría cuál es cuál
                raise ValueError
            return [(m, float(d["value"][str(i)])) for m, i in meses.items() if d["value"].get(str(i)) is not None]
        return self._pide("eurostat", geo, _EUROSTAT, {"geo": geo, "coicop18": "TOTAL", "unit": "I25"}, lee)

    def _ipc_bls(self, desde: int, hasta: int) -> list[tuple[str, float]]:
        def lee(r: httpx.Response) -> list[tuple[str, float]]:
            d = r.json()
            if d["status"] != "REQUEST_SUCCEEDED":  # responde 200 también cuando se pasa el cupo del día
                raise ValueError
            return [(f"{x['year']}-{x['period'][1:]}", float(x["value"])) for x in d["Results"]["series"][0]["data"]
                    if x["value"] != "-" and x["period"] != "M13"]  # «-»: mes que no se publicó; M13: la media del año
        return self._pide("bls", "IPC", _BLS, {"startyear": desde, "endyear": hasta}, lee)


def candidatos_json(cands: list[Candidato]) -> str:
    return json.dumps([asdict(c) for c in cands], ensure_ascii=False)
