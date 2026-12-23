# Carril CI y runners: estado al parar

23 de diciembre de 2026, Gerard con Claude. Trabajo parado en el Zephyrus; sigue en el NAS. Sin uniones ni solicitudes de cambios nuevas.

## Hecho

- Unitarias de Python de `g/rust-claude` y `g/antigravity-neon` en los runners propios: las dos pasan.
- Manual con teclado y zoom: arreglado en `g/manual-accesible`. Falta lector de pantalla real y `pruebas/real_manual.py`.
- Auditoría de runners y plan para reactivar Actions: [ci-local.md](ci-local.md). `rust.yml` y `unitarias.yml` siguen desactivados.

## Queda

| Qué | Dónde | Estado |
|---|---|---|
| Rust de `g/rust-claude` (`1910921`): fallan `conmutador_y_enchufes` y `motor_altas`; `visores_y_enlaces` es inestable | `g/diagnostico-rust` (solo trazas) | Sin causa. Revalidar con lo último de la rama |
| Rust de `g/antigravity-neon` (`783fa27`): `fmt`, 5 errores de `clippy` y `pedir_el_estado_conserva_la_clase_parada` | Carril neon | Revalidar en `g/validar-rust-neon` |
| Paridad de la capa HTTP | `g/auditoria-http` | A medias, sin hallazgos confirmados |
| Paridad de datos y recuperación | `g/auditoria-datos` | A medias, sin hallazgos confirmados |
| La web contra el portal Rust | `g/auditoria-navegador` | A medias, sin hallazgos confirmados |
| `qemu-utils` y `ovmf` en `rust.yml` y en la imagen del runner | `g/rust-claude`, imagen | Pendiente |
| `test_turnos_y_memoria` frágil | Carril de prácticas (Thiago) | Anotado |

## Decide Gerard

El contenedor del runner alcanza el propio PC y la red local, tiene `sudo` sin clave, no tiene límites de recursos y no es efímero. No publicar el repositorio con runners propios activos.
