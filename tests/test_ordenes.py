"""La línea de órdenes en otro idioma: ni la ayuda ni lo que escribe cada orden se quedan en castellano, y en castellano todo sigue igual."""

import ast
import json
import re
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest
import typer
from rich.console import Console
from typer.testing import CliRunner

from moooney import cli, envfile, espacios, idioma
from moooney.db import repo
from moooney.demo import build_demo
from moooney.nombres import legible
from tests.conftest import REPO_ROOT, make_santander_xlsx
from tests.test_idioma import FECHA


@pytest.fixture(autouse=True)
def casa(tmp_path, monkeypatch):
    monkeypatch.setenv("MOOONEY_HOME", str(tmp_path / "casa"))
    monkeypatch.setenv("MOOONEY_OFFLINE", "1")
    monkeypatch.setenv(idioma.VARIABLE, "")  # como si no estuviera, y al acabar se quita lo que se lea de un .env
    monkeypatch.setattr(envfile, "_de_fichero", {})
    monkeypatch.setattr(cli, "console", Console(width=400))  # sin partir líneas
    monkeypatch.setattr("typer.rich_utils.MAX_WIDTH", 400)
    monkeypatch.setattr("typer.rich_utils.FORCE_TERMINAL", False)  # en GitHub Actions, Typer pone colores aunque nadie los vea


@pytest.fixture
def marcas(monkeypatch):
    """Cada frase traducida sale entre ⟦ ⟧: lo que quede fuera se ha escrito sin `_`."""
    class Marcas:
        gettext = staticmethod(lambda t: f"⟦{t}⟧")
        ngettext = staticmethod(lambda uno, varios, n: f"⟦{uno if n == 1 else varios}⟧")

    monkeypatch.setenv(idioma.VARIABLE, "en")
    monkeypatch.setattr(idioma, "_traducciones", lambda _codigo: Marcas)


def _corre(*orden, escribe=None) -> str:
    return CliRunner().invoke(cli.app, [str(o) for o in orden], input=escribe).output


def _fuera(texto: str) -> set[str]:
    """Las palabras que no han pasado por `_`."""
    while (sin := re.sub(r"⟦[^⟦⟧]*⟧", " ", texto)) != texto:
        texto = sin
    texto = re.sub(r"⟦[^│]*│", " ", texto)  # en la lista de órdenes, Typer solo pone el primer párrafo
    return set(re.findall(r"[^\W\d_]{3,}", FECHA.sub(" ", re.sub(r"--[\w-]+", " ", texto))))


def _ordenes(orden=None, ruta=()):
    orden = orden or typer.main.get_command(cli.app)
    yield ruta
    for nombre, otra in getattr(orden, "commands", {}).items():
        yield from _ordenes(otra, (*ruta, nombre))


DE_TYPER = set("""Usage root OPTIONS COMMAND ARGS Arguments Options Commands bool int str float path required default open site
    Install Show completion for the current shell copy customize installation this message and exit""".split())


def test_la_ayuda_de_todas_las_ordenes_se_traduce(marcas):
    ordenes = list(_ordenes())
    nombres = {p for ruta in ordenes for nombre in ruta for p in nombre.split("-")}
    assert len(ordenes) > 25
    sueltas = {ruta: s for ruta in ordenes if (s := _fuera(_corre(*ruta, "--help")) - DE_TYPER - nombres - {"question", "csv", "qif", "ofx"})}
    assert not sueltas


