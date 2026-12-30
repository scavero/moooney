"""El aviso de datos bancarios en las issues (.github/scripts). Todo inventado y partido para que el anonimizador no salte."""

import importlib.util
import json
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("revisa_issue", RAIZ / ".github/scripts/revisa_issue.py")
rev = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(rev)

TARJETA = "4539 5787 " + "6362 1486"
_CUERPO = "21000813" + "610123459876"
IBAN = f"ES{98 - int(_CUERPO + '142800') % 97:02d}{_CUERPO}"
ADJUNTO = "[movs.CSV](https://github.com/user-attachments/files/123/movs.CSV)"


@pytest.mark.parametrize(("texto", "clase"), [
    (f"my account is {IBAN} ok", "IBAN"),
    (f"paid with {TARJETA}.", "card"),
    (f"here it is {ADJUNTO}", "attached"),
    ("[a](https://github.com/scavero/moooney/files/9/extracto.n43)", "attached"),
])
def test_avisa(texto, clase):
    [hallado] = rev.encuentra(texto)
    assert clase in hallado


@pytest.mark.parametrize("texto", [
    "",
    "my file.csv does not load, see src/moooney/ingest/perfil.py",
    "![shot](https://github.com/user-attachments/assets/0f0f-aaaa)",
    "[log](https://github.com/user-attachments/files/1/error.log)",
    "made up: card 4000 0000 0000 0002, account ES00 0000 0000 0000 0000 0000",
    "version 2.7.0 from 2026-12-30, amount 1.234,56",
])
def test_no_avisa(texto):
    assert rev.encuentra(texto) == []


def _corre(monkeypatch, tmp_path, evento, previos=""):
    llamadas = []
    monkeypatch.setattr(rev, "gh", lambda *a: llamadas.append(a) or previos)
    (tmp_path / "e.json").write_text(json.dumps(evento), encoding="utf-8")
    monkeypatch.setenv("GITHUB_EVENT_PATH", str(tmp_path / "e.json"))
    monkeypatch.setenv("GITHUB_REPOSITORY", "alguien/repo")
    assert rev.main() == 0
    return llamadas


def test_comenta_una_vez_y_sin_repetir_el_dato(monkeypatch, tmp_path):
    evento = {"issue": {"number": 7, "id": 1, "title": "x", "body": "nada"}, "comment": {"id": 55, "body": f"$(id) {IBAN} {TARJETA}"}}
    _, (ruta, _f, cuerpo) = _corre(monkeypatch, tmp_path, evento)
    assert ruta == "repos/alguien/repo/issues/7/comments"
    assert IBAN not in cuerpo and TARJETA not in cuerpo and "$(id)" not in cuerpo and "revisa-datos:55" in cuerpo
    assert len(_corre(monkeypatch, tmp_path, evento, previos="<!-- revisa-datos:55 -->")) == 1  # solo mira


def test_mira_el_titulo_y_calla_si_no_hay_nada(monkeypatch, tmp_path):
    assert _corre(monkeypatch, tmp_path, {"issue": {"number": 1, "id": 2, "title": IBAN, "body": None}})
    assert _corre(monkeypatch, tmp_path, {"issue": {"number": 1, "id": 2, "title": "hola", "body": None}}) == []
