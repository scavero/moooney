"""Datos de demostración: una base sintética para probar moooney sin datos reales.

`moooney demo` crea `data/demo/` con una configuración propia y algo más de dos años de movimientos inventados: los de todos los
meses (nómina, alquiler, suministros, suscripciones, supermercado, bizums, inversión, tarjeta), los de una vez al año (pagas extra,
seguros, vacaciones, Navidad), compras sueltas, una subida de precio, una devolución, algún aviso, límites y dos metas. Sirve para
ver la web con algo dentro, para enseñar el proyecto y para los tests.
"""

import random
import shutil
import sqlite3
from datetime import date, timedelta
from pathlib import Path

import yaml

from moooney import pais
from moooney.analytics.budgets import materialize_month, save_budgets_config
from moooney.analytics.goals import add_goal
from moooney.analytics.recurring import detect_recurring, store_recurring
from moooney.categorize.normalize import clean_concept, keys_version
from moooney.config import config_dir
from moooney.db import repo
from moooney.idioma import CASTELLANO, actual

SEED = 20261011

# (concepto base, categoría, subcategoría, flujo, importe base, variación, veces/mes, fuente, confianza)
MERCHANTS = [
    ("NOMINA EMPRESA FICTICIA SL", "Ingresos", "nomina", "income", 2520.0, 0.0, 1, "rule", 1.0),
    ("RECIBO ALQUILER PISO CENTRO", "Vivienda", "alquiler", "expense", -780.0, 0.0, 1, "rule", 1.0),
    ("RECIBO IBERDROLA CLIENTES", "Vivienda", "suministros", "expense", -62.0, 0.35, 1, "rule", 1.0),
    ("RECIBO AGUAS DE LA VILLA", "Vivienda", "suministros", "expense", -28.0, 0.2, 1, "rule", 1.0),
    ("RECIBO MOVISTAR FIBRA", "Vivienda", "telefonia e internet", "expense", -44.9, 0.0, 1, "rule", 1.0),
    ("NETFLIX", "Suscripciones", "streaming", "expense", -12.99, 0.0, 1, "rule", 1.0),
    ("SPOTIFY", "Suscripciones", "streaming", "expense", -10.99, 0.0, 1, "rule", 1.0),
    ("GIMNASIO FORMA FICTICIA", "Ocio", "deporte", "expense", -34.0, 0.0, 1, "clef", 0.82),
    ("SUSCRIPCION FONDO INDEXADO GLOBAL", "Ahorro e inversion", "fondos", "investment", -250.0, 0.0, 1, "rule", 1.0),
    ("LIQUIDACION DE TARJETAS DE CREDITO", "Tarjeta de credito", "liquidacion", "card_settlement", -180.0, 0.5, 1, "rule", 1.0),
    ("PAGO MOVIL EN MERCADONA", "Alimentacion", "supermercado", "expense", -48.0, 0.6, 6, "rule", 1.0),
    ("PAGO MOVIL EN EROSKI", "Alimentacion", "supermercado", "expense", -32.0, 0.6, 3, "rule", 1.0),
    ("PAGO MOVIL EN LIDL", "Alimentacion", "supermercado", "expense", -21.0, 0.6, 2, "rule", 1.0),
    ("PAGO MOVIL EN CAFETERIA GATO AZUL", "Alimentacion", "restaurantes", "expense", -4.2, 0.4, 5, "clef", 0.71),
    ("PAGO MOVIL EN TASCA DEL RIO", "Alimentacion", "restaurantes", "expense", -27.0, 0.5, 2, "clef_web", 0.88),
    ("PAGO MOVIL EN PIZZERIA LUNA", "Alimentacion", "restaurantes", "expense", -31.0, 0.3, 1, "clef", 0.64),
    ("PAGO MOVIL EN REPSOL", "Transporte", "combustible", "expense", -58.0, 0.3, 2, "rule", 1.0),
    ("PEAJE VIA-T AUTOPISTA", "Transporte", "peajes", "expense", -6.4, 0.2, 4, "rule", 1.0),
    ("PAGO MOVIL EN FARMACIA CENTRAL", "Salud", "farmacia", "expense", -14.0, 0.8, 1, "rule", 1.0),
    ("COMPRA EN AMAZON", "Compras", "online", "expense", -36.0, 0.9, 2, "rule", 1.0),
    ("PAGO MOVIL EN ZARA", "Compras", "ropa y calzado", "expense", -45.0, 0.7, 1, "rule", 1.0),
    ("BIZUM A FAVOR DE AMIGO", "Transferencias", "bizum enviado", "expense", -20.0, 0.8, 2, "rule", 1.0),
    ("BIZUM DE AMIGO", "Transferencias", "bizum recibido", "expense", 15.0, 0.8, 1, "rule", 1.0),
    ("TRASPASO A HUCHA VACACIONES", "Ahorro e inversion", "cuenta de ahorro o efectivo", "investment", -100.0, 0.0, 1, "rule", 1.0),
    ("PAGO MOVIL EN TIENDA RARA XYZ", "Otros", "otros", "expense", -19.0, 0.5, 1, "clef", 0.31),
    ("PAGO MOVIL EN SERVICIOS OPACOS", "Otros", "otros", "expense", -42.0, 0.3, 1, "clef", 0.44),
    ("COMISION MANTENIMIENTO CUENTA", "Comisiones bancarias", "comisiones", "expense", -8.0, 0.0, 1, "rule", 1.0),
]