@pytest.mark.parametrize(("idioma_salida", "fecha", "concepto", "importe", "orden", "decimal"), [
    ("es", "Fecha", "Concepto", "Importe", "día/mes/año", "Separador decimal: ,"),
    ("en", "Date", "Description", "Amount", "day/month/year", "Decimal separator: ,"),
])
def test_inspect_explica_csv_desconocido_sin_datos(tmp_path, monkeypatch, idioma_salida, fecha, concepto, importe, orden, decimal):
    monkeypatch.setenv(idioma.VARIABLE, idioma_salida)
    ruta = tmp_path / "inventado.CSV"
    contenido = "Cabecera inventada;Date;Amount\nMuestra reservada;25/08/2024;-321,45\nOtra muestra;26/08/2024;879,23\n"
    ruta.write_text(contenido, encoding="utf-8")
    r = CliRunner().invoke(cli.app, ["inspect", str(ruta)])
    assert r.exit_code == 1  # el formato se propone, no se ha aprendido
    assert all(f"{i}: {rol}" in r.output for i, rol in enumerate([concepto, fecha, importe], start=1))
    assert orden in r.output and decimal in r.output
    assert not any(dato in r.output for dato in ("Cabecera inventada", "Muestra reservada", "Otra muestra", "25/08/2024", "321,45", "879,23"))
    assert ruta.read_text(encoding="utf-8") == contenido
    assert not list((tmp_path / "casa").rglob("*.db"))


def test_inspect_sin_cabecera_no_muestra_la_primera_fila(tmp_path):
    ruta = tmp_path / "inventado.csv"
    ruta.write_text("3/4/24;Muestra oculta;-4,56\n4/5/24;Otra muestra;7,89\n", encoding="utf-8")
    r = CliRunner().invoke(cli.app, ["inspect", str(ruta)])
    assert r.exit_code == 1
    assert "1: Fecha" in r.output and "2: Concepto" in r.output and "3: Importe" in r.output
    assert "por confirmar" in r.output
    assert not any(dato in r.output for dato in ("Muestra oculta", "Otra muestra", "3/4/24", "4,56", "7,89"))


def test_inspect_csv_enorme_no_se_salta_el_limite(tmp_path, monkeypatch):
    monkeypatch.setattr("moooney.ingest.leer.MAX_BYTES", 20)
    ruta = tmp_path / "enorme.csv"
    ruta.write_text("Cabecera;Date;Amount\nMuestra;25/08/2024;-321,45\n", encoding="utf-8")
    r = CliRunner().invoke(cli.app, ["inspect", str(ruta)])
    assert r.exit_code == 1 and "ocupa más de" in r.output and "Columnas detectadas" not in r.output


def test_inspect_csv_ilegible_conserva_su_error(tmp_path):
    ruta = tmp_path / "ilegible.csv"
    ruta.write_text("nada", encoding="utf-8")
    r = CliRunner().invoke(cli.app, ["inspect", str(ruta)])
    assert r.exit_code == 1
    assert "no encuentro columnas" in r.output and "Separador decimal" not in r.output


ESTADO_VACIO = {"transactions": 0, "date_min": None, "date_max": None, "uncategorized": 0,
                "imports": 0, "last_import_at": None}
ESTADO_LLENO = {"transactions": 2, "date_min": "2025-02-03", "date_max": "2025-03-04",
                "uncategorized": 1, "imports": 1, "last_import_at": "2025-03-05T09:00:00"}


def _datos_estado(base):
    with closing(repo.connect(base)) as conn, conn:
        importacion = repo.insert_import(conn, sha256="huella inventada", filename="extracto inventado.csv",
                                         imported_at=ESTADO_LLENO["last_import_at"], rows_total=2, rows_new=2,
                                         date_min=ESTADO_LLENO["date_min"], date_max=ESTADO_LLENO["date_max"])
        conn.executemany(
            "INSERT INTO transactions (fingerprint, date, concept, amount, balance, account, created_at, import_id, category)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [("inventada uno", "2025-02-03", "Comercio inventado", -31.23, 999.99, "cuenta inventada",
              ESTADO_LLENO["last_import_at"], importacion, "Compras"),
             ("inventada dos", "2025-03-04", "Otra muestra inventada", 98.76, 1098.75, "cuenta inventada",
              ESTADO_LLENO["last_import_at"], importacion, None)],
        )


def test_status_json_sin_datos():
    r = CliRunner().invoke(cli.app, ["status", "--json"])
    assert r.exit_code == 0
    assert json.loads(r.stdout) == ESTADO_VACIO


