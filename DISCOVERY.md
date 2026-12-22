# Descubrimiento — Yoke (agent harness de terminal)

Documento canónico de diseño: el resto de los archivos referencia este.
Estado: rediseño acordado el 2026-12-23. Pendiente VERDE.
Alcance: qué se construye, con qué límites y en qué orden. Sin código.

## 1. Producto

REPL de terminal en Python. El operador es siempre una IA; la persona queda en
la puerta humana (HITL) para aprobar o rechazar. **Yoke** es el orquestador
entre el usuario y el modelo, con dos pasadas sobre el mismo modelo:

1. **Selector:** compara la petición con el system prompt y el catálogo de
   herramientas registradas, y decide si usar una tool, conversar o declarar
   que no hay herramienta para esa petición.
2. **Humanizador:** recibe el resultado real de las tools y redacta la
   respuesta final, para que el modelo no invente ni mienta.

El modelo se conecta a una API compatible OpenAI (Groq u otra) mediante
variables de entorno. Sin `REPL_OPERADOR_API_KEY` y `REPL_OPERADOR_MODEL` el
REPL no arranca: el operador es siempre IA.

Referencia de comportamiento: pi (harness mínimo, herramientas declaradas,
observabilidad). No es dependencia ni fork. De pi se toman las tools base
`read`, `write`, `edit`, `bash`; `search` local completa el CRUD básico.

## 2. Principios

- **Mínimo:** cinco herramientas fijas, prompt corto, sin caché, sin estado
  Python entre turnos.
- **Registro como fuente de verdad:** lo que no está registrado no existe para
  Yoke; el selector solo puede elegir manifiestos registrados.
- **Yoke resuelve, el selector declara:** separar, validar, ejecutar, aprobar y
  humanizar lo decide el programa, no el modelo.
- **Dos pasadas:** el selector no ejecuta ni redacta; el humanizador no elige
  herramientas ni inventa datos.
- **Humano en la puerta:** en manual toda propuesta de tool se pausa, se lee y
  se aprueba en cada ejecución; en automático corre sin pausa solo lo
  preaprobado.
- **Trazable:** todo queda en un log de eventos JSON.

## 3. Herramientas

Las cinco están siempre disponibles; no hay filtro por etapa.

| Herramienta | Riesgo | Qué hace |
|---|---|---|
| `read` | lectura | Lee un archivo de texto con offset y límite de líneas |
| `write` | escritura | Crea o sobrescribe un archivo; crea directorios padres |
| `edit` | escritura | Reemplaza una única aparición exacta de texto |
| `bash` | ejecución | Corre un comando de shell en el cwd con timeout de 60 s |
| `search` | lectura | Busca texto en un archivo o directorio; solo scope local, sin red |

Quedan fuera de esta versión `list`, `python`, `fetch`, `git`, `pip` y
`search` web.

**Manifiesto mínimo:** `{nombre, descripción, esquema de argumentos, riesgo,
etiquetas, tipo}`.

**Descubridor.** `Registry.discover` busca por nombre, descripción y etiquetas.
`/discover` lo expone como comando de control; no ejecuta nada. Lo que no está
registrado responde `Herramienta inexistente`.

## 4. Flujo de Yoke

```
Usuario → Yoke (selector) → plan de hasta 3 peticiones
                              │
                              ├─ tool → puerta humana → ejecutor → resultado real
                              ├─ chat → sin tool
                              └─ unsupported → sin tool
                              │
                              ▼
                    Yoke (humanizador) → respuesta final
```

1. El usuario escribe una petición; Yoke la agrega a la sesión.
2. Yoke llama al modelo como **selector** con el system prompt, el catálogo de
   las cinco tools y el historial. El selector responde un JSON con una lista
   `requests` de 1 a 3 entradas en orden de escritura.
3. Cada entrada tiene `text` y `kind`:
   - `tool`: tool registrada y `arguments` según su esquema.
   - `chat`: conversar sin herramienta.
   - `unsupported`: ninguna tool registrada puede cumplirla.
4. Yoke ejecuta las entradas en orden (hilo de ejecución secuencial, como
   sentencias de un script). Cada tool pasa por la puerta y el ejecutor; las
   de chat no ejecutan nada; las `unsupported` no ejecutan nada.
5. Yoke llama al mismo modelo como **humanizador** con la petición original y
   los resultados reales de cada entrada. El humanizador redacta una sola
   respuesta, sin inventar; las `unsupported` se responden con
   `No se pudo manejar la petición: <text>`.
6. Excepción: si el plan tiene una sola entrada `unsupported`, Yoke responde
   directo con `No se pudo manejar la petición: <text>` y no llama al
   humanizador.
7. Si una tool falla, se rechaza o devuelve error, el resultado vuelve al
   humanizador tal cual para que lo informe.

**Ejemplos.**

- `dime el clima en mi ciudad` → el selector no encuentra tool de clima →
  `unsupported` → Yoke responde `No se pudo manejar la petición: dime el clima
  en mi ciudad`.
- `hablemos sobre algo` → `chat` → Yoke pasa el mensaje al humanizador con el
  system prompt adaptado a chat.
- `leé a.txt y buscá mundo` → dos entradas `tool` en orden → se ejecutan
  `read` y después `search` → un solo humanizador con ambos resultados.

**Límite de concatenación:** máximo 3 peticiones por mensaje y un solo nivel
(sin anidar ni dividir una entrada en otras). Si el plan trae más de 3, Yoke
rechaza el plan sin ejecutar nada. Ampliar el límite o los niveles queda para
después.