# Lo de una vez al año: (mes, día, concepto, categoría, subcategoría, flujo, importe)
CADA_ANO = [
    (6, 19, "PAGA EXTRA EMPRESA FICTICIA SL", "Ingresos", "nomina", "income", 2150.0),
    (12, 18, "PAGA EXTRA EMPRESA FICTICIA SL", "Ingresos", "nomina", "income", 2150.0),
    (2, 12, "RECIBO SEGURO COCHE NORTE", "Seguros", "coche", "expense", -386.4),
    (11, 4, "RECIBO SEGURO HOGAR NORTE", "Seguros", "hogar", "expense", -142.3),
    (6, 26, "RECIBO AYUNTAMIENTO IMPUESTO VEHICULOS", "Impuestos y tasas", "trafico", "expense", -88.1),
    (9, 10, "MATRICULA ESCUELA DE IDIOMAS", "Educacion", "formacion", "expense", -195.0),
]
# Lo de una sola vez: (fecha, concepto, categoría, subcategoría, importe)
UNA_VEZ = [
    ("2024-12-12", "COMPRA EN JUGUETERIA TRENECITO", "Ocio", "regalos", -76.9),
    ("2025-03-18", "PAGO MOVIL EN CLINICA DENTAL MOLAR", "Salud", "medicina", -240.0),
    ("2025-06-30", "COMPRA EN VUELOS AIRE NORTE", "Ocio", "viajes", -264.5),
    ("2025-08-11", "PAGO MOVIL EN HOTEL MIRADOR DEL MAR", "Ocio", "viajes", -418.0),
    ("2025-08-13", "PAGO MOVIL EN MARISQUERIA EL FAROL", "Alimentacion", "restaurantes", -74.6),
    ("2025-10-09", "COMPRA EN MUEBLES ROBLE Y PINO", "Compras", "hogar y bricolaje", -329.0),
    ("2025-12-13", "PAGO MOVIL EN LIBRERIA PAPEL Y TINTA", "Ocio", "regalos", -58.4),
    ("2025-12-20", "COMPRA EN RELOJERIA LA HORA", "Ocio", "regalos", -94.0),
    ("2026-05-14", "COMPRA EN ELECTRONICA FARADAY", "Compras", "tecnologia", -449.0),
    ("2026-06-29", "COMPRA EN TRENES DEL SUR", "Ocio", "viajes", -188.2),
    ("2026-08-05", "PAGO MOVIL EN CASA RURAL EL SOTO", "Ocio", "viajes", -486.0),
    ("2026-08-07", "PAGO MOVIL EN MESON DEL PUERTO", "Alimentacion", "restaurantes", -61.8),
    ("2026-09-16", "DEVOLUCION COMPRA EN ZARA", "Compras", "ropa y calzado", 39.95),
]
# Compras sueltas, dos o tres al mes
SUELTAS = [
    ("PAGO MOVIL EN TEATRO DE LA VILLA", "Ocio", "cultura", -24.0), ("PAGO MOVIL EN CINE LUMIERE", "Ocio", "cultura", -15.8),
    ("PAGO MOVIL EN SIDRERIA ROMERO", "Alimentacion", "restaurantes", -38.5), ("PAGO MOVIL EN RAMEN KUMO", "Alimentacion", "restaurantes", -29.4),
    ("PAGO MOVIL EN FERRETERIA TORNILLO", "Compras", "hogar y bricolaje", -18.7), ("PAGO MOVIL EN DEPORTES CUMBRE", "Compras", "ropa y calzado", -52.0),
    ("PAGO MOVIL EN PARKING PLAZA MAYOR", "Transporte", "parking", -9.6), ("PAGO MOVIL EN OPTICA CLARA", "Salud", "medicina", -46.0),
    ("PAGO MOVIL EN FLORISTERIA CAMELIA", "Ocio", "regalos", -27.5), ("PAGO MOVIL EN AUTOBUSES DEL NORTE", "Transporte", "transporte publico", -19.9),
]

