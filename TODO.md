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
v0.15.0 - idea - Confirmación seleccionable (v3 estilismo) - Reemplazar `[ once ] [ always ] [ cancel ]` por opciones por tecla/botón sobre la misma lógica; hoy sigue en texto.
v0.16.0 - pendiente - Mejorar la experiencia del Selector - Evaluar (sin favorito) enriquecer descripciones/tags/ejemplos del catálogo, shortlist adaptativo recién con `recall@k ≥ 90%`, reparación acotada a 1 reintento ante plan inválido, o índice vectorial para catálogos grandes (rompe stdlib/DB recreable).
