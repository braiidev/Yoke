# TODO — repl-operador

## Diseño
Agent harness de terminal en Python: REPL con operador IA (Yoke: selector +
humanizador), registro declarativo, 5 tools fijas (`read`, `write`, `edit`,
`bash`, `search` local), descubridor y puerta humana. Contrato, método y
arquitectura en `DISCOVERY.md`.

## Decisiones
v0.0.0 - cerrado - Fase 0: descubrimiento homologado y repo inicial - Contrato, método y arquitectura en `DISCOVERY.md`; VERDE 2026-12-22; tag `v0.0.0`.
v0.0.1 - rechazado - Decisión: `--help` con o sin aprobación - Es comando de control, no herramienta; no pide aprobación.
v0.0.2 - rechazado - Decisión: `search` web en etapa 1 o 3 - El rediseño fija 5 tools y `search` solo local; sin web.
v0.1.0 - verificar - Yoke: selector + humanizador, 5 tools fijas y concatenación - Operador siempre IA; `read`, `write`, `edit`, `bash`, `search`; manual/automático con preaprobados `read`/`search`; hasta 3 peticiones en orden, un nivel; `REPL_OPERADOR_REASONING_EFFORT` opcional; regla anti tool-call nativo en prompt del selector; 32 tests verdes; pendiente VERDE.
v0.2.0 - rechazado - Etapa 2: escritura - Reemplazada por el rediseño Yoke en `v0.1.0`.
v0.3.0 - rechazado - Etapa 3: ejecución - Reemplazada por el rediseño Yoke en `v0.1.0`.
v0.4.0 - idea - `yoke connect` - Guardar proveedor, modelo y clave en configuración persistente en vez de variables de entorno; ver `DISCOVERY.md` §9.
v0.5.0 - pendiente - Evaluación de `discover` y selector - Fixture offline de casos etiquetados con recall@k contra catálogo de 5 y de 10-15 tools, midiendo también frecuencia de fallback a catálogo completo; evaluación end-to-end acotada con `reasoning_effort=low`; decidir umbral y selector adaptativo con datos.
v0.6.0 - pendiente - Endurecimiento del selector - Validar `tool` + `arguments` contra manifiesto antes de proponer; no persistir `user_message` hasta plan válido; acotar historial reenviado al selector.
v0.7.0 - idea - Selector no seguro y plan degradado - Definir en Estructura/Vista cómo se representa, marca y loguea un plan que usó fallback por shortlist vacío, y si hace falta piso fijo de tools comunes; no solo como detalle de código.