## 5. Permisos y política

- **Manual:** cada propuesta de tool de la IA se pausa; se muestra acción,
  argumentos, cwd, timeout, explicación y riesgo; se aprueba o rechaza en cada
  ejecución. Nada corre sin pausa.
- **Automático:** corre sin pausa solo lo preaprobado. Por defecto están
  preaprobadas las de solo lectura: `read` y `search`. `write`, `edit` y
  `bash` pausan igual que en manual salvo preaprobación explícita.
- La preaprobación configurable por herramienta, tarea o sesión queda como
  pendiente; hoy es el conjunto fijo `{read, search}` y se puede cambiar el
  modo en caliente con `/mode` sin perder la sesión.
- **Rechazo:** no se ejecuta nada y el rechazo vuelve al humanizador como
  resultado (`Rechazado por el humano.`).
- La persona no opera herramientas por comando directo: solo escribe peticiones
  en lenguaje natural y usa comandos de control (`/help`, `/tools`,
  `/discover`, `/mode`, `/session`, `/quit`).
- El riesgo es dato del manifiesto; el modo es política de aprobación.
- El registro no es frontera de seguridad; la puerta humana sí.

## 6. Sesión

Archivo JSON con log de eventos y mensajes. Eventos: `user_message`,
`selector_response`, `plan`, `proposal`, `approval`, `rejection`, `execution`,
`result`, `error`, `discovery`, `humanizer_message`, `assistant_message`,
`mode_change`. Sirve para auditar, reanudar y exportar. Sin claves de API. Sin
caché de ayuda.

Las sesiones viven en `~/.local/share/repl-operador/sessions/` o bajo
`XDG_DATA_HOME` si está definido.

## 7. Arquitectura y contratos

Arquitectura hexagonal con microkernel de herramientas:

- **Núcleo:** Yoke (`loop.py`), registro (`registry.py`), puerta (`gate.py`),
  sesión (`session.py`).
- **Adaptadores:** terminal (`cli.py`), modelo (`operators.py`), tools
  (`tools.py`), almacenamiento JSON.
- **Contratos ejecutables:**
  1. `ToolManifest`: nombre, descripción, esquema de argumentos, riesgo,
     etiquetas, tipo.
  2. `Event`: tipo, turno, timestamp y payload; el log es la sesión.
  3. `Proposal/Approval`: herramienta, argumentos, cwd, timeout, explicación,
     riesgo, decisión y quién decide.
  4. `Policy`: modo (`manual`/`automatic`), preaprobados por defecto
     (`read`, `search`) y overrides por tarea o sesión (pendiente).

La resolución la hace el programa; el selector solo declara el plan y el
humanizador solo redacta sobre resultados reales.

## 8. ERD

```mermaid
erDiagram
    SESSION ||--o{ EVENT : registra
    SESSION ||--|| POLICY : aplica
    SESSION }o--|| MODEL_ADAPTER : usa
    EVENT ||--o| PROPOSAL : genera
    EVENT ||--o| EXECUTION : dispara
    PROPOSAL }o--|| TOOL_MANIFEST : declara
    PROPOSAL }o--|| POLICY : evalua
    EXECUTION }o--|| TOOL_MANIFEST : ejecuta

    SESSION {
        string id
        string cwd
        string mode
        string model
        int turn
    }
    EVENT {
        string id
        string type
        int turn
        datetime ts
    }
    TOOL_MANIFEST {
        string name
        string description
        string risk
        json parameters
    }
    PROPOSAL {
        string tool
        json arguments
        string explanation
    }
    EXECUTION {
        string status
        string output
    }
    POLICY {
        string default_mode
        string preapproved
    }
```

## 9. Decisiones y pendientes

- `search` web, `fetch`, `git`, `pip` y `python` separado: fuera de esta
  versión; la búsqueda es local y `bash` cubre ejecución.
- Preaprobación configurable por herramienta, tarea o sesión: pendiente.
- Ampliar concatenación más allá de 3 peticiones o a más niveles: pendiente.
- Dónde viven configuración y logs: por definir; sesiones ya definidas en §6.
- Conexión (`yoke connect`): idea futura para persistir proveedor, modelo y
  clave; hoy se usan `REPL_OPERADOR_API_KEY`, `REPL_OPERADOR_MODEL`,
  `REPL_OPERADOR_BASE_URL`, `REPL_OPERADOR_TIMEOUT` (segundos por llamada,
  default 60) y `REPL_OPERADOR_REASONING_EFFORT` (opcional; si está definida se
  envía en el payload, por ejemplo `low` para `gpt-oss-20b` en Groq). Groq
  (`https://api.groq.com/openai/v1`) probado con `openai/gpt-oss-20b`; Gemini
  expone endpoint compatible OpenAI, pendiente de probar con clave.

## 10. Método y nombres

**Método:** contract-first + ATDD/SBE; EDD para lo que depende del modelo.
Cada contrato tiene tests ejecutables; el flujo se prueba con un cliente de
modelo falso (selector y humanizador guionados) y la puerta con `ScriptedGate`.

**Nombres:** Yoke es el orquestador; selector y humanizador son los dos roles
del modelo. "REPL" es la interfaz; "harness" es el sistema que envuelve al
modelo y controla el loop.

## 11. Fuera de alcance

Subagentes, MCP, bash en segundo plano, plan mode, herramienta de to-dos,
caché de ayuda, estado Python entre turnos, multiusuario, administración web,
`git push` sin aprobación humana y operador persona.
