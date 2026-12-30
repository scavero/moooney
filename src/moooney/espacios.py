"""Una base por moneda. Nunca se mezclan ni se convierten: cada moneda es otra instalación pequeña dentro de la misma carpeta.

La de siempre se queda donde está (`PRINCIPAL`). Las demás viven en `data/monedas/<código>/`, con su base, sus extractos, sus copias, sus
informes y sus presupuestos. Son comunes la contraseña, el idioma, los modelos, las categorías y las reglas.

Al abrir la segunda se apunta en las dos cuál es la suya (`meta.moneda_fija`): desde entonces no cambia ni vaciándolas.
"""

from contextlib import closing
from pathlib import Path

from moooney import config, monedas
from moooney.config import PathsSettings, Settings

PRINCIPAL = "principal"


def principal(settings: Settings) -> Settings:
    return settings.principal or settings


def de(settings: Settings, codigo: str) -> Settings:
    """Los ajustes con las rutas de esa moneda, esté abierta o no."""
    p = principal(settings)
    carpeta = p.paths.db_path.parent / "monedas" / codigo
    s = p.model_copy(update={"paths": PathsSettings(
        excel_dir=carpeta / "excel", clean_dir=carpeta / "clean", db_path=carpeta / "moooney.db",
        reports_dir=carpeta / "reports", backups_dir=carpeta / "backups")})
    s.principal = p
    config.apunta_copias(s)
    return s


def todos(settings: Settings) -> dict[str, Settings]:
    """{clave: ajustes} de las monedas abiertas, la de siempre primero. La clave es el código, menos en ella: el suyo lo pone el primer
    extracto, y una página abierta antes no la reconocería."""
    p = principal(settings)
    otras = sorted(f.parent.name for f in (p.paths.db_path.parent / "monedas").glob("*/moooney.db"))
    return {PRINCIPAL: p, **{c: de(p, c) for c in otras if c in monedas.MONEDAS and monedas.fijada_en(de(p, c).paths.db_path) == c}}


def codigo(settings: Settings) -> str:
    return monedas.de_la_base(settings.paths.db_path)


def busca(settings: Settings, valor: str) -> str | None:
    """La clave de lo que se pide: una clave o un código de moneda. None si no está abierta."""
    abiertas = todos(settings)
    if valor in abiertas:
        return valor
    return PRINCIPAL if valor == codigo(principal(settings)) else None


def abre(settings: Settings, moneda: str) -> str:
    """Abre la de esa moneda, si no lo está, y devuelve su clave."""
    from moooney.db import repo

    if (clave := busca(settings, moneda)) is not None:
        return clave
    if moneda not in monedas.MONEDAS:
        raise ValueError(moneda)
    p = principal(settings)
    with closing(repo.connect(p.paths.db_path)) as conn, conn:
        monedas.fija(conn, monedas.guardada(conn))
    with closing(repo.connect(de(p, moneda).paths.db_path)) as conn, conn:
        conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('aparte', '1')")
        monedas.fija(conn, moneda)
    return moneda


def ruta_presupuestos(settings: Settings, config_dir: Path) -> Path:
    return (settings.paths.db_path.parent if settings.principal else config_dir) / "budgets.yaml"
