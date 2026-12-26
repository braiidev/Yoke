# TODO — Yoke

## Diseño
Yoke v2 (Estructura): modelo stateless, sin memoria propia, sin `session.messages`
ni system prompt de identidad; Yoke inyecta catálogo completo + Turno inmediato
anterior completo + petición al Selector. Turno 1—N Acción. Catálogo inicial de
6 tools editable en sqlite, con `risk` gobernando la aprobación (sin excepción
dura para `bash`). Persistencia sqlite separada de la sesión: configuración,
proveedores, catálogo de tools y log global de ejecuciones; Turno/Acción siguen
en JSON. Una sola fuente de verdad para la `api_key`: provider activo →
`providers`; config directa → `config`. Riesgos aceptados: `api_key` en texto
plano en `.db`; `bash` puede volverse automático si se edita su `risk`.
Ver `DISCOVERY.md`.
v3 (estilismo, acuerdo visual en `ReclaimLayout.output`): TUI `curses` de 4
zonas (Status fijo arriba, Z1 transcripción, Z2 dinámica, Z3 prompt fijo
rotulado + ayuda) sobre la misma lógica, estado y contrato; confirmación por
tecla `o/a/c` + flechas, ventanita de hasta 5 sugerencias y modo plano automático
sin TTY (`--once`, pipes, tests, `NO_COLOR`, `YOKE_UI=plain`) como referencia de
igualdad. En Zona 2 no hay números ni teclas `1-9`: filas con viñeta `-`,
`▸` de cursor y `*` de selección actual, sin duplicarlas en barra horizontal;
una única barra de acciones contextual al pie (`[ volver ]`, `[agregar]  [ volver ]`,
`[ver] [editar] [eliminar] [volver]`, `[Abrir] [Eliminar] [Volver]`), navegable
con `↑↓` (de la última fila baja a la barra, `↑` vuelve a la lista) y `←→` entre
botones; `Enter` sobre una fila la selecciona y cambia la barra. Rotulación de
secciones en negrita/subrayado; paleta fija; `/config` theme y `/memory` diferidos.
Edición en el lugar (`InlineEdit`, `yoke/inline.py`): patrón reutilizable para
vistas Z2 con filas alineadas y etiquetas legibles, donde `Enter`/`→` avanza,
`←` retrocede y los campos abiertos piden un valor acotado, repintando sin
cerrar el submenú; reutilizar en otras vistas antes que campos a ciegas en Z3.
Auditoría de vistas (2026-12-25): `InlineEdit` se aplica como estética de
etiquetas alineadas y español legible donde hay estado que mostrar, no como
gesto de edición salvo en `/config`. `cwd` → `path` es solo rotulación; `/cd`
cambia `session.cwd` (ámbito de tools, `bash` y reapertura), sin `os.chdir` ni
cambio de `default_cwd`. `/history` Enter = ver pareja Q&A completa sin truncar.
`/session` incorpora nombre opcional al crear y acción renombrar.
Acuerdo Z1 + campos (2026-12-25, artefacto de diseño aprobado): Z1 parte las
respuestas por línea y renderiza Markdown completo (títulos, negrita, cursiva,
código, bloques, listas y tablas) solo en filas `response`, sin mutar
`transcript` ni el historial; scroll con `RePg/ReAv` y `Ctrl+B/F`. Criterio
único de campos `elegir`/`rotar`/`escribir` sobre `InlineField`, sin
enumeraciones escritas a mano ni claves internas, con error persistente y `[OK]`
sin cerrar el submenú; todo formulario pasa a Z2 (filas navegables como
`/config`), Z3 queda para el prompt principal y la entrada acotada. Inventario
de comandos → zonas → criterio y desglose en `v0.35.0`/`v0.36.0`/`v0.37.0`.