@pytest.mark.parametrize("idioma_salida", ["es", "en"])
def test_status_json_solo_agregados(monkeypatch, idioma_salida):
    monkeypatch.setenv(idioma.VARIABLE, idioma_salida)
    _datos_estado(cli.load_settings().paths.db_path)
    r = CliRunner().invoke(cli.app, ["status", "--json"])
    assert r.exit_code == 0 and not r.stderr
    assert json.loads(r.stdout) == ESTADO_LLENO
    assert not any(dato in r.stdout for dato in ("Comercio inventado", "cuenta inventada", "extracto inventado", "31.23", "999.99"))
    # Sin la opción, sigue la tabla; el idioma no cambia las claves ni los valores del JSON.
    tabla = CliRunner().invoke(cli.app, ["status"])
    assert tabla.exit_code == 0
    assert ("Transacciones" if idioma_salida == "es" else "Transactions") in tabla.output


def test_status_json_respeta_moneda():
    ajustes = cli.load_settings()
    clave = espacios.abre(ajustes, "USD")
    _datos_estado(espacios.todos(ajustes)[clave].paths.db_path)
    cli_runner = CliRunner()
    dolares = cli_runner.invoke(cli.app, ["--moneda", "USD", "status", "--json"])
    euros = cli_runner.invoke(cli.app, ["status", "--json"])
    assert dolares.exit_code == euros.exit_code == 0
    assert json.loads(dolares.stdout) == ESTADO_LLENO
    assert json.loads(euros.stdout) == ESTADO_VACIO


def test_en_castellano_la_ayuda_es_la_escrita_en_el_codigo():
    ayuda = _corre("reset", "--help")
    assert "Empezar de cero: borra movimientos, importaciones y los Excel de la carpeta de entrada." in ayuda
    assert "Conserva la memoria de comercios, los presupuestos y la configuración. No se puede deshacer." in ayuda
    assert "Borrar de verdad; sin esto solo cuenta." in ayuda and "Ruta a settings.yaml." in ayuda
    assert "Usage: root inspect [OPTIONS] {ruta}" in _corre("inspect", "--help")
    assert re.search(r"--moneda\s+CÓDIGO\s+Con varias monedas, las cuentas de esa \(USD\)\.", _corre("--help"))


def test_el_idioma_de_ajustes_vale_para_la_ayuda_y_no_se_escribe_nada(tmp_path):
    """Está en data/.env, que se lee al abrir la configuración: la ayuda sale antes."""
    cfg = build_demo(tmp_path / "demo", source_config=REPO_ROOT / "config", months=2)
    datos = tmp_path / "demo" / ".env"
    datos.write_text("MOOONEY_IDIOMA=en\n", encoding="utf-8")
    for orden in (("ingest", "--config", cfg, "--help"), ("ingest", f"--config={cfg}", "--help")):
        assert "Import new statements" in _corre(*orden)
    assert datos.read_text(encoding="utf-8") == "MOOONEY_IDIOMA=en\n"
    assert "Transactions" in _corre("status", "--config", cfg)
    datos.write_text("MOOONEY_IDIOMA=es\n", encoding="utf-8")
    assert "Importa los Excel nuevos" in _corre("ingest", "--config", cfg, "--help")
    assert "Transacciones" in _corre("status", "--config", cfg)
    # sin --config, la de MOOONEY_HOME; y sin instalar nada todavía, pedir la ayuda no crea la carpeta
    _corre("ingest", "--help")
    assert not (tmp_path / "casa").exists()
    cli.load_settings()
    (tmp_path / "casa" / "data").mkdir()
    (tmp_path / "casa" / "data" / ".env").write_text("MOOONEY_IDIOMA=en\n", encoding="utf-8")
    assert "Import new statements" in _corre("ingest", "--help") and "Mark all as seen" in _corre("alerts", "--help")


# identificadores: van igual en los dos idiomas
FIJO = set("""moooney EUR USD IBAN MOOONEY OFFLINE status enrich dry run nominatim searxng duckduckgo https openstreetmap org search format jsonv countrycodes
    rule clef web user source flow type expense income transfer internal investment card settlement critical warning info budget anomalous amount price increase
    bank fee alerts ack all config yaml santander concept date value balance Usage root OPTIONS Try help for Error manual antes restaurar settings
    otpauth totp issuer secret SECRET TOTP eval modelo test clean movimientos csv reports Enter""".split())


