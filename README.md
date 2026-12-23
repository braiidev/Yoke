# Yoke

Agent harness de terminal en Python: REPL con operador IA (Yoke: selector +
humanizador), cinco herramientas fijas, registro declarativo y puerta humana.

- `DISCOVERY.md` — documento canónico: producto, flujo de Yoke, herramientas, permisos, sesión, arquitectura y método.
- `TODO.md` — cola de trabajo y decisiones.
- `AGENTS.md` — capa de proyecto.

## Uso

```bash
export YOKE_API_KEY=...
export YOKE_MODEL=...
export YOKE_BASE_URL=https://api.groq.com/openai/v1  # opcional
export YOKE_TIMEOUT=60  # opcional, segundos por llamada al modelo
export YOKE_REASONING_EFFORT=low  # opcional, solo proveedores que lo soportan

python3 -m yoke
python3 -m yoke --mode automatic
python3 -m yoke --once "leé un archivo y buscá una palabra"
```

Herramientas siempre disponibles: `read`, `write`, `edit`, `bash` y `search`
(local, sin red). El operador es siempre una IA: sin `YOKE_API_KEY` y
`YOKE_MODEL` el REPL sale con código 2.

- **Manual** (default): cada propuesta de herramienta se pausa y se aprueba.
- **Automático:** corre sin pausa lo preaprobado (`read`, `search`); `write`,
  `edit` y `bash` pausan salvo preaprobación explícita.
- El selector separa hasta 3 peticiones concatenadas en orden de escritura y
  un solo nivel; el humanizador redacta la respuesta final con los resultados
  reales.
- Comandos de control: `/discover`, `/tools`, `/mode`, `/session`, `/help`,
  `/quit`.
- Para un servidor local compatible OpenAI (por ejemplo `llama-server`):
  `YOKE_BASE_URL=http://127.0.0.1:8091/v1`, una API key cualquiera y
  el id del modelo servido; subí `YOKE_TIMEOUT` si el equipo tarda
  en prefijar el prompt.

## Proveedores

- **Groq**: `YOKE_BASE_URL=https://api.groq.com/openai/v1` (default);
  probado con `openai/gpt-oss-20b`. El cliente manda un `User-Agent` propio
  para evitar el bloqueo `HTTP 403 error code: 1010` de Cloudflare. Con
  `gpt-oss-20b` conviene `YOKE_REASONING_EFFORT=low`: sin él razona
  hasta agotar tokens y devuelve salida vacía; Groq acepta `low`, `medium` o
  `high`.
- **Gemini**: endpoint compatible OpenAI en
  `https://generativelanguage.googleapis.com/v1beta/openai`; pendiente de
  probar con clave.
- **Local (`llama-server`)**: funciona, pero en este equipo el prefill es
  demasiado lento (~60 s para el prompt del selector); por eso existe
  `YOKE_TIMEOUT`.
- `yoke connect` (guardar proveedor/modelo/clave en configuración) queda como
  idea en `TODO.md`.
