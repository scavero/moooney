"""Los documentos con copia en inglés tienen los mismos apartados y diagramas: si uno gana uno, el otro también."""

import re
from pathlib import Path

import pytest

DOCS = Path(__file__).parents[1] / "docs"


def _forma(nombre: str) -> list[str]:
    """Nivel y número de cada apartado, y cada diagrama, en orden. El glosario solo va en inglés."""
    texto = (DOCS / nombre).read_text(encoding="utf-8").split("\n## Glossary\n")[0]
    return re.findall(r"^(#{1,6} (?:\d+\.)?|```mermaid)", texto, re.MULTILINE)


@pytest.mark.parametrize(("castellano", "ingles"), [("ARQUITECTURA.md", "ARCHITECTURE.md"), ("DISENO.md", "DESIGN.md")])
def test_mismos_apartados(castellano, ingles):
    assert _forma(castellano) == _forma(ingles)