def test_lo_que_escriben_las_ordenes_se_traduce(marcas, tmp_path, monkeypatch):
    from moooney.categorize.evaluate import EvalReport

    demo = tmp_path / "demo"
    cfg = build_demo(demo, source_config=REPO_ROOT / "config", months=8)
    bueno, malo = make_santander_xlsx(tmp_path / "bueno.xlsx"), tmp_path / "malo.xlsx"
    malo.write_bytes(b"nada")
    (demo / "excel").mkdir(exist_ok=True)
    etiquetas = tmp_path / "etiquetas.csv"
    etiquetas.write_text("key,category,flow_type\nTESCO,Alimentacion,expense\n", encoding="utf-8")
    with sqlite3.connect(demo / "moooney.db") as conn:
        datos = " ".join(f"{x} {legible(x)}" for fila in conn.execute("SELECT DISTINCT concept, concept_clean FROM transactions") for x in fila)
    hechas = {}

    def corre(*orden, escribe=None):
        hechas[" ".join(map(str, orden))] = _corre(*orden, "--config", cfg, escribe=escribe)

    for orden in ("status", "merchants", "metrics", "recurring --all", "budget show", "budget init", "budget init --force", "budget set Ocio 1250", "budget set Ocio 0",
                  "budget set Nada 1", "alerts", "alerts --ack 1", "alerts --ack-all", "report", "export", "backup --list", "backup", "backup --list",
                  "backup --restore no.db", "dedupe", "dedupe --apply", "reset", "categorize --dry-run", "categorize --no-llm --enrich --refresh-rules",
                  "enrich --dry-run", "enrich", "eval-modelo", "ask hola", "watch --once", "ingest"):
        corre(*orden.split())
    corre("enrich", "--dry-run", "--out", tmp_path / "lista.txt")
    corre("inspect", bueno)
    corre("inspect", malo)
    corre("review", "--threshold", "1.1", escribe="999\n1\n99\n1\n2\n\nq\n")
    # un extracto nuevo, uno repetido y uno que no se lee
    for nombre in ("uno.xlsx", "otro.xlsx"):
        (demo / "excel" / nombre).write_bytes(bueno.read_bytes())
    (demo / "excel" / "malo.xlsx").write_bytes(b"nada")
    corre("ingest")
    corre("watch", "--once")
    # la medida del modelo, sin modelo
    monkeypatch.setattr(cli, "offline_enabled", lambda: False)
    monkeypatch.setattr(cli, "evaluate", lambda *a, **k: EvalReport(total=3, missing=["TESCO"], errors=1, misses=[("TESCO", "Ocio", "Salud", 0.5)],
                                                                    flow_misses=[("TESCO", "expense", "income")]))
    monkeypatch.setenv("LITELLM_BASE_URL", "http://127.0.0.1:9/v1")
    monkeypatch.setenv("MOOONEY_LLM_MODEL", "modelo")
    corre("eval-modelo", "--labels", etiquetas)
    assert "⟦FALLO⟧" in hechas[f"eval-modelo --labels {etiquetas}"]
    hechas["sin moneda"] = _corre("--moneda", "XXX", "status", "--config", cfg)
    hechas["demo"] = _corre("demo", "--target", tmp_path / "otra")
    hechas["totp-secret"] = re.sub(r"secret=\w+|SECRET=\w+", "", _corre("totp-secret"), flags=re.I)
    hechas["sin config"] = _corre("status", "--config", "no.yaml")
    for orden in ("reset --yes", "metrics", "alerts", "budget show", "budget init --force"):
        corre(*orden.split())
    datos = set(re.findall(r"[^\W\d_]{3,}", f"{datos} {tmp_path} bueno malo uno otro Nada etiquetas lista demo otra excel xlsx backups casa data XXX uv"
                                            " Movimientos cuenta Fecha Operación Valor Concepto Importe Saldo Divisa"))
    sueltas = {orden: s for orden, texto in hechas.items() if (s := _fuera(texto) - FIJO - datos)}
    assert not sueltas


