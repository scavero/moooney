# Cambios

## 2.1.0 · 2026-12-30

- **Extractos de cualquier banco de la zona euro.** Excel, CSV, OFX, QIF y CAMT.053. La primera vez que ve uno, moooney enseña cómo lo
  ha entendido; el siguiente ya lo reconoce. Nada se guarda antes de confirmarlo.
- Si el extracto trae saldo, se comprueba con él que columnas, signos y decimales están bien, y no deja importar uno mal leído.
- **Deshacer una importación** desde el historial, con copia de la base antes. Lo que también venga en otro extracto se conserva.
- La misma cuenta por un formato con saldo y por otro sin él ya no entra dos veces.
- Un Excel con los títulos del Santander pero sin IBAN se enseña antes de importarlo: puede ser de otro banco.
- Lo aprendido de un banco se puede copiar para compartirlo, sin movimientos ni cuenta.
- Los extractos en otra moneda se rechazan con un aviso.
- Logo e icono nuevos: la tercera «o» de moooney, en color.
- La primera visita ya no puede tumbar la app: con varias páginas pedidas a la vez, la demo se crea una sola vez.

## 2.0.0 · 2026-12-30

Primera versión pensada para que la use cualquiera.

- **Tú eliges el servidor de modelos, desde *Ajustes*.** Vale cualquiera compatible con la API de OpenAI, en tu equipo o
  de un servicio, con clave o sin ella. No viene ninguno puesto y sin él funciona todo lo demás.
- Basta un modelo. Los de parecidos, sugerencias y decisión son opcionales.
- Al cambiar a otro servidor se borra la clave del anterior, para no enviársela a quien no es suya.
- La vigilancia de la carpeta usa lo que cambies en *Ajustes* sin reiniciarla.
- `eval-clef` pasa a llamarse `eval-modelo`. En `config/llm.yaml` ya no hace falta `decider`: categoriza `clef` si lo hay y,
  si no, `redaccion`.
