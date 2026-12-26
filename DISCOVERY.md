# Estructura — Yoke v2 (documento canónico)

Estado: acordado y construido por capas hasta `v0.39.2` (Estructura v2 desde
`v0.8.0`; TUI de 4 zonas desde `v0.15.0`; evaluación de `discover`/selector en
`v0.12.0`; alineación documental en `v0.38.0`; espera visible en `v0.39.2`).
Alcance: qué es Yoke, cómo arma el contexto, cómo decide y ejecuta, dónde vive
el estado y qué queda pendiente. Todo lo descriptivo acá corresponde al código
real de `yoke/`; la cola de trabajo está en `TODO.md`.

## 1. Producto

REPL de terminal en Python (stdlib, sin dependencias externas). Yoke es el
orquestador entre la persona y un modelo compatible OpenAI: el modelo no tiene
estado ni identidad propia; **Yoke construye el contexto de cada llamada** y
resuelve todo lo que no es redactar.

El operador es siempre IA; la persona queda en la puerta humana (HITL) para
aprobar o rechazar acciones. Sin `api_key` ni `model` configurados el REPL
arranca igual marcando `(sin conexión)` para poder registrar un proveedor con
`/provider` y `/model` en la primera sesión; un turno sin operador falla con
`ModelError` controlado.

## 2. Principios

- **Modelo stateless:** sin system prompt de identidad o personalidad. Cada
  llamada lleva solo instrucciones de tarea y datos construidos por Yoke.
- **El modelo nunca ve `session.messages`:** ese campo del JSON es respaldo
  legible; el Selector recibe únicamente el Turno inmediato anterior completo.
- **Yoke resuelve, el modelo declara:** separar, validar, ejecutar, aprobar y
  humanizar lo decide el programa, no el modelo.
- **Dos pasadas:** el *Selector* elige un plan (`tool` / `chat` / `unsupported`),
  el *Humanizador* redacta la respuesta final sobre resultados reales.
- **Registro como fuente de verdad:** el catálogo vive en sqlite; lo que no está
  registrado no existe para el Selector, que siempre recibe el catálogo completo
  (sin filtro heurístico).
- **Riesgo como dato:** la aprobación se gobierna por `risk` del manifiesto en
  sqlite, sin excepciones duras por nombre de herramienta.
- **Trazable:** cada Acción se registra en `execution_log` (sqlite), y cada
  Turno en la sesión JSON.

## 3. Contexto del modelo (contrato)

| Rol | Mensajes | Contenido |
|---|---|---|
| Selector | 1 mensaje `user` | `{"catalogo": [...manifiestos completos...], "turno_anterior": Turno o null, "peticion": "..."}` + instrucciones de tarea (formato `{"requests":[...]}`, máximo 3, un solo nivel, sin tool-call nativo) |
| Humanizador | `system` + `user` | `system`: tarea de redacción y la única regla «no inventes: usá solo los resultados reales, preferí decir que no sabés». `user`: `{"peticion": "...", "resultados": [...]}` con las Acciones ejecutadas, su resultado o error real |

`turno_anterior` es el Turno inmediato anterior **completo** (petición, todas
sus Acciones y resultado final), no el historial acumulado. No se envían
identidad, personalidad ni `session.messages`.

## 4. Turno y Acción

```
Session 1──N Turno 1──N Acción
```

- `Turno`: `peticion`, `acciones`, `resultado`. Se persiste en el JSON de sesión.
- `Acción`: `tool`, `arguments`, `resultado` / `error`, `estado` (`ok` |
  `error` | `rechazado`). Cada Acción, incluso rechazada o fallida, escribe una
  fila en `execution_log`.
- `Event` sigue como log de eventos de la sesión (`user_message`,
  `selector_response`, `plan`, `proposal`, `approval`, `rejection`,
  `execution`, `result`, `error`, `discovery`, `humanizer_message`,
  `assistant_message`, `mode_change`).

## 5. Flujo de un turno

```
Usuario → Yoke → Selector (contexto construido) → plan de 1..3 requests
                       │
                       ├─ tool → [RUN] → gate / preaprobado → ejecutor → [OK]/[ERROR]/[CANCEL]
                       ├─ chat → sin herramienta
                       └─ unsupported → sin herramienta
                       │
                       ▼
             Humanizador (con resultados reales) → respuesta final
```