# Lo inventado, para quien no lee castellano: el generador es el mismo y al final se cambian los nombres.
EN_INGLES = {
    "NOMINA EMPRESA FICTICIA SL": "SALARY MADEUP STUDIO LTD", "PAGA EXTRA EMPRESA FICTICIA SL": "BONUS MADEUP STUDIO LTD",
    "RECIBO ALQUILER PISO CENTRO": "RENT CITY CENTRE FLAT", "RECIBO IBERDROLA CLIENTES": "NORTHWIND ENERGY", "RECIBO AGUAS DE LA VILLA": "VALLEY WATER",
    "RECIBO MOVISTAR FIBRA": "VODAFONE BROADBAND", "GIMNASIO FORMA FICTICIA": "FICTION FITNESS CLUB",
    "SUSCRIPCION FONDO INDEXADO GLOBAL": "GLOBAL INDEX FUND", "LIQUIDACION DE TARJETAS DE CREDITO": "MONTHLY CREDIT CARD BILL",
    "PAGO MOVIL EN MERCADONA": "TESCO", "PAGO MOVIL EN EROSKI": "ALDI", "PAGO MOVIL EN LIDL": "LIDL", "PAGO MOVIL EN CAFETERIA GATO AZUL": "BLUE CAT CAFE",
    "PAGO MOVIL EN TASCA DEL RIO": "RIVERSIDE TAVERN", "PAGO MOVIL EN PIZZERIA LUNA": "MOON PIZZA", "PAGO MOVIL EN REPSOL": "SHELL",
    "PEAJE VIA-T AUTOPISTA": "MOTORWAY TOLL", "PAGO MOVIL EN FARMACIA CENTRAL": "CENTRAL PHARMACY", "COMPRA EN AMAZON": "AMAZON", "PAGO MOVIL EN ZARA": "ZARA",
    "BIZUM A FAVOR DE AMIGO": "REVOLUT TRANSFER SENT", "BIZUM DE AMIGO": "REVOLUT TRANSFER RECEIVED", "TRASPASO A HUCHA VACACIONES": "HOLIDAY POT TRANSFER",
    "PAGO MOVIL EN TIENDA RARA XYZ": "ODD SHOP XYZ", "PAGO MOVIL EN SERVICIOS OPACOS": "MYSTERY SERVICES", "COMISION MANTENIMIENTO CUENTA": "ACCOUNT MAINTENANCE FEE",
    "RECIBO SEGURO COCHE NORTE": "NORTHERN CAR INSURANCE", "RECIBO SEGURO HOGAR NORTE": "NORTHERN HOME INSURANCE",
    "RECIBO AYUNTAMIENTO IMPUESTO VEHICULOS": "COUNCIL MOTOR TAX", "MATRICULA ESCUELA DE IDIOMAS": "LANGUAGE SCHOOL ENROLMENT",
    "COMPRA EN JUGUETERIA TRENECITO": "LITTLE TRAIN TOYS", "PAGO MOVIL EN CLINICA DENTAL MOLAR": "MOLAR DENTAL CLINIC",
    "COMPRA EN VUELOS AIRE NORTE": "NORTH AIR FLIGHTS", "PAGO MOVIL EN HOTEL MIRADOR DEL MAR": "SEA VIEW HOTEL",
    "PAGO MOVIL EN MARISQUERIA EL FAROL": "LIGHTHOUSE SEAFOOD", "COMPRA EN MUEBLES ROBLE Y PINO": "OAK FURNITURE WORKSHOP",
    "PAGO MOVIL EN LIBRERIA PAPEL Y TINTA": "PAPER TRAIL BOOKS", "COMPRA EN RELOJERIA LA HORA": "GOLDEN HOUR WATCHES",
    "COMPRA EN ELECTRONICA FARADAY": "FARADAY ELECTRONICS", "COMPRA EN TRENES DEL SUR": "SOUTHERN RAILWAYS",
    "PAGO MOVIL EN CASA RURAL EL SOTO": "GROVE COUNTRY HOUSE", "PAGO MOVIL EN MESON DEL PUERTO": "HARBOUR INN", "DEVOLUCION COMPRA EN ZARA": "ZARA REFUND",
    "PAGO MOVIL EN TEATRO DE LA VILLA": "TOWN THEATRE", "PAGO MOVIL EN CINE LUMIERE": "LUMIERE CINEMA", "PAGO MOVIL EN SIDRERIA ROMERO": "ORCHARD CIDER HOUSE",
    "PAGO MOVIL EN RAMEN KUMO": "KUMO RAMEN", "PAGO MOVIL EN FERRETERIA TORNILLO": "BOLT HARDWARE", "PAGO MOVIL EN DEPORTES CUMBRE": "SUMMIT SPORTS",
    "PAGO MOVIL EN PARKING PLAZA MAYOR": "MARKET SQUARE PARKING", "PAGO MOVIL EN OPTICA CLARA": "CLEAR VIEW OPTICIANS",
    "PAGO MOVIL EN FLORISTERIA CAMELIA": "CAMELLIA FLOWERS", "PAGO MOVIL EN AUTOBUSES DEL NORTE": "NORTHERN BUSES",
    # fuera de España no hay Bizum
    "bizum enviado": "a particular", "bizum recibido": "desde particular",
    "Viaje a las Azores": "Trip to the Azores", "Entrada del coche": "Car deposit", "Fondo Indexado Global (inventado)": "Global Index Fund (made up)",
    "demo_movimientos.xlsx": "demo_transactions.xlsx", "modelo-de-ejemplo": "example-model", "TASCA DEL RIO": "RIVERSIDE TAVERN",
    "Tasca del Río: amenity/restaurant (Calle Inventada, Toledo)": "Riverside Tavern: amenity/restaurant (Made Up Street, Dublin)",
}


