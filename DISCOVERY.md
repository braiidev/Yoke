# Descubrimiento — REPL con operador

Documento canónico de diseño: el resto de los archivos referencia este.
Estado: homologado el 2026-12-22. Pendiente VERDE.
Alcance: definir qué se construye, con qué límites y en qué orden. Sin código.

## 1. Producto

REPL de terminal en Python. Dentro del loop hay un operador que puede ser una
persona o una IA; el actor y el modo son ejes separados. El modo es la política
de aprobación: manual pausa cada propuesta para leerla y aprobarla en cada
ejecución; automático corre sin pausa lo previamente aprobado. Se alterna en
caliente sin perder la sesión. La IA se conecta a una API compatible (Groq u
otra) o no se conecta: el REPL funciona sin modelo.

El operador no tiene capacidades implícitas. Ve las herramientas registradas en
la sesión; si necesita otra, el programa consulta el descubridor. Si el índice
no la tiene, la respuesta es "herramienta inexistente". No inventa, no prueba
por otra vía.

Referencia de comportamiento: pi (prompt mínimo, herramientas declaradas,
observabilidad). No es dependencia ni fork.

## 2. Principios

- **Mínimo:** pocas herramientas, prompt corto, sin caché, sin estado Python
  entre turnos.
- **Registro como fuente de verdad:** lo que no está registrado no existe para
  el operador, salvo `bash` cuando está activo.
- **El programa resuelve, el operador declara:** activas, índice, activación y
  "inexistente" los decide el programa.
- **Humano en la puerta:** en manual toda propuesta se lee, se explica y se
  aprueba en cada ejecución; en automático solo corre lo preaprobado.
- **Trazable:** todo queda en un log de eventos JSON.

## 3. Etapas

Tres rebanadas verticales. Cada una es operable de punta a punta; no se avanza
hasta cerrar la anterior con VERDE.

### Etapa 1 — solo lectura
- Activas: `read`, `list`, `search` (scope local).
- Operador persona o IA. En manual invoca por comando; en automático el operador
  IA decide turno a turno. Sin Python ni bash.
- Manual pausa cada propuesta, incluida la lectura; automático puede preaprobar
  las de solo lectura para correr sin pausa.
- Sesión JSON, traza, cambio de operador y de modo, registro y descubridor
  filtrado por etapa.

### Etapa 2 — escritura
- Se suman `write` y `edit`.
- En manual, cada escritura se propone con ruta y diff/contenido; se lee y se
  aprueba o rechaza en cada ejecución.
- En automático, solo corren las escrituras preaprobadas; las demás vuelven a
  manual.
- El rechazo vuelve al operador como resultado; la sesión continúa.
- Regla por defecto: crear un archivo inexistente no es destructivo; sobrescribir
  o editar contenido existente sí. Configurable por tarea o sesión.

### Etapa 3 — ejecución
- Se suman `python`, `bash`, `git`, `pip`, `fetch` y `search` (scope web).
- `python`: un subproceso nuevo por turno; sin estado entre evaluaciones.
- `bash`: comando completo, directorio y timeout; se muestra el comando crudo,
  se explica en una línea y se aprueba. Concatenaciones y pipes libres, sin
  validador ni tope. `.sh` es opcional para leer comandos largos como archivo.
- `git`, `pip` y `fetch`: plugins de binario/API con manifiesto propio.
- En manual, toda llamada de etapa 3 pausa y se aprueba; en automático, solo
  corre lo preaprobado. La preaprobación se configura por herramienta, tarea o
  sesión.

## 4. Herramientas y registro

| Herramienta | Etapa | Riesgo | Notas |
|---|---|---|---|
| `read` | 1 | lectura | Archivos de texto e imágenes |
| `list` | 1 | lectura | Listado de directorios |
| `search` local | 1 | lectura | Búsqueda en archivos |
| `write` | 2 | escritura | Crear o sobrescribir |
| `edit` | 2 | escritura | Reemplazo exacto con diff |
| `python` | 3 | ejecución | Subproceso por turno |
| `bash` | 3 | ejecución | Comando → explicación → aprobación |
| `git` | 3 | ejecución | Plugin; subcomandos según manifiesto |
| `pip` | 3 | ejecución | Plugin; instalación de dependencias |
| `fetch` | 3 | red | Plugin; recupera una URL |
| `search` web | 3 | red | Scope de `search`; resultados/snippets |

**Dos niveles.** Activas: las cinco base (`read`, `list`, `search`, `write`,
`edit`), más lo que se active en la sesión. Índice: el resto de los manifiestos,
buscables por el descubridor. El prompt del operador solo lista las activas.