1. Cada `request` tiene `text`, `kind` y, si `kind == "tool"`, `tool` y
   `arguments`. Se ejecutan **en orden de escritura**, un solo nivel, sin anidar.
2. Máximo 3 peticiones; si el plan trae más, `YokeError("Máximo 3...")` sin
   ejecutar nada ni guardar Turno. Antes de registrar cualquier cosa de la
   interacción, `validate_plan` contrasta `tool` + `arguments` con el manifiesto
   (`required`, `additionalProperties`, `type`, `enum`, `minimum`/`maximum`): si
   falla, `YokeError` y **no se persisten** `user_message`, `messages`, `turn`
   ni `events` del intento. Un `tool` inexistente conserva el atajo
   `unsupported` sin Humanizador.
3. Atajo conservado: si el plan tiene **una sola** entrada `unsupported`, Yoke
   responde directo `No se pudo manejar la petición: <text>` sin llamar al
   Humanizador. Igual si el Selector pide una herramienta inexistente.
4. Rechazo, error y salida vuelven al Humanizador tal cual, para que informe sin
   inventar.
5. **Planes degradados (`v0.14.0`), representación uniforme:** cuando ninguna
   petición del plan tiene una herramienta ejecutable (`unsupported` o `tool`
   inexistente), se marca `[DEGRADADO] <motivo>` en vivo y en `/history`,
   `Turno.degradacion` (`unsupported | tool_inexistente`), un evento
   `degraded_plan` y una fila `estado='degradado'` en `execution_log` (con el
   tool pedido si inexistente). Un plan inválido (`parse_plan`/`validate_plan`)
   también muestra `[DEGRADADO] plan inválido` pero **no persiste nada** de la
   sesión ni del log (`v0.13.0`). No hay piso fijo adicional de tools: el
   Selector ya recibe el catálogo completo y las 6 bootstrap son inmutables.
   Planes mixtos (-tool ejecutable + una degradada-) siguen el flujo normal.
6. **Reintentos de red (`v0.39.1`):** cada llamada al modelo (Selector y
   Humanizador) reintenta solo fallos transitorios —timeout, conexión cortada,
   `URLError` y HTTP 429/500/502/503/504—; 400/401/403/404/422, JSON inválido,
   respuesta inválida y planes inválidos no se reintentan. `retry_mode` en
   `/config` decide: `auto` (default) hace 1 intento inicial + 3 reintentos con
   esperas de 2 s, 4 s y 8 s; `manual` no hace reintentos automáticos. Si se
   agotan, se registra un único evento `error` y el mismo `YokeError` con
   `(tras 4 intentos)`. No aplica a `fetch_models`.

## 6. Catálogo de herramientas

Bootstrap de 6 tools en sqlite (`tools`), editables ahí mismo:

| Herramienta | `risk` | Qué hace |
|---|---|---|
| `read` | `read` | Lee archivo con `offset` y `limit` |
| `write` | `write` | Crea/sobrescribe archivo, crea padres |
| `edit` | `write` | Reemplaza una única aparición exacta |
| `search` | `read` | Búsqueda léxica local; devuelve `N coincidencias` + detalle (tope 100) |
| `list` | `read` | Lista entradas de un directorio |
| `bash` | `exec` | Ejecuta comando de shell en `cwd`, timeout 60 s; limpia escapes ANSI y falla si `returncode != 0` |

**Dos catalogaciones separadas:** el plan del Selector se valida por forma y
existencia (`parse_plan` + `registry.get`) antes de ejecutar; la ejecución se
clasifica en `run_tool` sobre una única `Accion` (`ok | error | rechazado`) de
donde salen `[RUN]/[OK]/[ERROR]/[CANCEL]`, el `Turno` y `execution_log`.
`execute()` lanza `ToolError` en fallo, incluido `bash` con
`returncode != 0` (mensaje `código: N` + stdout/stderr reales, sin ANSI); el
Humanizador recibe ese estado y ese texto, no una inferencia sobre «ok».

`ToolManifest`: `nombre`, `descripcion`, `risk` (`read|write|exec|net`),
`parameters` (JSON Schema), `tags` (JSON). `Registry` **no cachea**: un cambio
en sqlite aparece de inmediato en `/tools`, `/discover`, en el catálogo del
Selector y en la política de aprobación.