def _t(texto: str) -> str:
    return texto if actual() == CASTELLANO else EN_INGLES.get(texto, texto)


def _ajuste(concept: str, sub: str, mes: int, hace: int) -> float:
    """Por cuánto se multiplica un importe habitual según la época y los meses que hace: la compra sube poco a poco, en el último
    medio año se reposta menos, la luz cuesta más en invierno y hubo una subida de sueldo."""
    if sub == "supermercado":
        return max(1 - 0.012 * hace, 0.6)
    if sub == "combustible" and hace > 6:
        return 1.4
    if concept == "RECIBO IBERDROLA CLIENTES" and mes in (11, 12, 1, 2):
        return 1.5
    return 0.95 if sub == "nomina" and hace > 9 else 1.0


def _month_iter(start: date, months: int):
    y, m = start.year, start.month
    for _ in range(months):
        yield y, m
        m += 1
        if m == 13:
            y, m = y + 1, 1


def generate_transactions(months: int = 26, end: date | None = None) -> list[dict]:
    """Movimientos sintéticos ordenados por fecha, con saldo acumulado."""
    rng = random.Random(SEED)
    end = end or date(2026, 10, 10)
    start_year, start_month = end.year, end.month - (months - 1)
    while start_month <= 0:
        start_month += 12
        start_year -= 1
    rows: list[dict] = []

    def suelto(dia: str, concept: str, cat: str, sub: str, amount: float, flow: str = "expense") -> None:
        rows.append({"date": dia, "concept": concept, "amount": round(amount, 2), "category": cat, "subcategory": sub,
                     "flow_type": flow, "source": "clef", "confidence": 0.9})

    aparte = random.Random(SEED + 1)  # las compras sueltas, con su propio azar: no mueven lo de todos los meses
    for y, m in _month_iter(date(start_year, start_month, 1), months):
        for mes, d, concept, cat, sub, flow, amount in CADA_ANO:
            if mes == m:
                suelto(f"{y}-{m:02d}-{d:02d}", concept, cat, sub, amount, flow)
        for concept, cat, sub, base in aparte.sample(SUELTAS, aparte.choice((2, 2, 3))):
            suelto(f"{y}-{m:02d}-{aparte.randint(2, 28):02d}", concept, cat, sub, base * aparte.uniform(0.75, 1.3))
        for concept, cat, sub, flow, base, var, per_month, source, conf in MERCHANTS:
            if flow in ("income", "investment", "transfer_internal", "card_settlement") or per_month == 1:
                days = [min(28, {"income": 1, "investment": 3, "transfer_internal": 5, "card_settlement": 25}.get(flow, rng.randint(2, 27)))]
                if concept.startswith("RECIBO"):
                    days = [rng.randint(3, 9)]
                if concept in ("NETFLIX", "SPOTIFY", "GIMNASIO FORMA FICTICIA", "COMISION MANTENIMIENTO CUENTA"):
                    days = [{"NETFLIX": 5, "SPOTIFY": 7, "GIMNASIO FORMA FICTICIA": 9, "COMISION MANTENIMIENTO CUENTA": 15}[concept]]
            else:
                days = sorted(rng.randint(1, 28) for _ in range(per_month))
            for d in days:
                amount = base * (1 + rng.uniform(-var, var)) if var else base
                amount *= _ajuste(concept, sub, m, (end.year - y) * 12 + end.month - m)
                # el gimnasio sube de precio en los dos últimos meses
                if concept == "GIMNASIO FORMA FICTICIA" and (y, m) >= (end.year, end.month - 1):
                    amount = -39.0
                day = date(y, m, d)
                if day > end:
                    continue
                rows.append({
                    "date": day.isoformat(), "concept": concept, "amount": round(amount, 2),
                    "category": cat, "subcategory": sub, "flow_type": flow,
                    "source": source, "confidence": conf,
                })
    for dia, concept, cat, sub, amount in UNA_VEZ:
        suelto(dia, concept, cat, sub, amount)
    rows = [r for r in rows if f"{start_year}-{start_month:02d}-01" <= r["date"] <= end.isoformat()]
    # una compra anómala reciente y un cargo duplicado
    rows.append({"date": (end - timedelta(days=4)).isoformat(), "concept": "PAGO MOVIL EN MERCADONA",
                 "amount": -215.4, "category": "Alimentacion", "subcategory": "supermercado",
                 "flow_type": "expense", "source": "rule", "confidence": 1.0})
    rows.append({"date": (end - timedelta(days=2)).isoformat(), "concept": "PAGO MOVIL EN PIZZERIA LUNA",
                 "amount": -31.0, "category": "Alimentacion", "subcategory": "restaurantes",
                 "flow_type": "expense", "source": "clef", "confidence": 0.64})
    rows.append({"date": (end - timedelta(days=2)).isoformat(), "concept": "PAGO MOVIL EN PIZZERIA LUNA",
                 "amount": -31.0, "category": "Alimentacion", "subcategory": "restaurantes",
                 "flow_type": "expense", "source": "clef", "confidence": 0.64})
    rows.sort(key=lambda r: r["date"])
    balance = 2400.0
    for r in rows:
        balance = round(balance + r["amount"], 2)
        r["balance"] = balance
    return rows


