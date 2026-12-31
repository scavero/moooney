"""Dónde están la configuración y los datos, y carga de config/settings.yaml con validación pydantic.

Desde un clon o en Docker, `config/`, `data/` y `reports/` son las de la carpeta en la que se arranca. Instalado como paquete
(uvx, pipx) no hay tal carpeta: las tres van en la del usuario, y ahí se copia la configuración que trae el paquete.
"""

import hashlib
import json
import os
import sys
from pathlib import Path

import yaml
from pydantic import BaseModel, PrivateAttr, field_validator

from moooney.idioma import _

# Columnas destino del parser. 'account' se deriva del IBAN, no de una columna.
TARGET_COLUMNS = ["date", "value_date", "concept", "amount", "balance"]
# Columnas opcionales que algunos bancos traen y el constructor de concepto aprovecha.
OPTIONAL_COLUMNS = ["operation", "currency"]  # currency: solo para reconocer la cabecera


DE_SERIE = Path(__file__).resolve().parent / "defecto"  # copias de config/ (una prueba avisa si se separan)
COPIADO = ".de-serie.json"  # huella de cada fichero tal como se copió


def carpeta_del_usuario() -> Path:
    """La carpeta de datos de aplicaciones de cada sistema."""
    if sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
    return base / "moooney"


def raiz() -> Path:
    """De dónde cuelgan config/, data/ y reports/: MOOONEY_HOME, la carpeta actual si es la de moooney, o la del usuario."""
    if propia := os.environ.get("MOOONEY_HOME"):
        return Path(propia).expanduser().absolute()
    # dos ficheros, porque muchos proyectos tienen un config/settings.yaml
    if all(Path("config", f).is_file() for f in ("settings.yaml", "categories.yaml")):
        return Path()
    return carpeta_del_usuario()


def config_dir() -> Path:
    """La carpeta de configuración; si es la del usuario, con la de serie puesta al día."""
    base = raiz()
    if base != Path():
        try:
            base.mkdir(mode=0o700, parents=True, exist_ok=True)  # movimientos del banco: solo para su dueño
            _copia_la_de_serie(base / "config")
        except PermissionError as e:
            raise FileNotFoundError(_("no se puede escribir en {carpeta}: elige otra carpeta con MOOONEY_HOME", carpeta=e.filename)) from e
    return base / "config"


def _copia_la_de_serie(destino: Path) -> None:
    """Copia lo que falte y renueva lo que siga como se copió. Lo que haya cambiado la persona no se toca."""
    destino.mkdir(exist_ok=True)
    apuntes = destino / COPIADO
    antes = json.loads(apuntes.read_text(encoding="utf-8")) if apuntes.is_file() else {}
    ahora = dict(antes)
    for origen in sorted(DE_SERIE.glob("*.yaml")):
        nuevo, fichero = origen.read_bytes(), destino / origen.name
        actual = fichero.read_bytes() if fichero.is_file() else None
        if actual is not None and actual != nuevo and hashlib.sha256(actual).hexdigest() != antes.get(origen.name):
            continue
        if actual != nuevo:
            _escribe(fichero, nuevo)
        ahora[origen.name] = hashlib.sha256(nuevo).hexdigest()
    if ahora != antes:
        _escribe(apuntes, json.dumps(ahora, indent=1).encode())


def _escribe(fichero: Path, contenido: bytes) -> None:
    """De una vez: la web y la vigilancia pueden arrancar juntas y una leería el fichero a medias."""
    parcial = fichero.with_name(f"{fichero.name}.{os.getpid()}.tmp")
    parcial.write_bytes(contenido)
    os.replace(parcial, fichero)


class PathsSettings(BaseModel):
    excel_dir: Path = Path("data/excel")
    clean_dir: Path = Path("data/clean")
    db_path: Path = Path("data/moooney.db")
    reports_dir: Path = Path("reports")  # informes en Markdown
    backups_dir: Path = Path("data/backups")  # copias de la base (db/backup.py)


