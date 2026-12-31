"""El anonimizador de los commits (.githooks). Los datos «reales» de aquí también son inventados."""

import importlib.util
import os
import subprocess
import sys
from pathlib import Path

import pytest

GANCHOS = Path(__file__).resolve().parent.parent / ".githooks"
_spec = importlib.util.spec_from_file_location("anonimiza", GANCHOS / "anonimiza.py")
an = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(an)

# Partidos para que este fichero no salte él mismo: válidos por su forma, de nadie.
TARJETA = "4539 5787 " + "6362 1486"
IBAN = "ES79 2100 0813 " + "6101 2345 9876"
LISTA = {an.huella("num", "7654098"), an.huella("nom", "LUPE FICTICIA PRUEBA"), an.huella("imp", "321.09"),
         an.huella("mov", "2026-11-06 7.35")}


def _iban_valido() -> str:
    cuerpo = IBAN.replace(" ", "")[4:]
    resto = int("".join(str(int(c, 36)) for c in cuerpo + "ES00")) % 97
    return f"ES{98 - resto:02d}{cuerpo}"


@pytest.mark.parametrize(("antes", "despues"), [
    (f"tarjeta {TARJETA} fin", "tarjeta 0000 0000 0000 0000 fin"),
    ("CONTRATO 0049 1111 502 7654098 1", "CONTRATO 0000 0000 000 0000000 0"),
    ("BIZUM A FAVOR DE Lupe Ficticia Prueba CONCEPTO: CENA", "BIZUM A FAVOR DE Persona Inventada CONCEPTO: CENA"),
    ("DE LUPE FICTICIA PRUEBA,", "DE PERSONA INVENTADA,"),
    ("mete(-321.09), luego 321,09 €", "mete(-111.11), luego 111,11 €"),
    ('("06/11/2026", "TIENDA", "-7,35€")', '("06/11/2026", "TIENDA", "-111,11€")'),
    ("escribe a alguien" + "@gmail.com", "escribe a persona@ejemplo.es"),
])
def test_cambia_lo_real(antes, despues):
    nueva, visto = an.limpia(antes, LISTA, {})
    assert nueva == despues and visto
    assert an.limpia(nueva, LISTA, {}) == (nueva, [])


def test_iban_valido():
    assert an.limpia(f"cuenta {_iban_valido()} fin", set(), {})[1] == ["IBAN"]


@pytest.mark.parametrize("linea", [
    'IBAN = "ES9121000418450200051332"', "tarjeta 4000 0000 0000 0002", "v1.42.3 del 2026-11-06", "7,35 € en otra fecha",
    "CONTRATO 0000 2222 333 0004444 1", "Lupe Ficticia, sin el segundo apellido", "50 € de 1.234 €", "12345678Z",
])
def test_no_toca_lo_inventado(linea):
    assert an.limpia(linea, LISTA, {}) == (linea, [])


def test_el_commit_se_para_y_el_fichero_queda_limpio(tmp_path):
    def git(*a):
        return subprocess.run(["git", "-c", "user.name=x", "-c", "user.email=x@ejemplo.es", *a], cwd=tmp_path,
                              env=env, capture_output=True, encoding="utf-8")

    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")} | {"GIT_CONFIG_GLOBAL": os.devnull}
    env["PYTHONIOENCODING"] = "cp1252"  # como Python en Windows al escribir en una tubería
    env["PATH"] = f"{Path(sys.executable).parent}{os.pathsep}{env['PATH']}"
    git("init", "-q")
    git("config", "core.hooksPath", str(GANCHOS))
    f = tmp_path / "nota.md"
    f.write_text(f"uno\n{TARJETA}\ntres\n", encoding="utf-8")
    git("add", "nota.md")
    r = git("commit", "-m", "primero")
    assert r.returncode == 1 and "nota.md:2: tarjeta" in r.stderr and TARJETA not in r.stderr
    assert "había datos reales" in r.stderr
    assert f.read_text(encoding="utf-8") == "uno\n0000 0000 0000 0000\ntres\n"
    git("add", "nota.md")
    assert git("commit", "-m", f"con {TARJETA}").returncode == 0
    assert git("log", "-1", "--format=%s").stdout.strip() == "con 0000 0000 0000 0000"


def test_los_ganchos_bajan_con_finales_de_linea_de_linux():
    """Con `core.autocrlf`, lo habitual en Git para Windows, un `#!/bin/sh` acabado en CRLF no arranca."""
    ficheros = sorted(f".githooks/{p.name}" for p in GANCHOS.iterdir() if p.is_file())
    r = subprocess.run(["git", "check-attr", "eol", "--", *ficheros], cwd=GANCHOS.parent, capture_output=True, encoding="utf-8", check=True)
    assert r.stdout.splitlines() == [f"{f}: eol: lf" for f in ficheros]
