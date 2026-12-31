"""Taxonomía cerrada de categorías, cargada de config/categories.yaml.

Las descripciones se envían literalmente a Clef-Flash como criteria de la
pregunta "category", por eso viven en configuración y no en código.
"""

import re
from pathlib import Path

import yaml
from pydantic import BaseModel

from moooney.config import config_dir
from moooney.idioma import CASTELLANO, N_, _, actual


class CategorySpec(BaseModel):
    flow_type: str
    description: str
    subcategories: list[str] = []


class Taxonomy(BaseModel):
    categories: dict[str, CategorySpec]
    flow_types: dict[str, str]

    @property
    def category_names(self) -> list[str]:
        return list(self.categories)

    @property
    def flow_type_names(self) -> list[str]:
        return list(self.flow_types)

    def default_flow_type(self, category: str) -> str:
        return self.categories[category].flow_type


def load_taxonomy(path: Path | None = None) -> Taxonomy:
    """Carga la taxonomía. Por defecto, la de `config_dir()`."""
    if path is None:
        path = config_dir() / "categories.yaml"
    if not path.exists():
        raise FileNotFoundError(_("no se encuentra la taxonomía: {fichero}", fichero=path))
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    taxonomy = Taxonomy.model_validate(data)
    invalidos = [f for f in taxonomy.categories.values() if f.flow_type not in taxonomy.flow_types]
    if invalidos:
        raise ValueError(_("flow_type desconocido en alguna categoría de categories.yaml"))
    return taxonomy


# Las categorías se guardan sin tilde (son claves: están en la base, en las reglas y en lo que se manda
# al modelo). En pantalla se escriben bien con este mapa de palabras; una categoría propia que no esté
# aquí se enseña tal cual.
_SIN_TILDE = {"alimentacion": "alimentación", "educacion": "educación", "inversion": "inversión", "credito": "crédito",
              "nomina": "nómina", "prestamo": "préstamo", "telefonia": "telefonía", "publico": "público",
              "tecnologia": "tecnología", "formacion": "formación", "trafico": "tráfico", "liquidacion": "liquidación"}
TILDES = {**_SIN_TILDE, **{k.capitalize(): v.capitalize() for k, v in _SIN_TILDE.items()}}
_TILDES_RE = re.compile(r"\b(" + "|".join(TILDES) + r")\b")


def con_tildes(text: str) -> str:
    """«Alimentacion» → «Alimentación». Solo para enseñar: nunca para guardar ni comparar."""
    return _TILDES_RE.sub(lambda m: TILDES[m.group(1)], text)


# Las que trae moooney, como se leen: es lo que se traduce. La clave es la misma palabra sin tildes, que es como va en categories.yaml.
_NOMBRES = {re.sub("[áéíóú]", lambda m: "aeiou"["áéíóú".index(m[0])], n): n for n in (
    N_("Ingresos"), N_("nómina"), N_("prestaciones"), N_("reembolsos"), N_("otros ingresos"),
    N_("Vivienda"), N_("hipoteca y préstamo"), N_("alquiler"), N_("suministros"), N_("telefonía e internet"), N_("comunidad"),
    N_("Alimentación"), N_("supermercado"), N_("restaurantes"),
    N_("Transporte"), N_("combustible"), N_("peajes"), N_("parking"), N_("transporte público"),
    N_("Salud"), N_("farmacia"), N_("medicina"), N_("mascotas"),
    N_("Ocio"), N_("viajes"), N_("deporte"), N_("cultura"), N_("regalos"),
    N_("Suscripciones"), N_("streaming"), N_("software y cloud"), N_("otras"),
    N_("Compras"), N_("online"), N_("ropa y calzado"), N_("hogar y bricolaje"), N_("tecnología"),
    N_("Educación"), N_("formación"), N_("material"),
    N_("Seguros"), N_("salud"), N_("hogar"), N_("coche"), N_("vida"), N_("otros"),
    N_("Impuestos y tasas"), N_("hacienda"), N_("tasas locales"), N_("tráfico"),
    N_("Transferencias"), N_("traspaso interno"), N_("bizum enviado"), N_("bizum recibido"), N_("a particular"), N_("desde particular"),
    N_("Ahorro e inversión"), N_("fondos"), N_("planes de pensiones"), N_("valores"), N_("rendimientos de inversión"),
    N_("cuenta de ahorro o efectivo"),
    N_("Tarjeta de crédito"), N_("liquidación"),
    N_("Comisiones bancarias"), N_("comisiones"), N_("mantenimiento"),
    N_("Efectivo"), N_("retiradas"),
    N_("Otros"), N_("sin detalle"),
)} | {"ingresos": N_("ingresos en efectivo"),  # la de Efectivo: «ingresos» a secas es lo que se gana, y en otros idiomas es otra palabra
      "(sin categoría)": N_("(sin categoría)")}


def nombre_categoria(clave: str | None) -> str | None:
    """Una categoría o subcategoría en el idioma de la página. Solo para enseñar: en formularios, direcciones, la base y lo que lee un modelo
    va la clave. En castellano es la propia clave (las tildes las pone la página) y una que no trae moooney se enseña tal cual."""
    return _(_NOMBRES[clave]) if actual() != CASTELLANO and clave in _NOMBRES else clave


def clave_categoria(nombre: str) -> str:
    """Al revés: lo que se escribe en la terminal, donde se lee «Food», puede ser ese nombre o la clave."""
    return next((clave for clave in _NOMBRES if nombre_categoria(clave) == nombre), nombre)
