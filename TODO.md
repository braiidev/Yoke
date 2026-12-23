# TODO — Yoke

## Diseño
Yoke v2 (Estructura): modelo stateless, sin memoria propia, sin `session.messages`
ni system prompt de identidad; Yoke inyecta catálogo completo + Turno inmediato
anterior completo + petición al Selector. Turno 1—N Acción. Catálogo inicial de
6 tools editable en sqlite, con `risk` gobernando la aprobación (sin excepción
dura para `bash`). Persistencia sqlite separada de la sesión: configuración,
catálogo de tools y log global de ejecuciones; Turno/Acción siguen en JSON.
Riesgos aceptados: `api_key` en texto plano en `.db`; `bash` puede volverse
automático si se edita su `risk`. Ver `DISCOVERY.md` (a reemplazar en v0.8.0).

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
v0.9.0 - pendiente - Correcciones mínimas detectadas en sesión real `9a5fcb855e84` - (1) `bash` con `returncode != 0` debe marcar `Accion.estado=error`, `[ERROR]` y `execution_log.estado=error` conservando stdout/stderr para el humanizador; (2) no mostrar `[ volver ]` en vistas de solo lectura ni mandar `volver` suelto al Selector; (3) limpiar secuencias ANSI en `_bash`; (4) separar `session.turn` (líneas) de cantidad de turnos del modelo; (5) evitar `api_key` duplicada en `config` y `providers`; (6) vista interactiva `once/always/cancel` (v3 estilismo).
v0.10.0 - pendiente - Evaluación de `discover` y selector (reubicada) - Fixture offline de casos etiquetados con recall@k contra catálogo de 6 y de 10-15 tools; evaluación end-to-end acotada con `reasoning_effort=low`; decidir umbral y selector adaptativo con datos.
v0.11.0 - pendiente - Endurecimiento del selector (reubicada) - Validar `tool` + `arguments` contra manifiesto antes de proponer; no persistir `user_message` hasta plan válido.
v0.12.0 - idea - Selector no seguro y plan degradado - Definir en Estructura/Vista cómo se representa, marca y loguea un plan que usó fallback por shortlist vacío, y si hace falta piso fijo de tools comunes; no solo como detalle de código.