## Decisiones
v0.0.0 - cerrado - Fase 0: descubrimiento homologado y repo inicial - Contrato, método y arquitectura en `DISCOVERY.md`; VERDE 2026-12-22; tag `v0.0.0`.
v0.0.1 - rechazado - Decisión: `--help` con o sin aprobación - Es comando de control, no herramienta; no pide aprobación.
v0.0.2 - rechazado - Decisión: `search` web en etapa 1 o 3 - El rediseño fija 5 tools y `search` solo local; sin web.
v0.1.0 - rechazado - Yoke: selector + humanizador, 5 tools fijas y concatenación - Reemplazada de raíz por Estructura v2: catálogo editable en sqlite, 6 tools, modelo stateless, Turno/Acción y gate por `risk`; el commit se mantiene en la historia lineal.
v0.2.0 - rechazado - Etapa 2: escritura - Reemplazada por el rediseño Yoke en `v0.1.0`.
v0.3.0 - rechazado - Etapa 3: ejecución - Reemplazada por el rediseño Yoke en `v0.1.0`.
v0.4.0 - cerrado - sqlite: 3 tablas, catálogo de 6 tools y precedencia de config - `config`, `tools`, `execution_log`; bootstrap de 6 tools en sqlite con `tags`; `list` implementada; env > sqlite > default; VERDE 2026-12-23; tag `v0.4.0`.
v0.5.0 - cerrado - Turno/Acción y reemplazo de raíz en `loop.py` - Selector stateless con catálogo completo + Turno anterior completo + petición; sin `session.messages` ni identidad; respaldo en `session.messages` y log global de ejecuciones; atajo `unsupported` conservado; VERDE 2026-12-23; tag `v0.5.0`.
v0.6.0 - cerrado - Gate por `risk`, vista en vivo y salida de `search` - `[RUN]` legible antes de ejecutar, `[OK]` con conteo de coincidencias, `[ once ] [ always ] [ cancel ]` y `always` por comando exacto en memoria de la sesión; sin excepción dura para `bash`; VERDE 2026-12-23; tag `v0.6.0`.
v0.7.0 - cerrado - Comandos con submenú, providers y navegación de sesión - Sin args: /provider, /model, /session, /history, /new, /config, /effort, /mode, /tools, /discover, /help, /quit, /memory (idea); tabla providers en sqlite; hot-swap; /connect eliminado; VERDE 2026-12-23; tag `v0.7.0`.
v0.8.0 - cerrado - Documentación Estructura v2 - Reemplazo de `DISCOVERY.md`, actualización de `README.md`, `AGENTS.md` y alineación de versión; VERDE 2026-12-23; tag `v0.8.0`.
v0.9.0 - cerrado - Correcciones mínimas detectadas en sesión real `9a5fcb855e84` - (1) `bash` con `returncode != 0` → `ToolError`, `Accion.estado=error`, `[ERROR]`, `execution_log.estado=error`, con `código: N` y stdout/stderr reales para el humanizador; (2) cada comando abre su submenú y consume `volver` ahí, incluidos los de solo lectura; `/config` pasa a ser puro Yoke (sin credenciales ni conexión, contenido por definir); (3) limpiar escapes ANSI en `_bash`; (4) `session.turn` cuenta solo turnos usuario→modelo; (5) una sola fuente de verdad para `api_key` (provider activo → `providers`; config directa → `config`), sin copia duplicada.
v0.10.0 - cerrado - Regla de lista única con `*` en vistas con estado - `/session` sin dedup: todas las sesiones con `*` en la actual, `abrir` la actual = aviso, `eliminar` la actual bloqueada; `/mode` y `/effort` marcan `*` en la opción actual (en `/provider` y `/model` ya aplicaba).
v0.11.0 - cerrado - CRUD de tools en `/tools` - Seleccionar / agregar / editar / eliminar sobre `tools` en sqlite, con la misma regla de lista única (`*` en la seleccionada); las 6 predeterminadas no se modifican ni eliminan; aviso explícito de que una fila nueva no crea handler de ejecución; VERDE 2026-12-24; tag `v0.11.0`.
v0.12.0 - cerrado - Evaluación de `discover` y selector - Fixture etiquetado de 20 casos (`evals/discover_eval.py`): `discover` recall@1/@3/@5 = 58/83/92% con 6 tools y 39/83/83% con 14; lote del Selector de 12 casos con `reasoning_effort=low` = 11/12; decisión: catálogo completo al Selector, sin shortlist ni selector adaptativo (umbral para reconsiderar: recall@k ≥ 90%); VERDE 2026-12-24; tag `v0.12.0`.
v0.13.0 - cerrado - Endurecimiento del selector - `validate_plan` contrasta `arguments` contra el manifiesto (`required`, `additionalProperties`, `type`, `enum`, `minimum`/`maximum`) antes de proponer; plan inválido = `YokeError` sin persistir `user_message`, `messages`, `turn` ni `events`; `tool` inexistente conserva el atajo `unsupported`; VERDE 2026-12-24; tag `v0.13.0`.
v0.14.0 - cerrado - Planes degradados con marca y log unificado - `unsupported`, `tool_inexistente` y plan inválido: representación `[DEGRADADO]` en vista, `Turno.degradacion` + evento `degraded_plan` y fila `estado='degradado'` en `execution_log` para los turnos persistidos; plan inválido sigue sin persistir (v0.13.0); sin piso fijo adicional (catálogo completo + 6 bootstrap ya lo cubren); VERDE 2026-12-24; tag `v0.14.0`.
v0.15.0 - cerrado - TUI curses y confirmación seleccionable (v3 estilismo) - Acuerdo visual de Zona 2 en `ReclaimLayout.output`; 4 zonas (Status, Z1 transcripción, Z2 dinámica, Z3 prompt rotulado + ayuda), ventanita de hasta 5 sugerencias (`↑↓` navegan/scrollean, `Enter` escribe y envía, `Tab` solo completa, `Esc` cierra), Zona 2 sin números ni `1-9` (filas con `-`, `▸`, `*`, encabezados en negrita/subrayado, sin filas duplicadas), una barra de acciones contextual navegable con `↑↓`/`←→` (`Enter` sobre fila la selecciona y cambia la barra), atajos `c/e/D` sobre la fila bajo cursor, `[ver detalle]` → `/tools` marcada y `[ Nueva ]` → `/new`, cierre automático al completar una acción con `[OK]`, panel truncado al ancho con scroll que sigue a `▸` sin reiniciarse por prompt, `RePg/ReAv`, rotulado `> `/`opción ▸ `/`texto: `/`número: ` sin eco de atajos, resultados de `/discover` visibles en Z2, cursor oculto y `ESCDELAY=25`, cartel único de `D`, overlay `o/a/c` + `←/→`, modo plano como fallback y referencia; sin cambios de lógica, sqlite ni contrato; VERDE 2026-12-24; tag `v0.15.0`.
v0.16.0 - cerrado - Mejorar la experiencia del Selector - Evaluación/decisión registrada (catálogo completo al Selector; sin shortlist adaptativo hasta recall@k ≥ 90%); VERDE usuario.
v0.17.0 - rechazado - Navegación vim `h/j/k/l` con toggle en `/config` y leader key en el prompt - Deprecada a pedido del usuario (2026-12-25); la navegación se resuelve con flechas/atajos actuales.
v0.18.0 - cerrado - Arranque sin conexión - Quitar el `return 2` previo al REPL en `cli.py` y marcar `(sin conexión)` en banner/estado para poder configurar `/provider` y `/model` en la primera sesión; `LiveClient.chat` ya falla con `ModelError` controlado; sin cambios a sqlite, lógica ni contrato de turnos; VERDE 2026-12-24; tag `v0.18.0`.
v0.19.0 - rechazado - Fila de notificaciones para tareas en background - Sin origen de eventos: no existe ejecución en segundo plano (fuera de alcance en DISCOVERY.md §12); reevaluar solo si se define `bash` async y una cola de eventos.
v0.20.0 - cerrado - Enter sobre una fila lleva `▸` a la barra de acciones - `Enter` sobre fila selecciona/marca `*` y mueve foco al primer botón de la barra; `Enter` en barra ejecuta el verbo; no aplica a elecciones de valor (`/effort`, `/mode`) donde `Enter` aplica la opción; en `/discover` ya salta a `[ver detalle]`; VERDE usuario.
v0.22.0 - cerrado - Historial persistente y fixes de flechas - Historial del prompt (mensajes/comandos) persistido en sqlite (`prompt_history`, tope 500, dedupe consecutivo, solo prompt principal); carga al iniciar TUI; fix ↑/↓ bloqueado por sugerencias cuando el historial trae `/comando`; fix ↓ restaura borrador/prompt vacío al salir del historial; VERDE usuario.
v0.23.0 - cerrado - B1 UX scroll Z1 e historial - Z1 se desplaza con `RePg/ReAv` y `Ctrl+B/Ctrl+F`; `↑/↓` quedan para historial del prompt; indicador de posición de scroll en Z1 (`↑ N líneas arriba`) cuando hay offset; hint Z3 actualizado; VERDE usuario.
v0.24.0 - cerrado - A3 robustez y observabilidad - Fallos de historial capturan solo `OSError/sqlite3.Error` (no `Exception` ciega); WARN visible al cargar/guardar historial en TUI; queda pendiente limpieza de `ResourceWarning` en tests para barrido final; VERDE usuario.
v0.25.0 - cerrado - A2 abstraer CRUD de menús - Extracción segura de repetición en `menus.py` (`_names`, `_pick_provider`, `_ask_nonempty`, `_confirm`) aplicada a provider/tools/model/new; fix UX /tools: `ver/seleccionar` no cierra submenú, muestra detalle de tool y mantiene cursor en la seleccionada; VERDE usuario.
v0.26.0 - cerrado - A1.1 modularizar UI pura - Helpers puros extraídos a `yoke/ui_format.py` por corte exacto desde `HEAD` (constantes/regex, labels/hints, parsing de panel, completions, estilos); `ui.py` solo importa, sin cambio de comportamiento ni contrato; 141 tests OK; VERDE usuario.
v0.27.0 - cerrado - A4/B3/B4 mejoras incrementales - Heurística conservadora anti-secretos en `prompt_history` (carga y guardado) + acción `[limpiar historial]` en `/history` (confirma, borra sqlite y memoria); indicador/ayuda de scroll Z1 verificada (v0.23.0); `/discover` muestra `[risk: …] tags: …`; cache de `/models` por visita al submenú `/model`; hint Z3 compacto en terminales < 72 columnas; 147 tests OK; VERDE usuario.
v0.28.0 - cerrado - Ordenar /history de más reciente a más antiguo - Numera [1] = último turno, muestra hora del evento `user_message` cuando existe y encabezado `N turnos · más reciente arriba`; fix: `[limpiar historial]` sigue en la barra aunque haya turnos (antes quedaba oculto tras `if items:`); VERDE usuario.
v0.28.1 - cerrado - Barrido final: limpiar `ResourceWarning` y estado del TODO - `closing()` en conexiones sqlite de `tests/test_db.py`, cierre de `HTTPError` en `fetch_models` y test de 401, y corrección de `v0.26.0` (`en curso` → `cerrado`); 0 warnings, 148 tests OK; VERDE usuario.
v0.29.0 - cerrado - /config conductual y paletas - 11 ajustes persistidos en sqlite (historial/sesiones, aprobación/seguridad, red/rendimiento, límites TUI) + `show_commands_in_z1`; 4 paletas (classic/dusk/contrast/mono) con hex 256 y fallback Clásico de 8 colores si COLORS<=16, ancla `alerta`=amarillo soportada; símbolos fijos y `[INFO]` solo en notas explícitas, diálogo sin marcador ni color (eco `text`, respuesta `response` tenue); Z0 en 2 líneas (`Yoke v… | sesión: … | proveedor: modelo` y `cwd | turnos`), saludo `Yoke está listo, ¿que hacemos hoy?` y modo solo en Z3 `[manual] >`/`[auto] >`; NO_COLOR y env ganan; acuerdo visual de `index.html` y `peticion.md`; 168 tests OK; VERDE usuario 2026-12-25; tag `v0.29.0`.
v0.30.0 - cerrado - Iconos opcionales en Z1 y Z0 de una fila - `show_icons` (on por defecto, en caliente vía `/config` opción 13, override `YOKE_ICONS`, y off automático si la terminal no es UTF-8); iconos `❯` (pedido, en `info`), `↳` (respuesta tenue) y `▶ ● ■ ▲ ⊘ ◆ ●` delante de los `[TAG]` sin cambiar símbolos ni textos; Z0 en una sola fila con prioridad del bloque izquierdo y truncado por la derecha (`cwd | turnos`), separador en fila 1 y una fila más para Z1; paletas y Z3 intactos; 172 tests OK; VERDE usuario 2026-12-25; tag `v0.30.0`.
v0.21.0 - cerrado - Ayuda contextual, `/help` y barras de entidad - Z3 hints con acción/modo + prompt real (`Enter/Esc`), etiquetas contextuales (`seleccioná`/buscar/nombre/...), sin escritura en menú/pick; `/model` normalizado y selecciona al Enter; barras de entidad con `agregar/crear/ingresar/Nueva` navegable aun con fila seleccionada; sin literal `(del seleccionado)` en `/discover`; reabre última sesión del mismo cwd y restaura historial en Z1; fix scroll Z1 (limpieza de frame + RePg/ReAv historial); VERDE usuario.
v0.35.0 - cerrado - Z1 sin truncado y Markdown completo - Partir saltos de línea en filas reales, corregir `max_scroll` y renderizar títulos, negrita, cursiva, código, bloques, listas y tablas solo en respuestas `response`, sin tocar `transcript` ni historial; 201 tests OK; VERDE usuario 2026-12-25; tag `v0.35.0`.
v0.36.0 - cerrado - Criterio único de campos y formularios en Z2 - `elegir`/`rotar`/`escribir` sobre `InlineField` con catálogo compartido, filas `[n] etiqueta: valor` navegables por gestos, error de validación persistente y `[OK]` sin cerrar submenú; migrados `/tools`, `/provider`, `/session`, `/cd`, `/history`, `/new`, `/discover`, `/model`, `/effort`, `/mode` y `/config`; 209 tests OK; VERDE usuario 2026-12-26; tag `v0.36.0`.
v0.37.0 - cerrado - Z2 legible sin truncado - `_panel_rows` con wrap por continuación en lugar de `…`, `_follow_cursor` contempla el bloque envuelto y `_detail_lines`/`_show_pair`/`_tool_lines` usan el ancho real de Z2 (`panel_width`) conservando el ancho histórico en modo plano; 211 tests OK; VERDE usuario 2026-12-26; tag `v0.37.0`.
v0.34.0 - cerrado - `/clear` y divisor tenue entre parejas Z1 - `/clear` vacía solo Z2 (`clear_panel`) sin borrar Z1 ni historial, aviso en Z3; regla `─` dibujada antes de cada pedido `❯` desde el segundo sin mutar `transcript`; 193 tests OK; VERDE usuario 2026-12-25; tag `v0.34.0`.
v0.33.0 - cerrado - `/cd`, leyenda `path` y Tab de rutas - `cd` valida directorio existente y actualiza `session.cwd` (sin `os.chdir` ni tocar `default_cwd`); `cwd` → `path` en Z0, modal y vistas; `path_completions` (`yoke/paths.py`) en campos `ruta:` y tras `/cd`; 190 tests OK; VERDE usuario 2026-12-25; tag `v0.33.0`.
v0.32.0 - cerrado - Limpieza y alineación de vistas existentes - `/effort` sin línea `actual:`; `/help` sin muletas ni `gobernado por risk`; `/tools` sin `actual: (ninguna)` ni `en sqlite`, `cantidad: N` y detalle en español; `/provider` sin snake_case y cabecera alineada; `/session` con nombre opcional + renombrar; `/history` Enter = pareja Q&A completa sin truncar; 184 tests OK; VERDE usuario 2026-12-25; tag `v0.32.0`.
v0.31.0 - cerrado - `/config` alineado, sin leyendas y con edición en el lugar - `InlineEdit` (`yoke/inline.py`) con etiquetas legibles, sin snake_case ni `(en caliente)`; `↑↓` fila, `Enter/→` cambia, `←` anterior; discretos ciclan y numéricos dan pasos con `←/→` y campo acotado con `Enter`; persiste, aplica en caliente y repinta Z2/Z1 sin cerrar ni perder el cursor; modo plano mantiene `editar` + número/etiqueta + valor; 173 tests OK, 0 warnings; VERDE usuario 2026-12-25; tag `v0.31.0`.
v0.38.0 - cerrado - Archivar `v0.19.0` y alinear `DISCOVERY.md` - Encabezado hasta `v0.37.0`, `always_scope`/tabla `always_allowed`, 6 tablas, sesión con `nombre`, `/cd`, `/clear`, `/history`, `/config` y `/session` reales, fuera la vista 2.5v y la cola falsa de `v0.15.0`/`v0.16.0`; README alineado (UI Z2/Z3, sugerencias configurables, comandos, 6 tablas, sesión); `ReclaimLayout.output` eliminado; 211 tests OK; VERDE usuario 2026-12-26; tag `v0.38.0`.