`/tools` ofrece CRUD completo sobre `tools` (`seleccionar / agregar / editar /
eliminar`) con la regla de lista única (`* [n]` en la seleccionada). Las 6
predeterminadas (`read`, `write`, `edit`, `search`, `list`, `bash`) son
inmutables desde la vista y desde `Store.save_tool`/`delete_tool`: no se editan
ni eliminan (su `risk` sigue siendo editable en sqlite, como antes). Toda
selección/edición/baja aplica en caliente y persiste.

Límite conocido (avisado en la propia vista): una fila nueva solo registra el
catálogo; `yoke/tools.py:execute` solo despacha las 6 implementadas, así que si
el Selector elige una 7ª devuelve `ToolError("Herramienta no implementada:
<nombre>")` registrado como `error`.

`/discover` hace búsqueda léxica con puntaje sobre nombre, descripción, `tags` y
`parameters`; `/tools` lista todo sin filtro. Ninguno ejecuta nada.

**Evaluación (`evals/discover_eval.py`, `v0.12.0`):** fixture etiquetado de 20
casos, `recall@k` de `discover` sobre catálogo de 6 (bootstrap) y de 14 (6 + 8
distractores declarativos) — `6 tools`: `@1 58% / @3 83% / @5 92%`;
`14 tools`: `@1 39% / @3 83% / @5 83%`. Lote acotado del Selector con
`reasoning_effort=low` sobre 12 casos: **11/12 (92%)** con catálogo completo
(único miss: pidió el clima con 14 tools y eligió `http_get` en vez de
`unsupported`). Decisión con datos: **no filtrar el catálogo del Selector con
`discover` ni activar selector adaptativo**; un shortlist de `k=3` perdería 17%
de los aciertos y `k=1` hasta 61% con 14 tools. El umbral para reconsiderar un
shortlist adaptativo es `recall@k ≥ 90%` sobre el fixture del catálogo activo;
si el catálogo supera ~15 tools se re-evalúa con el mismo fixture ampliado.
`discover` queda como búsqueda informativa de `/discover`, no como puerta del
Selector.

## 7. Puerta humana y vista en vivo

`needs_approval(mode, manifest)` decide solo por `mode` + `risk`:

- `manual`: toda propuesta pide confirmación.
- `automatic`: preaprueba `READ` y `WRITE`; pide `EXEC` y `NET`. `bash` pide
  porque su `risk` es `exec`; si se cambia su `risk` en sqlite pasa a automático
  **sin tocar código** (riesgo aceptado).

La confirmación ofrece `[ once ] [ always ] [ cancel ]` (por texto; vacío/EOF =
`cancel`). `always` guarda la identidad exacta de la acción (`tool` + argumentos
canónicos; comando exacto para `bash`) en `session.allowed_commands` con vida
de sesión, o en la tabla `always_allowed` de sqlite cuando `always_scope` es
`persistent`. `once` y `cancel` no guardan nada.

Antes de cada Acción se imprime `[RUN] <acción legible>` (incluso preaprobada),
y después `[OK] <resumen>` / `[ERROR] <error>` / `[CANCEL] <acción>`.
`yoke/tools.py` no imprime: la vista vive en `loop.py`.

Mientras se espera (`v0.39.2`) la TUI muestra una línea transitoria en Z2 con
loader de 1 a 3 puntos (`Pensando.` / `Pensando..` / `Pensando...`):
`Pensando` durante la llamada inicial, `Trabajando` mientras ejecuta una
herramienta tras la aprobación, `Redactando` durante la llamada final y
`Reintentando n/N` durante un reintento de red. Se limpia al volver o fallar y
no nombra piezas internas; el modo plano no imprime nada distinto.

## 8. Persistencia

- **sqlite** (`~/.local/share/yoke/yoke.db`, o `$XDG_DATA_HOME/yoke/yoke.db`),
  6 tablas: `config` (1 fila: `base_url`, `api_key`, `model`,
  `reasoning_effort`, `provider` + los 14 ajustes de `/config`), `providers`
  (`name`, `base_url`, `api_key`, `reasoning_effort`, `last_model`), `tools`,
  `execution_log` (append-only), `prompt_history` (entradas del prompt con
  filtro de secretos) y `always_allowed` (claves de aprobaciones `always`
  persistentes). La DB es recreable desde 0 sin datos críticos; `Store` migra
  columnas nuevas sin borrar datos.
