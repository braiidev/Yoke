# AGENTS — Yoke

Capa 1 del manual. Precedencia: seguridad y permisos > verificación > método >
formato > estilo.

## Qué es
Agent harness de terminal en Python: REPL con operador IA (Yoke: selector +
humanizador), registro declarativo de herramientas, descubridor y puerta
humana. Diseño, método y arquitectura: `DISCOVERY.md`. Cola y estado:
`TODO.md`.

## Dónde
| Qué | Ruta |
|---|---|
| Código | `~/Dev/Yoke` |
| Binario | `yoke` (`yoke = "yoke.cli:main"`) |
| Sesiones | `~/.local/share/yoke/sessions/` |
| Configuración | `~/.local/share/yoke/yoke.db` (sqlite) |
| Logs y estado | `~/.local/share/yoke/yoke.db` (tabla `execution_log`) |

## Con qué
Python 3.14, solo biblioteca estándar.

## Git
- Rama `main`.
- Mensaje: `v0.N tipo: <tarea> - <detalle>`.
- Una tarea = un commit; el tag se crea al cerrar con VERDE.
- Nunca `git push` sin permiso.
