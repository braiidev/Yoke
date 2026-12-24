# Yoke

Agent harness de terminal en Python (solo stdlib): REPL con operador IA
stateless — Yoke construye el contexto, decide la ejecución y la persona
queda en la puerta humana.

- `DISCOVERY.md` — documento canónico de la Estructura v2: contexto, flujo,
  herramientas, permisos, persistencia, comandos y decisiones.
- `TODO.md` — cola de trabajo, semver y estado.
- `AGENTS.md` — capa de proyecto.

## Uso

```bash
export YOKE_API_KEY=...
export YOKE_MODEL=...                              # ej. openai/gpt-oss-20b
export YOKE_BASE_URL=https://api.groq.com/openai/v1  # opcional (default: Groq)
export YOKE_TIMEOUT=60                             # opcional, segundos
export YOKE_REASONING_EFFORT=low                   # opcional, ej. gpt-oss-20b

python3 -m yoke
python3 -m yoke --mode automatic
python3 -m yoke --once "leé TODO.md y buscá Yoke"
python3 -m yoke --session ~/.local/share/yoke/sessions/<id>.json
```

Si hay `api_key` y `model` guardados en sqlite, no hace falta exportar nada:
la precedencia al arrancar es `YOKE_* > sqlite > default`. Sin ninguno de los
dos, el REPL sale con código 2 y pide configurar `/provider` y `/model`.

## Cómo decide Yoke

- **Modelo stateless:** el Selector recibe un solo mensaje `user` armado por
  Yoke con el catálogo completo, el Turno anterior completo y la petición
  (nunca `session.messages` ni prompt de identidad). El Humanizador recibe la
  petición y los resultados/errores reales, con la regla «no inventes».
- **Hasta 3 peticiones** por mensaje, en orden de escritura y un solo nivel.
  Antes de registrar la interacción, `tool` y `arguments` se validan contra el
  manifiesto; si el plan es inválido, da error y no persiste `user_message` ni
  eventos del intento. Si ninguna herramienta sirve, responde
  `No se pudo manejar la petición: <text>`. Los planes degradados (`unsupported`,
  `tool` inexistente, plan inválido) se muestran con `[DEGRADADO]`; los dos
  primeros quedan marcados en `/history` y en `execution_log` con
  `estado='degradado'`, y el inválido no deja rastro en la sesión.
- **6 herramientas** en sqlite (`read`, `write`, `edit`, `search`, `list`,
  `bash`), editables sin tocar código; `search` devuelve `N coincidencias` +
  detalle. El catálogo y los `tags` se editan en la tabla `tools` de
  `~/.local/share/yoke/yoke.db` (o desde `/tools`; las 6 predeterminadas quedan
  protegidas). Agregar una 7ª fila la hace visible, pero su ejecución requiere un
  handler en `yoke/tools.py`.
- **Aprobación por `risk`:** en `manual` toda acción pide confirmación; en
  `automatic` se preaprueban `READ` y `WRITE`, y piden `EXEC` y `NET` (por
  eso `bash`, `risk=exec`, pide en automático; cambiar su `risk` en sqlite
  cambia el comportamiento sin excepción en código). Vista en vivo:
  `[RUN] ...` antes de cada acción, `[OK]`/`[ERROR]`/`[CANCEL]` después, y
  opciones `[ once ] [ always ] [ cancel ]`. Un código de salida distinto de
  cero (`bash` incluido) se cataloga como `error` con `código: N` y la salida
  real, sin escapes ANSI; el Humanizador trabaja sobre ese estado verdadero.

## Comandos (submenús, sin argumentos)

Todos se escriben solos y abren su submenú con estado + opciones numeradas;
cada uno consume su propio `volver` (incluidos los de solo lectura):

| Comando | Qué hace |
|---|---|
| `/help` | Ayuda y regla de aprobación |
| `/tools` | Todas las tools con `*` en la seleccionada; seleccionar / agregar / editar / eliminar (las 6 predeterminadas no se modifican ni eliminan) |
| `/discover` | Pide texto y busca por nombre, descripción, `tags` y parámetros |
| `/mode` | Elige `manual` / `automatic` |
| `/provider` | CRUD de proveedores y selección en caliente (nombre, `base_url`, `api_key`, `effort`) |
| `/model` | Muestra el modelo actual `*`, lista `GET /models` del provider y permite seleccionarlo o ingresarlo a mano |
| `/session` | Estado actual + todas las sesiones con `*` en la actual; abrir (restaura `cwd`) o eliminar, con la activa protegida |
| `/history` | Turnos de la sesión actual con sus Acciones y estados |
| `/new` | Crea sesión nueva |
| `/config` | Ajustes de Yoke (sin credenciales ni conexión; contenido por definir) |
| `/effort` | `none` (apagado) / `low` / `medium` / `high` |
| `/memory` | Idea, sin datos todavía |
| `/quit` / `/exit` | Sale guardando la sesión |

Al activar un provider se ancla su `last_model`; si no tiene, se toma el
primer modelo de `/models`, y si no se puede listar queda sin modelo y avisa.

## Datos y logs

- `~/.local/share/yoke/yoke.db` (o `$XDG_DATA_HOME/yoke/yoke.db`): tablas
  `config`, `providers`, `tools` y `execution_log` (auditoría de cada Acción:
  `ok` / `error` / `rechazado`). `api_key` se guarda en texto plano local y en
  una sola tabla: `providers` si hay provider activo (`config.api_key` queda
  vacía), si no `config`.
- `~/.local/share/yoke/sessions/<id>.json`: `turnos`, `events`, `messages` de
  respaldo y `allowed_commands` de la sesión.

## Proveedores y notas de modelo

- **Groq** (`https://api.groq.com/openai/v1`, default): probado con
  `openai/gpt-oss-20b` y `YOKE_REASONING_EFFORT=low` (sin effort razona hasta
  agotar tokens y devuelve salida vacía). El cliente envía `User-Agent` propio
  para evitar el bloqueo Cloudflare `HTTP 403 error code: 1010`.
- **Local (`llama-server`)**: `YOKE_BASE_URL=http://127.0.0.1:8091/v1`, una key
  cualquiera y el id del modelo; subir `YOKE_TIMEOUT` si el prefill es lento.
- **Otros endpoints OpenAI-compatible**: se gestionan desde `/provider` sin
  presets fijos (los agregás uno a uno con nombre, URL, key y effort).

## Evaluación de `discover` y selector

```bash
cd ~/Dev/Yoke && python3 -m evals.discover_eval            # offline, sin red
cd ~/Dev/Yoke && python3 -m evals.discover_eval --selector # 12 casos, reasoning_effort=low
```

`--selector` lee la key de la DB local sin imprimirla ni guardarla, compara el
plan del Selector con la etiqueta y no ejecuta herramientas. Resultados
medidos: `discover` `recall@1/@3/@5` = `58/83/92%` con 6 tools y `39/83/83%`
con 14; Selector `11/12 (92%)` con catálogo completo. Por eso `discover` no
filtra el catálogo del Selector (ver `DISCOVERY.md` §6).

## Tests

```bash
cd ~/Dev/Yoke && python3 -m unittest discover -s tests -b
```