- **Una sola fuente de verdad para la `api_key`:** con provider activo vive en
  `providers` y `config.api_key` queda vacía (la migración limpia copias
  duplicadas); sin provider activo («config directa»), vive en `config`.
- **Sesiones JSON** (`~/.local/share/yoke/sessions/<id>.json`): `id`, `cwd`,
  `mode`, `nombre`, `model`, `turn`, `events`, `messages` (respaldo),
  `turnos`, `allowed_commands`. `turn` cuenta solo turnos usuario→modelo
  (alineado con `len(turnos)` y `Event.turn`); los comandos no lo incrementan y
  las sesiones viejas no se reescriben.

```mermaid
erDiagram
    CONFIG ||--o| PROVIDER : activo
    CONFIG ||--o{ EXECUTION_LOG : audita
    SESSION ||--o{ TURNO : contiene
    TURNO ||--o{ ACCION : registra
    TOOL ||--o{ EXECUTION_LOG : ejecuta

    CONFIG {
        int id PK
        string base_url
        string api_key
        string model
        string reasoning_effort
        string provider FK
    }
    PROVIDER {
        string name PK
        string base_url
        string api_key
        string reasoning_effort
        string last_model
    }
    TOOL {
        string nombre PK
        string descripcion
        string risk
        json parameters
        json tags
    }
    EXECUTION_LOG {
        int id PK
        string session_id
        real timestamp
        string tool FK
        json arguments
        string resultado_o_error
        string estado
    }
    SESSION {
        string id PK
        string cwd
        string mode
        string model
        int turn
    }
```

**Precedencia al arrancar:** `YOKE_*` > sqlite (`providers` si hay provider
activo, si no `config`) > default (`DEFAULT_BASE_URL =
https://api.groq.com/openai/v1`). Variables:
`YOKE_API_KEY`, `YOKE_MODEL`, `YOKE_BASE_URL`, `YOKE_REASONING_EFFORT`,
`YOKE_TIMEOUT`. Los cambios hechos en submenú aplican en caliente a la sesión y
persisten en sqlite; `YOKE_*` vuelve a pisar en el próximo arranque.

## 9. Comandos de control (submenús, sin argumentos)

Ningún comando recibe args: si se pasan, avisa y abre el submenú igual. Cada
comando entra a su propio submenú, incluso los de solo lectura, muestra
`[ volver ]` y lo consume ahí (nunca cae al prompt principal ni al Selector).
Toda selección/edición confirmada cambia en caliente y persiste en DB cuando
corresponde. En las vistas con lista y estado se aplica una regla única: **todas
las entradas, sin dedup, con `*` en la actual** (`/provider`, `/model`, `/session`,
`/mode`, `/effort`), con la activa protegida contra eliminación cuando existe.
Vista TUI de 4 zonas (`v0.15.0`–`v0.37.0`: Status, Z1 transcripción, Z2
dinámica y Z3 prompt fijo; modo plano como fallback sin TTY) sobre la misma
lógica y estado; el detalle de la interfaz vive en `README.md`.

