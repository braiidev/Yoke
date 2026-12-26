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
dos, el REPL igual arranca con `(sin conexión)` en el banner y la barra de
estado, y permite configurar `/provider` y `/model` en caliente en esa misma
sesión; un mensaje antes de configurar devuelve un `Error:` controlado sin
cortar el proceso.

## Interfaz

Con TTY interactivo y `TERM` útil arranca la TUI `curses` de **4 zonas**; sin
TTY, con `TERM=dumb`, `NO_COLOR`, `YOKE_UI=plain` o pantalla menor a 12×60 cae
al modo plano de texto, idéntico al de siempre. La lógica, la puerta y la
persistencia son las mismas en ambos.

```text
Status bar (fija, arriba)
Zona 1 · Transcripción (scroll; cede alto a Zona 2)
Zona 2 · Dinámica: lista sin números + barra de acciones, ventanita `/`, cartel, modal, atajos
Zona 3 · Prompt fijo: rotulado + ayuda (nunca se reutiliza para elegir)
```

- **Zona 3 rotulada:** `> ` para mensaje o `/comando`, prompts contextuales
  por rol (`buscar:`, `ruta:`, `nombre:`, `número: `, etc.) y la línea de ayuda;
  nunca se reutiliza para elegir filas ni editar formularios. Las elecciones por
  teclado (`c`, `e`, `D`, barra de acciones) no escriben en la transcripción; el
  texto escrito sí se registra con su rótulo.
- **Zona 2 dinámica:** crece o se achica según su contenido (0 filas cuando no
  hay menú, popup, cartel ni modal) y es la única por la que se navegan listas,
  acciones, confirmaciones y **formularios de campos** (`InlineField`: filas
  `[n] etiqueta: valor` que se editan con `Enter/→` y `←` en el lugar); Z3
  queda para el prompt principal y la entrada acotada. No muestra
  números ni responde a `1-9`: las filas llevan viñeta `-`, `▸` de cursor y `*`
  de selección actual, sin duplicarlas en una fila horizontal. Al pie hay una
  sola barra de acciones contextual (`[ volver ]`, `[agregar]  [ volver ]`,
  `[ver] [editar] [eliminar]  [ volver ]`, `[ Nueva ]  [ volver ]`,
  `[ver detalle] [buscar]  [ volver ]`). `Enter` sobre una
  fila la selecciona y cambia la barra; `↑↓` va de la última fila a la barra y
  `↑` vuelve a la lista; `←→` recorre los botones de la barra. El scroll sigue
  a `▸` y no se reinicia al abrir cada prompt; `RePg/ReAv` desplazan un panel
  más largo que la zona. Los encabezados de sección (`sesiones:`) van en
  negrita/subrayado; las líneas largas se envuelven con sangría de continuación
  (sin `…`). En Z1 cada respuesta se parte por línea real y renderiza Markdown
  completo (títulos, negrita, cursiva, código, bloques, listas y tablas) sin
  mutar `transcript`. En `/discover` los resultados quedan visibles junto a la
  barra; `[ver detalle]` abre `/tools` con la herramienta marcada y
  `[ Nueva ]` en `/session` abre `/new`.
- **Espera visible (`v0.39.2`):** mientras el modelo o una herramienta
  trabajan, Z2 muestra una línea transitoria con loader `.`/`..`/`...`:
  `Pensando`, `Trabajando`, `Redactando` o `Reintentando n/N`; se limpia al
  volver el resultado o el error y el modo plano no cambia.
- **Ventanita de `/comandos`:** al escribir `/` se abre en Zona 2 con hasta
  `suggestions_limit` sugerencias (5 por defecto, configurable en `/config`).
  `↑/↓` y `PageUp/PageDown` mueven `▸` y scrollean; `Enter` escribe
  y **envía** el comando; `Tab` solo completa/cicla sin enviar; `Esc` cierra.
- **Flechas:** `←/→`, `Home/End`, `Backspace` y `Supr` editan texto; `↑/↓`
  recorren historial en el prompt sin sugerencias, mueven `▸` por las filas de
  Zona 2 y la barra (el `*` de estado actual no se mueve), y eligen
  `once`/`always`/`cancel` con `←/→` en la confirmación; `RePg/ReAv` desplazan
  la transcripción o un panel largo.
