"""Cifras que un modelo usa sin verlas: los saldos, lo que valen las inversiones y las proyecciones que salen de ellos.

Al modelo le llega {{nombre}} en lugar del número, lo copia en su texto y aquí se rellena. En la base se guarda ⟦nombre=valor⟧:
la página enseña el valor y, si ese texto vuelve a un modelo como contexto de la conversación, va otra vez el hueco.
"""

import re

from moooney.dinero import eur
from moooney.monedas import actual, con_unidad

_HUECO = r"\{\{\s*([\w\\]+)\s*\}\}(?:(\**)\s*(?:UNIDAD|meses\b))?"  # el valor ya lleva su unidad; a veces escapan el «_»
_RELLENO = re.compile(r"⟦(\w+)=([^⟧]*)⟧")
_IMPORTE = r"(\d[\d.]*(?:,\d+)?)\s*UNIDAD"
_NUMERO = re.compile(r"\d+(?:\.\d+)?")  # en el JSON de las consultas
_INTERNO = re.compile(r"(?<=[a-z0-9])\\?_(?=[a-z0-9])")  # «gasto_previsto»: el nombre de un campo, que el modelo a veces copia
SIN_DATO = "(cifra no disponible; mírala en Inversiones)"

# De `forecast.savings_summary`: lo que hay en las cuentas y en inversiones, y aquello de lo que se deduciría restando.
_SALDOS = ("saldo_real_cuenta", "total_en_cuenta_ahorro_aparte_e_inversiones", "saldo_real_tras_ese_gasto", "saldo_real_al_empezar", "saldo_movido_por_traspasos_propios_tarjeta_sin_cobrar_o_dias_sin_extracto",
           "ahorro_aparte", "ahorro_aparte_que_ya_habia_antes_como_minimo", "ahorro_aparte_que_salio_sin_pasar_por_la_cuenta",
           "inversiones_valen_hoy", "inversiones_ganancia_o_perdida", "inversion_contada_por_lo_aportado",
           "inversion_que_no_sale_en_el_extracto_a_precio_de_entonces")
_PROYECCION = ("en_la_cuenta", "ahorro_aparte", "inversion_sin_intereses", "inversion_con_intereses", "meses_hasta_vaciarse")


class Ocultos(dict[str, str]):
    """{nombre del hueco: valor ya escrito} de una respuesta."""

    def tapa(self, nombre: str, valor: str) -> str:
        n, i = nombre, 1
        while self.get(n, valor) != valor:  # otra proyección en la misma pregunta: hueco aparte
            i += 1
            n = f"{nombre}_{i}"
        self[n] = valor
        return "{{" + n + "}}"

    def ahorro(self, resumen: dict) -> dict:
        """`savings_summary` tal como puede verlo un modelo."""
        out = {k: self.tapa(k, eur(v)) if k in _SALDOS and v is not None else v for k, v in resumen.items()}
        for k, v in out.items():  # a veces el modelo escribe como hueco una cifra que sí ha visto: también se rellena
            if type(v) is int and k != "meses_de_la_media":
                self.setdefault(k, eur(v))
        if proy := resumen.get("proyeccion_si_sigue_igual"):
            out["proyeccion_si_sigue_igual"] = {
                k: self.tapa(f"{k}_a_{proy['anios']}_anios", f"{v} meses" if k == "meses_hasta_vaciarse" else eur(v)) if k in _PROYECCION else v
                for k, v in proy.items()}
        return out

    def faltan(self, texto: str) -> list[str]:
        """Huecos escritos que ninguna consulta ha dado."""
        return [h for m in con_unidad(_HUECO).finditer(texto) if (h := m[1].replace("\\", "")) not in self]

    def inventados(self, texto: str, fuentes: str) -> list[str]:
        """Importes escritos que no salen de `fuentes` ni son la suma o la resta de dos de ellas: con huecos de por medio, a veces
        el modelo pone un número suyo en lugar del hueco."""
        def num(s: str) -> float:
            return float(s.rstrip(".").replace(".", "").replace(",", "."))

        dadas = {float(n) for n in _NUMERO.findall(fuentes)} | {num(n) for n in con_unidad(_IMPORTE).findall(fuentes)}
        return [f"{n} {actual().simbolo}" for n in con_unidad(_IMPORTE).findall(texto)
                if not any(abs(num(n) - v) <= 1 for a in dadas for v in (a, *(a + b for b in dadas), *(a - b for b in dadas)))]

    def rellena(self, texto: str) -> str:
        """El texto del modelo, listo para guardar."""
        def pon(m: re.Match) -> str:
            n = m[1].replace("\\", "")
            return (f"⟦{n}={self[n]}⟧" if n in self else SIN_DATO) + (m[2] or "")
        return con_unidad(_HUECO).sub(pon, texto)


def visible(texto: str) -> str:
    """Lo guardado, para enseñarlo: con las cifras puestas y sin nombres internos."""
    return _INTERNO.sub(" ", _RELLENO.sub(r"\2", texto))


def para_modelo(texto: str) -> str:
    """Lo guardado, para reenviarlo a un modelo."""
    return _RELLENO.sub(r"{{\1}}", texto)
