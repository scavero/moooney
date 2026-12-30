# Cambios

## 2.0.0 · 2026-12-30

Primera versión pensada para que la use cualquiera.

- **Tú eliges el servidor de modelos, desde *Ajustes*.** Vale cualquiera compatible con la API de OpenAI, en tu equipo o
  de un servicio, con clave o sin ella. No viene ninguno puesto y sin él funciona todo lo demás.
- Basta un modelo. Los de parecidos, sugerencias y decisión son opcionales.
- Al cambiar a otro servidor se borra la clave del anterior, para no enviársela a quien no es suya.
- La vigilancia de la carpeta usa lo que cambies en *Ajustes* sin reiniciarla.
- `eval-clef` pasa a llamarse `eval-modelo`. En `config/llm.yaml` ya no hace falta `decider`: categoriza `clef` si lo hay y,
  si no, `redaccion`.