def build_demo(target: Path, *, source_config: Path | None = None, months: int = 26) -> Path:
    """Crea target/config/settings.yaml, target/moooney.db y devuelve la ruta del settings."""
    target = Path(target)
    source_config = source_config or config_dir()
    destino = target / "config"
    destino.mkdir(parents=True, exist_ok=True)
    (target / "excel").mkdir(exist_ok=True)
    (target / "clean").mkdir(exist_ok=True)
    for name in ("categories.yaml", "rules.yaml", "llm.yaml", "enrichment.yaml"):
        src = source_config / name
        if src.exists():
            shutil.copy(src, destino / name)
    base_settings = yaml.safe_load((source_config / "settings.yaml").read_text(encoding="utf-8"))
    base_settings["paths"] = {
        "excel_dir": str(target / "excel"),
        "clean_dir": str(target / "clean"),
        "db_path": str(target / "moooney.db"),
        "reports_dir": str(target / "reports"),
        "backups_dir": str(target / "backups"),
    }
    settings_path = destino / "settings.yaml"
    settings_path.write_text(yaml.safe_dump(base_settings, allow_unicode=True, sort_keys=False), encoding="utf-8")
    # el enriquecimiento de la demo siempre apagado: nada sale a Internet por probar
    enr = destino / "enrichment.yaml"
    if enr.exists():
        data = yaml.safe_load(enr.read_text(encoding="utf-8")) or {}
        data["enabled"] = False
        enr.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8")

    db_path = target / "moooney.db"
    if db_path.exists():
        db_path.unlink()
    conn = repo.connect(db_path)
    try:
        _populate(conn, [r | {"concept": _t(r["concept"]), "subcategory": _t(r["subcategory"])} for r in generate_transactions(months)])
        limites = {"Alimentacion": 520.0, "Transporte": 140.0, "Compras": 160.0, "Ocio": 120.0}
        save_budgets_config(destino / "budgets.yaml", limites)
        materialize_month(conn, "2026-10", limites, "user")
        add_goal(conn, _t("Viaje a las Azores"), 1500, 640, f"{date.today().year + 1}-07")
        add_goal(conn, _t("Entrada del coche"), 7000, 2600)
    finally:
        conn.close()
    return settings_path


