"""Las fichas de docs/catalogos arrancan lo mismo que docs/compose.yml, y como se ven desde la red, siempre piden contraseña."""

from pathlib import Path
from xml.etree import ElementTree

import yaml

DOCS = Path(__file__).parents[1] / "docs"


def test_las_fichas_van_a_la_par_del_compose_y_piden_contraseña():
    base = yaml.safe_load((DOCS / "compose.yml").read_text("utf-8"))["services"]["moooney"]
    casa = yaml.safe_load((DOCS / "catalogos/casaos.yml").read_text("utf-8"))["services"]["moooney"]
    nas = yaml.safe_load((DOCS / "catalogos/truenas.yml").read_text("utf-8"))["services"]["moooney"]
    for k in ("image", "read_only", "tmpfs", "cap_drop", "security_opt", "extra_hosts", "restart"):
        assert casa[k] == nas[k] == base[k], k
    assert casa["environment"]["MOOONEY_HOME"] == base["environment"]["MOOONEY_HOME"] == casa["volumes"][0]["target"]
    assert nas["environment"]["MOOONEY_HOME"] == nas["volumes"][0].split(":")[1]
    for ficha in (casa, nas):
        assert ficha["environment"]["MOOONEY_PASSWORD"].startswith("${MOOONEY_PASSWORD:?")

    raid = ElementTree.parse(DOCS / "catalogos/unraid.xml").getroot()
    assert raid.findtext("Repository") == base["image"]
    extra = raid.findtext("ExtraParams").split()
    assert [extra[i + 1] for i, x in enumerate(extra) if x == "--tmpfs"] == base["tmpfs"]
    assert {"--read-only", "--cap-drop=ALL", "--security-opt=no-new-privileges"} <= set(extra)
    campos = {c.get("Target"): c for c in raid.iter("Config")}
    assert campos["MOOONEY_HOME"].text == campos["/moooney"].get("Target")
    clave = campos["MOOONEY_PASSWORD"]
    assert clave.get("Required") == clave.get("Mask") == "true" and not clave.text