class ParserSettings(BaseModel):
    """Perfil de un banco: dónde está la tabla y cómo se llaman sus columnas.

    `account`: "iban" deriva la cuenta del IBAN de las filas de cabecera; "card" es un extracto
    de tarjeta ("tarjeta" o "tarjeta ****NNNN" si enseña los últimos dígitos); cualquier otro
    valor es una etiqueta fija (el BBVA no exporta el IBAN). `concept_builder`: cómo se
    compone el concepto a partir de las celdas (ver ingest/banks.py).
    """

    name: str = "santander"
    sheet: str | None = None
    header_keyword: str = "fecha"
    required_columns: list[str] = ["date", "concept", "amount", "balance"]
    columns: dict[str, list[str]]
    account: str = "iban"
    concept_builder: str = "plain"
    # Columnas que este perfil no reclama nunca: si la cabecera las trae, es otro extracto
    # (la tarjeta no tiene saldo; una cuenta sin «Saldo» debe dar error, no pasar por tarjeta).
    reject_columns: list[str] = []

    @field_validator("columns")
    @classmethod
    def _todas_las_destino(cls, v: dict[str, list[str]]) -> dict[str, list[str]]:
        faltan = [c for c in TARGET_COLUMNS if c not in v]
        if faltan:
            raise ValueError(_("faltan columnas destino en parser.columns: {columnas}", columnas=faltan))
        desconocidas = [c for c in v if c not in TARGET_COLUMNS and c not in OPTIONAL_COLUMNS]
        if desconocidas:
            raise ValueError(_("columnas destino desconocidas en parser.columns: {columnas}", columnas=desconocidas))
        return v

    @field_validator("required_columns")
    @classmethod
    def _requeridas_validas(cls, v: list[str]) -> list[str]:
        invalidas = [c for c in v if c not in TARGET_COLUMNS and c not in OPTIONAL_COLUMNS]
        if invalidas:
            raise ValueError(_("required_columns invalidas: {columnas}", columnas=invalidas))
        return v


class Settings(BaseModel):
    paths: PathsSettings = PathsSettings()
    parser: ParserSettings
    banks: list[ParserSettings] = []
    _principal: "Settings | None" = PrivateAttr(None)

    @property
    def principal(self) -> "Settings | None":
        """En las rutas de otra moneda (espacios.py), los ajustes de la de siempre; en ellos, None."""
        return self._principal

    @principal.setter
    def principal(self, s: "Settings") -> None:
        self._principal = s

    @property
    def cerrojo(self) -> Path:
        """La base cuyo cerrojo se coge para trabajar: uno para todas las monedas, que un extracto puede pasar de una a otra."""
        return (self._principal or self).paths.db_path

    @property
    def profiles(self) -> list[ParserSettings]:
        """Perfiles en orden de prueba: el principal (Santander) y después los demás bancos."""
        return [self.parser, *self.banks]


_copias: dict[Path, Path] = {}  # {base: su carpeta de copias}, para quien solo tiene la conexión (db/backup.py)


def carpeta_de_copias(db_path: Path) -> Path:
    return _copias.get(db_path.resolve(), db_path.parent / "backups")


def apunta_copias(settings: Settings) -> None:
    _copias[settings.paths.db_path.resolve()] = settings.paths.backups_dir


def load_settings(path: Path | None = None) -> Settings:
    """Carga settings.yaml. Sin `path`, el de `config_dir()`, y sus rutas relativas cuelgan de `raiz()`."""
    base = Path() if path else raiz()
    if path is None:
        path = config_dir() / "settings.yaml"
    if not path.exists():
        raise FileNotFoundError(_("no se encuentra el fichero de configuración: {fichero}", fichero=path))
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    settings = Settings.model_validate(data)
    settings.paths = PathsSettings(**{nombre: base / ruta for nombre, ruta in settings.paths})
    apunta_copias(settings)
    return settings