**Manifiesto mínimo:** `{nombre, tipo, comando o implementación, descripción,
esquema de argumentos, riesgo, etapa, fuente de ayuda}`.

**Descubridor.** Recibe una consulta, busca en el índice por nombre, descripción
y etiquetas, y devuelve manifiestos candidatos. No ejecuta nada. Está filtrado
por etapa: en la etapa 1 no puede devolver `write` ni `bash`.

**Activación.** Por defecto pide confirmación (manual). Si la herramienta o la
sesión están en automático, se activa sola porque ya estaba preaprobada. Queda
en el log qué se buscó, qué se encontró, quién activó y con qué política.

## 5. Protocolo operador ↔ programa

1. El usuario hace una petición.
2. El operador la interpreta y declara qué herramienta necesita, o la llama si
   ya está activa.
3. El programa resuelve contra las activas.
4. Si está, se usa: en manual se pausa y se aprueba; en automático corre sin
   pausa si ya estaba preaprobada.
5. Si no está, el operador dice "no tengo esta herramienta"; es una señal, no
   un error.
6. El programa lanza el descubridor sobre el índice.
7. Si hay candidato, se activa según la política.
8. Si no hay, el operador responde "herramienta inexistente". Fin.

La resolución la hace el programa; el operador solo declara la necesidad.

## 6. Permisos

- **Manual:** cada propuesta se lee, se explica y se aprueba en cada ejecución,
  sea lectura, escritura o ejecución; nada corre sin pausa.
- **Automático:** corre sin pausa solo lo que ya fue aprobado antes
  (preaprobación). Lo no preaprobado se comporta como manual y pausa.
- La preaprobación es configurable por herramienta, tarea o sesión, y revocable;
  queda registrada en el log. Ejemplo: `list` preaprobado corre sin pausa tanto
  con operador persona como con IA.
- Por defecto, la preaprobación se concede a herramientas de solo lectura;
  escritura, ejecución y red requieren aprobación explícita para preaprobarse.
- La propuesta muestra, en este orden: comando o acción cruda, ruta/directorio,
  timeout, y una explicación en una línea. La explicación ayuda a leer; no se
  confía en ella.
- Rechazo: no se ejecuta nada y el rechazo vuelve al operador como resultado.
- El riesgo es dato del manifiesto; el modo es política, no identidad del actor.
- El registro no es frontera de seguridad; la puerta humana sí.

## 7. Sesión

Archivo JSON con log de eventos: entrada, propuesta, aprobación, llamada,
resultado, error, descubrimiento, activación, cambio de operador y cambio de
modo. Sirve al operador como contexto y a la persona para auditar, reanudar y
exportar. Sin claves de API. Sin caché de ayuda. Exportar a Markdown es una
vista posterior, no un segundo formato canónico.

## 8. Búsqueda y red

- `search` tiene dos scopes: `local` y `web`.
- `local` es etapa 1, solo lectura de archivos.
- `web` devuelve resultados/snippets, abre red y se trata como riesgo `red`:
  etapa 3 por defecto, pausa en manual, preaprobable en automático, contenido no
  confiable.
- `fetch` recupera una URL puntual; es un plugin separado.
- Sin caché: la ayuda de un binario se pide con `--help` en runtime.

## 9. Capas y flujo

```
Usuario → Interfaz REPL → Sesión → Orquestador
                                      │
                                      ▼
                         Operador (persona o IA)
                                      │ propuesta / tool call
                                      ▼
                                  Registro
                                      │
                                      ▼
                         Puerta: manual pausa y aprueba
                                 automático: preaprobado corre sin pausa
                                      │
                                      ▼
                                  Ejecutor
                                      │ resultado / error
                                      └──► vuelve al operador
```

El adapter del modelo solo se usa si el operador es IA. El modo no cambia quién
opera; cambia si la puerta pausa o deja correr lo preaprobado.

| Capa | Recibe | Devuelve | Falla si |
|---|---|---|---|
| Interfaz | Texto o comando | Evento, render, aprobación | Entrada vacía o mal formada |
| Sesión | Evento | Estado y log | JSON corrupto |
| Orquestador | Evento + estado | Resolución | Turno sin cierre, tool call desconocido |
| Operador (persona o IA) | Contexto + activas | Texto, comando o tool call | Entrada inválida o respuesta ambigua |
| Modelo (si operador IA) | Prompt + activas | Texto o tool call | Timeout, API caída, respuesta inválida |
| Registro | Nombre o consulta | Manifiesto o candidatos | Nada coincide (es "inexistente") |
| Puerta | Propuesta + política | sí / no / sin pausa | Sin respuesta humana en manual |
| Ejecutor | Llamada aprobada o preaprobada | Salida, código o error | Timeout, crash, binario ausente |
| Persistencia | Evento | Log actualizado | Disco lleno o sin permiso |