def _demo_inversion(conn: sqlite3.Connection, first: str, last: str, now: str) -> None:
    """El fondo de la demo ya identificado, con precios e IPC inventados: la demo no sale a Internet."""
    y, m = int(first[:4]) - 1, int(first[5:7])
    meses = [f"{a}-{b:02d}" for a, b in _month_iter(date(y, m, 1), 60) if f"{a}-{b:02d}" <= last[:7]]
    with conn:
        conn.execute("INSERT INTO investments (key, state, ref, code, name, candidates, updated_at) VALUES"
                     " (?, 'confirmada', 'demo:1', 'ES0000000000', ?, '[]', ?)",
                     (clean_concept(_t("SUSCRIPCION FONDO INDEXADO GLOBAL")), _t("Fondo Indexado Global (inventado)"), now))
        conn.executemany("INSERT INTO investment_prices (ref, date, price) VALUES ('demo:1', ?, ?)",
                         [(f"{x}-01", round(10 * 1.006**i + (0.25 if i % 4 == 0 else 0), 4)) for i, x in enumerate(meses)])
        conn.executemany("INSERT INTO cpi (month, value) VALUES (?, ?)",
                         [(x, round(100 * 1.0022**i, 3)) for i, x in enumerate(meses[:-1])])


def _populate(conn: sqlite3.Connection, rows: list[dict]) -> None:
    now, tasca = "2026-10-10T12:00:00", _t("TASCA DEL RIO")
    with conn:
        pais.pon(conn, pais.ESPANA)
        conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('keys_version', ?)", (keys_version(),))  # sus claves ya son las de hoy
        conn.execute(
            "INSERT INTO imports (sha256, filename, imported_at, rows_total, rows_new, date_min, date_max)"
            " VALUES ('demo', ?, ?, ?, ?, ?, ?)",
            (_t("demo_movimientos.xlsx"), now, len(rows), len(rows), rows[0]["date"], rows[-1]["date"]),
        )
        merchants: dict[str, dict] = {}
        for i, r in enumerate(rows):
            key = clean_concept(r["concept"])
            conn.execute(
                "INSERT INTO transactions (fingerprint, date, value_date, concept, concept_clean, amount,"
                " balance, account, flow_type, category, subcategory, confidence, import_id, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, '****0000', ?, ?, ?, ?, 1, ?)",
                (f"demo-{i}", r["date"], r["date"], r["concept"], key, r["amount"], r["balance"],
                 r["flow_type"], r["category"], r["subcategory"], r["confidence"], now),
            )
            merchants.setdefault(key, r)
        for key, r in merchants.items():
            conn.execute(
                "INSERT OR IGNORE INTO merchants (key, category, subcategory, flow_type, source, confidence,"
                " updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (key, r["category"], r["subcategory"], r["flow_type"], r["source"], r["confidence"], now),
            )
        conn.execute(
            "INSERT INTO merchant_enrichment (key, provider, query, summary, place_types, url, helped, fetched_at)"
            " VALUES (?, 'nominatim', ?, ?,"
            " 'amenity/restaurant', NULL, 1, ?)",
            (tasca, tasca, _t("Tasca del Río: amenity/restaurant (Calle Inventada, Toledo)"), now),
        )
        conn.execute(
            "INSERT INTO web_calls (ts, provider, query, status, payload_hash) VALUES (?, 'nominatim', ?, 'hit', 'x')",
            (now, tasca),
        )
        conn.execute(
            "INSERT INTO llm_calls (ts, model, purpose, input_tokens, output_tokens, payload_hash)"
            " VALUES (?, ?, 'categorize', 480, 0, 'x')",
            (now, _t("modelo-de-ejemplo")),
        )
    _demo_inversion(conn, rows[0]["date"], rows[-1]["date"], now)
    store_recurring(conn, detect_recurring(conn, rows[-1]["date"]), now)