- **Atajos de submenú:** sobre la fila bajo cursor, `c` crear/agregar, `e`
  editar, `D` (mayúscula) abre un cartel para eliminar (`Enter` confirma,
  cualquier otra tecla cancela; sin atajo `s`, seleccionar/abrir se hace con
  `Enter`), `?` abre/cierra el panel de atajos desde el prompt o el submenú. Al
  completar una acción con `[OK]`, el submenú se cierra y vuelve al prompt;
  `[ volver ]` y `Esc` también vuelven.
- **Globales:** `Enter` confirma, envía o elige; `Esc` cancela o vuelve siempre;
  `Ctrl+C` limpia la línea; `Ctrl+D` sale guardando sesión. El cursor de bloque
  del terminal queda oculto dentro de la TUI. En la confirmación de riesgo
  siguen sirviendo `o`/`a`/`c` y `←/→` + `Enter`.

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
  opciones `[ once ] [ always ] [ cancel ]`; `always` rige la sesión por
  defecto y con `always_scope = persistent` (`/config`) se guarda en sqlite
  para las próximas. Un código de salida distinto de
  cero (`bash` incluido) se cataloga como `error` con `código: N` y la salida
  real, sin escapes ANSI; el Humanizador trabaja sobre ese estado verdadero.
- **Reintentos de red (`v0.39.1`):** el ajuste **Reintentos** de `/config`
  decide `Automático` (default: 1 intento + 3 reintentos con esperas de 2 s,
  4 s y 8 s) o `Manual` (sin reintentos automáticos). Solo se reintentan
  timeout, conexión cortada y HTTP 429/5xx; 4xx, respuesta inválida y planes
  inválidos fallan de inmediato. Agotados los intentos se registra un único
  `error` y se devuelve el mismo error del modelo con `(tras 4 intentos)`.

## Comandos (submenús, sin argumentos)

Todos se escriben solos y abren su submenú con estado + filas navegables (el
modo plano conserva la numeración); cada uno consume su propio `volver`
(incluidos los de solo lectura):

| Comando | Qué hace |
|---|---|
| `/help` | Ayuda y regla de aprobación |
| `/tools` | Todas las tools con `*` en la seleccionada; seleccionar / agregar / editar / eliminar (las 6 predeterminadas no se modifican ni eliminan) |
| `/discover` | Pide texto y busca por nombre, descripción, `tags` y parámetros |
| `/mode` | Elige `manual` / `automatic` |
| `/provider` | CRUD de proveedores y selección en caliente (nombre, `base_url`, `api_key`, `effort`) |
| `/model` | Muestra el modelo actual `*`, lista `GET /models` del provider y permite seleccionarlo o ingresarlo a mano |
| `/session` | Estado actual + todas las sesiones con `*` en la actual; abrir (restaura `cwd` y turnos) o eliminar, con la activa protegida; nombre opcional al crear y renombrar |
| `/cd` | Cambia el `path` de la sesión (`session.cwd`), valida que exista y completa rutas con `Tab`; sin `os.chdir` ni tocar `default_cwd` |
| `/clear` | Limpia solo Z2 sin borrar Z1 ni el historial |
| `/history` | Turnos de la sesión actual con sus Acciones y estados; `Enter` muestra la pareja Q&A completa y ofrece limpiar el historial |
| `/new` | Crea sesión nueva (nombre opcional) |
| `/config` | 14 ajustes conductuales (`theme`, red, reintentos, aprobaciones, límites); sin credenciales ni conexión; edición en el lugar y en caliente |
| `/effort` | `none` (apagado) / `low` / `medium` / `high` |
| `/memory` | Idea, sin datos todavía |
| `/quit` / `/exit` | Sale guardando la sesión |

Al activar un provider se ancla su `last_model`; si no tiene, se toma el
primer modelo de `/models`, y si no se puede listar queda sin modelo y avisa.

## Datos y logs

- `~/.local/share/yoke/yoke.db` (o `$XDG_DATA_HOME/yoke/yoke.db`): 6 tablas:
  `config` (conexión + los 14 ajustes de `/config`), `providers`, `tools`,
  `execution_log` (auditoría de cada Acción: `ok` / `error` / `rechazado`),
  `prompt_history` (historial del prompt, con filtro de secretos) y
  `always_allowed` (aprobaciones `always` con `always_scope = persistent`).
  `api_key` se guarda en texto plano local y en una sola tabla: `providers` si
  hay provider activo (`config.api_key` queda vacía), si no `config`.
- `~/.local/share/yoke/sessions/<id>.json`: `id`, `cwd`, `mode`, `nombre`,
  `model`, `turn`, `turnos`, `events`, `messages` de respaldo y
  `allowed_commands` (aprobaciones `always` con alcance de sesión).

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