def test_cifras_y_categorias_como_en_la_web(tmp_path, monkeypatch):
    cfg = build_demo(tmp_path / "demo", source_config=REPO_ROOT / "config", months=2)
    assert "Ocio: 1,250 €/mes" in _corre("budget", "set", "Ocio", 1250, "--config", cfg)
    assert "categoría desconocida: 'Food'" in _corre("budget", "set", "Food", 1, "--config", cfg)
    assert re.search(r"-\d,\d{3}\.\d\d €", _corre("merchants", "--config", cfg))
    monkeypatch.setenv(idioma.VARIABLE, "en")
    # donde se lee «Leisure», se puede escribir «Leisure»
    assert "Leisure: €1,250/mo" in _corre("budget", "set", "Leisure", 1250, "--config", cfg) == _corre("budget", "set", "Ocio", 1250, "--config", cfg)
    assert re.search(r"-€\d,\d{3}\.\d\d", _corre("merchants", "--config", cfg))
    por_nombre, por_clave = (_corre("export", "--category", c, "--out", tmp_path / "x.csv", "--config", cfg) for c in ("Food", "Alimentacion"))
    assert por_nombre == por_clave and not por_nombre.startswith("0 ")


def test_ninguna_orden_escribe_texto_sin_traducir():
    """También las que no se ejecutan aquí (web, snapshot, el resumen de `enrich`…)."""
    fuente = Path(cli.__file__).read_text(encoding="utf-8")
    salidas, sueltas = {"print", "input", "Table", "add_row", "add_column"}, []

    def nombre(n: ast.Call) -> str:
        return n.func.attr if isinstance(n.func, ast.Attribute) else getattr(n.func, "id", "")

    def textos(n: ast.AST):
        if isinstance(n, ast.Call) and nombre(n) in {"_", "ngettext"}:
            assert not isinstance(n.args[0], ast.JoinedStr), f"línea {n.lineno}: los huecos van con nombre, no en una f-string"
        elif isinstance(n, ast.Subscript):  # fila["clave"]
            yield from textos(n.value)
        elif isinstance(n, ast.Constant) and isinstance(n.value, str):
            yield n
        elif not isinstance(n, ast.keyword) or n.arg in {None, "title"}:
            for hijo in ast.iter_child_nodes(n):
                yield from textos(hijo)

    for n in ast.walk(ast.parse(fuente)):
        if isinstance(n, ast.Call) and nombre(n) in salidas:
            for t in (t for a in [*n.args, *n.keywords] for t in textos(a)):
                if _fuera(re.sub(r"\[[^\]]*\]", " ", t.value)) - FIJO - {"uvicorn", "moneda"}:
                    sueltas.append((t.lineno, t.value))
    assert not sueltas


def test_exporta_demo_en_tres_formatos(tmp_path):
    from moooney.export import transactions_csv, transactions_ofx, transactions_qif

    demo = tmp_path / "demo"
    cfg = build_demo(demo, source_config=REPO_ROOT / "config", months=2)
    runner = CliRunner()
    with closing(repo.connect(demo / "moooney.db")) as conn:
        for formato, exportar in (("csv", transactions_csv), ("qif", transactions_qif), ("ofx", transactions_ofx)):
            ruta = tmp_path / "salida" / f"prueba.{formato}"
            args = ["export", "--config", str(cfg), "--out", str(ruta), "--category", "Alimentacion"]
            resultado = runner.invoke(cli.app, [*args, "--format", formato])
            assert resultado.exit_code == 0, resultado.output
            texto, n = exportar(conn, category="Alimentacion")
            assert n > 0
            escrito = ruta.read_text(encoding="utf-8-sig" if formato == "csv" else "utf-8")
            hora = re.compile("<DTSERVER>[0-9]+")
            assert hora.sub("", escrito) == hora.sub("", texto)
            if formato == "csv":
                ruta.unlink()
                assert runner.invoke(cli.app, args).exit_code == 0
                assert ruta.read_bytes().startswith(b"\xef\xbb\xbf")
                assert ruta.read_text(encoding="utf-8-sig") == texto
    assert runner.invoke(cli.app, ["export", "--format", "pdf", "--config", str(cfg)]).exit_code == 2
