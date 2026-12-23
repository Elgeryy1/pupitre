# El programa del asistente, en Rust

`pupitre-mcp` hace lo mismo que `asistente/pupitre_mcp.py`: corre en el equipo del docente, habla MCP por la entrada y la salida y usa su clave de API. El portal sigue ofreciendo la versión de Python.

```bash
cargo build --release          # el programa queda en target/release/pupitre-mcp
target/release/pupitre-mcp --comprobar
```

Variables: `PUPITRE_URL`, `PUPITRE_CLAVE` y, con autoridad propia, `PUPITRE_CA`.

Prueba frente a Python, con un portal de mentira: `python paridad.py target/debug/pupitre-mcp`, con un Python que tenga `mcp==2.4.0`.

## En qué se diferencia

- Los argumentos mal puestos se explican en español, no con el texto de Pydantic.
- Sin cifrar solo vale bucle local, redes privadas, enlace local y `100.64.0.0/10`. Python admite además otros rangos reservados.
- No habla la versión de MCP sin saludo (`2026-07-28`): un cliente que la pruebe cae a la de siempre.

Falta compilarlo y probarlo en Windows.