| Comando | Submenú / efecto |
|---|---|
| `/help` | Lista de comandos y regla de aprobación |
| `/tools` | Todas las tools con `*` en la seleccionada; seleccionar / agregar / editar / eliminar, con las 6 predeterminadas protegidas |
| `/discover` | Pide texto y muestra coincidencias; registra evento `discovery` |
| `/mode` | `manual` / `automatic` en caliente, persiste en sesión |
| `/provider` | Muestra actual `*`, lista y CRUD: seleccionar / agregar / editar / eliminar. `api_key` enmascarada (`****` + últimos 4). No se elimina el activo. Activar = hot-swap de url/key/effort + persistencia |
| `/model` | Muestra `current *` y lista `GET {base_url}/models` del provider activo; seleccionar o ingresar manual si `/models` falla. Guarda `model` en config y `last_model` del provider |
| `/session` | Estado actual + todas las sesiones con `*` en la actual; abrir (guarda actual y restaura `cwd` y turnos de la elegida; abrir la actual = aviso) o eliminar (bloquea la activa); nombre opcional al crear y renombrar |
| `/cd` | Cambia el `path` de la sesión (`session.cwd`), valida que el directorio exista y completa rutas con `Tab`; sin `os.chdir` ni tocar `default_cwd` |
| `/clear` | Limpia solo Z2 (`clear_panel`) sin borrar Z1 ni el historial |
| `/history` | Turnos de la sesión actual con Acciones y estado (`ok/error/rechazado`); `Enter` muestra la pareja Q&A completa sin truncar y ofrece limpiar el historial |
| `/new` | Guarda actual y crea sesión limpia (nombre opcional) |
| `/config` | 14 ajustes conductuales (historial, sesiones, aprobaciones, red, reintentos, límites TUI) y paleta de 4 temas (`theme`), sin credenciales ni conexión; edición en el lugar y en caliente |
| `/effort` | `none` (apagado) / `low` / `medium` / `high`; hot-swap + persiste en config y provider |
| `/memory` | Placeholder: «idea, sin datos» (Yoke no aprende nada) |
| `/quit` `/exit` | Sale guardando la sesión |

Fallback al activar provider: `last_model` del provider → primer modelo de
`/models` → sin modelo con aviso.

## 10. Decisiones, riesgos aceptados y pendientes

- Aceptado: `api_key` en texto plano en la DB local; `bash` puede volverse
  automático si se edita su `risk` en sqlite; la DB puede recrearse desde 0;
  las aprobaciones `always` pueden persistir entre sesiones si
  `always_scope = persistent` (tabla `always_allowed`).
- `/connect` eliminado: `/provider` + `/model` + `/effort` cubren la conexión.
- `/memory` queda como idea hasta definir qué aprende Yoke, quién lo escribe y
  cómo se inyecta sin romper el stateless del Selector.
- `v0.9.0` resolvió las correcciones mínimas detectadas en la sesión real
  `9a5fcb855e84`: clasificación del código de retorno de `bash`, submenús que
  consumen `volver`, limpieza de ANSI, `session.turn` por turno del modelo y
  key única en `providers`/`config`. La confirmación es seleccionable en la TUI
  (`v0.15.0`) y por texto en modo plano.
- `v0.12.0`: evaluación offline y acotada con modelo; `discover` no se usa como
  puerta del Selector (ver §6).
- `v0.13.0`: validación de `arguments` contra el manifiesto antes de proponer;
  un plan inválido no deja rastro en la sesión.
- `v0.14.0`: marca y log unificado de planes degradados que sí ocurren hoy;
  sin shortlist ni piso fijo adicional.
- `v0.15.0`–`v0.37.0`: TUI de 4 zonas, historial persistente, `/config` con
  paletas, `/cd`, `/clear`, `/history` y campos inline; cada tarea cerrada con
  VERDE en `TODO.md`.
- `v0.39.1`: reintentos automáticos en llamadas al modelo y `retry_mode`
  (`auto`/`manual`) en `/config`; `manual` sin reintentos automáticos hasta el
  botón de `v0.39.3`.
- `v0.39.2`: espera visible solo TUI como línea transitoria en Z2
  (`Pensando`/`Trabajando`/`Redactando`/`Reintentando n/N`) con loader
  `.`/`..`/`...`; en modo plano no cambia la salida.
- `v0.19.0`: archivado (`rechazado`): fila de notificaciones de tareas en
  background sin origen de eventos mientras la ejecución en segundo plano siga
  fuera de alcance (§12); reevaluar si se define `bash` async y su cola.

## 11. Método y nombres

**Método:** contract-first + ATDD/SBE; el flujo se prueba con un cliente falso
(selector y humanizador guionados), `ScriptedGate` para la puerta, `ScriptedIO`
para los submenús y sqlite/sesiones en `TemporaryDirectory`. Sin red ni modelo
real en la suite.

**Nombres:** Yoke es el orquestador; *Selector* y *Humanizador* son los dos roles
del modelo. "REPL" es la interfaz; "harness" es el sistema que envuelve al
modelo y controla el loop.

## 12. Fuera de alcance

Subagentes, MCP, bash en segundo plano, plan mode, caché de ayuda, estado
Python entre turnos, multiusuario, administración web, `git push` sin permiso
explícito y operador persona.