## 10. ERD

```mermaid
erDiagram
    SESSION ||--o{ TURN : contiene
    SESSION ||--o{ ACTIVE_TOOL : habilita
    SESSION ||--|| POLICY : aplica
    SESSION }o--|| MODEL_ADAPTER : usa
    TURN ||--o{ EVENT : registra
    EVENT ||--o| APPROVAL : requiere
    EVENT ||--o| EXECUTION : dispara
    EVENT ||--o| DISCOVERY : consulta
    TOOL_MANIFEST ||--o{ ACTIVE_TOOL : instancia
    TOOL_MANIFEST ||--o{ DISCOVERY : aparece
    APPROVAL }o--|| POLICY : evalua
    EXECUTION }o--|| TOOL_MANIFEST : ejecuta

    SESSION {
        string id
        string cwd
        string operator
        string approval_mode
        string model
        string stage
    }
    TURN {
        string id
        int index
    }
    EVENT {
        string id
        string type
        datetime ts
    }
    TOOL_MANIFEST {
        string name
        string kind
        string risk
        int stage
    }
    ACTIVE_TOOL {
        string name
        string activation_by
    }
    APPROVAL {
        string decision
        string by
    }
    EXECUTION {
        string status
        int exit_code
    }
    DISCOVERY {
        string query
        bool found
    }
    POLICY {
        string default_mode
        string default_risk
        string preapproved
    }
```

| Relación | Cardinalidad | Significado |
|---|---|---|
| Sesión → Turnos | 1 a N | Turnos acumulados mientras vive |
| Turno → Eventos | 1 a N | Traza ordenada del turno |
| Sesión → Activas | 1 a N | Catálogo habilitado |
| Manifiesto → Activa | 1 a N | Un manifiesto en varias sesiones |
| Evento → Aprobación | 1 a 0..1 | Solo si la acción la requiere |
| Evento → Ejecución | 1 a 0..1 | Propuesta aprobada o preaprobada que se ejecuta |
| Evento → Descubrimiento | 1 a 0..1 | Consulta al índice |
| Aprobación → Política | N a 1 | Decisión contra la política vigente |

## 11. Decisiones abiertas

- **`--help`:** ¿pide aprobación como ejecución, o es lectura de documentación
  exenta? Default actual: runtime, sin caché; la puerta queda pendiente.
- **`search` web:** queda en etapa 3 por abrir red. Confirmar si se adelanta a
  la etapa 1 con aprobación propia.
- **Dónde viven sesiones, configuración y logs:** se define en `v0.1.0`.

## 12. Nombres y método

**Producto.** Agent harness de terminal (agentic REPL) con HITL, capability
gating y progressive tool disclosure. "REPL" es la interfaz; "harness" es el
sistema que envuelve al modelo, le da herramientas y controla el loop. Si
persona e IA alternan el control, es mixed-initiative.

**Método.** Contract-first + ATDD/SBE; EDD para lo que depende del modelo.
Walking skeleton como primer recorrido. Sin spec/plan/tasks por feature: el
contrato y el escenario ejecutable son la especificación. "Outcome-driven" se
usa descriptivamente; ODD queda fuera por ambigüedad (Organic vs Outcome).

**Arquitectura.** Hexagonal (puertos y adaptadores) con microkernel de
herramientas. Núcleo: loop, resolver, gate y session. Adaptadores: terminal,
modelo, herramientas, ejecutores y almacenamiento. Operador y puerta son
interfaces: un operador simulado y una puerta simulada permiten probar sin API
ni persona.

**Cuatro contratos ejecutables:**

1. `ToolManifest`: nombre, tipo, comando o implementación, descripción, esquema
   de argumentos, riesgo, etapa y fuente de ayuda.
2. `Event`: tipo, timestamp, turno y payload; el log es la sesión.
3. `Proposal/Approval`: acción cruda, ruta o cwd, timeout, explicación, decisión
   y quién decide.
4. `Policy`: modo por defecto, preaprobados y overrides por tarea o sesión.

Se escriben como esquemas y escenarios de aceptación, no como prosa adicional.

## 13. Fuera de alcance

Subagentes, MCP, bash en segundo plano, plan mode, herramienta de to-dos,
caché de ayuda, estado Python entre turnos, multiusuario, web pública de
administración y `git push` sin aprobación humana.
