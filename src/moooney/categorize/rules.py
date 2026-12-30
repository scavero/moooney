"""Motor de reglas deterministas aplicadas sobre la clave de comercio.

La lista de config/rules.yaml está ordenada: la primera que casa gana.
Se casa con re.search sobre la clave normalizada (mayúsculas, sin acentos).
Esa lista es la de España. Fuera valen las de `paises/`: `comun.yaml` y, si lo hay, el fichero del país.
"""

import re
from pathlib import Path

import yaml
from pydantic import BaseModel

from moooney.categorize.taxonomy import Taxonomy
from moooney.config import config_dir
from moooney.pais import ESPANA

PAISES = Path(__file__).with_name("paises")
_COMPILED: dict[str, re.Pattern[str]] = {}


class Rule(BaseModel):
    pattern: str
    category: str
    subcategory: str
    flow_type: str


class RuleMatch(BaseModel):
    category: str
    subcategory: str
    flow_type: str
    pattern: str


def _compiled(pattern: str) -> re.Pattern[str]:
    if pattern not in _COMPILED:
        try:
            _COMPILED[pattern] = re.compile(pattern)
        except re.error as exc:
            raise ValueError(f"regex invalida en rules.yaml: {pattern!r} ({exc})") from exc
    return _COMPILED[pattern]


def _read_rules(path: Path) -> list[Rule]:
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return [Rule.model_validate(r) for r in data.get("rules", [])]


def load_rules(path: Path | None = None, taxonomy: Taxonomy | None = None, pais: str | None = ESPANA) -> list[Rule]:
    """Carga la lista ordenada de reglas y la valida contra la taxonomía. Sin país todavía (None), solo las comunes."""
    if path is None:
        path = config_dir() / "rules.yaml"
    if not path.exists():
        raise FileNotFoundError(f"no se encuentra la configuracion de reglas: {path}")
    if pais == ESPANA:
        rules = _read_rules(path)
    else:
        suyo = PAISES / f"{(pais or '').lower()}.yaml"
        rules = _read_rules(PAISES / "comun.yaml") + (_read_rules(suyo) if suyo.is_file() else [])
    # Reglas propias del usuario (comercios de su zona, servicios que usa): fuera de git y con
    # prioridad sobre las generales. Primero las escritas a mano, después las creadas en la web.
    web = path.with_name("rules.web.yaml")
    if web.is_file():
        rules = _read_rules(web) + rules
    local = path.with_name("rules.local.yaml")
    if local.is_file():
        rules = _read_rules(local) + rules
    for rule in rules:
        _compiled(rule.pattern)
        if taxonomy is None:
            continue
        if rule.category not in taxonomy.categories:
            raise ValueError(f"categoria desconocida en rules.yaml: {rule.category!r}")
        spec = taxonomy.categories[rule.category]
        if rule.subcategory not in spec.subcategories:
            raise ValueError(
                f"subcategoria {rule.subcategory!r} invalida para {rule.category!r} en rules.yaml"
            )
        if rule.flow_type not in taxonomy.flow_types:
            raise ValueError(f"flow_type desconocido en rules.yaml: {rule.flow_type!r}")
    return rules


def match_rules(key: str, rules: list[Rule]) -> RuleMatch | None:
    """Primera regla que casa con la clave, o None."""
    for rule in rules:
        if _compiled(rule.pattern).search(key):
            return RuleMatch(
                category=rule.category,
                subcategory=rule.subcategory,
                flow_type=rule.flow_type,
                pattern=rule.pattern,
            )
    return None
