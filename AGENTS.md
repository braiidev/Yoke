# AGENTS — Yoke

Capa 1 del manual. Precedencia: seguridad y permisos > verificación > método >
formato > estilo.

## Qué es
Agent harness de terminal en Python: REPL con operador IA stateless (Yoke:
selector + humanizador), catálogo declarativo de herramientas en sqlite,
descubridor y puerta humana gobernada por `risk`. Diseño, método y arquitectura:
`DISCOVERY.md` (Estructura v2). Cola y estado: `TODO.md`.

## Dónde
| Qué | Ruta |
|---|---|
| Código | `~/Dev/Yoke` |
| Binario | `yoke` (`yoke = "yoke.cli:main"`) |
| Sesiones | `~/.local/share/yoke/sessions/` (o `$XDG_DATA_HOME/yoke/sessions/`) |
| Configuración y proveedores | `~/.local/share/yoke/yoke.db` (sqlite: `config`, `providers`) |
| Catálogo de tools | `~/.local/share/yoke/yoke.db` (tabla `tools`) |
| Logs y estado | `~/.local/share/yoke/yoke.db` (tabla `execution_log`) y sesión JSON |

## Con qué
Python 3.14, solo biblioteca estándar. Tests: `python3 -m unittest discover -s tests -b`.

## Git
- Rama `main`.
- Mensaje: `v0.N tipo: <tarea> - <detalle>`.
- Una tarea = un commit; el tag se crea al cerrar con VERDE.
- Nunca `git push` sin permiso.
