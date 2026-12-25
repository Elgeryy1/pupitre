# Pupitre en Rust como servicio

**No lo uses todavía con un centro ni con máquinas de verdad**: el motor solo se ha probado con el controlador de pruebas de libvirt. Ver [el plan](../../docs/paso-a-rust.md).

`pupitre.service` es una unidad de usuario. Todavía no hay orden que la instale. Espera:

- `~/vdi/pupitre/`: los programas `pupitre` y `conmutador` (`cargo build --release`).
- `~/vdi/portal/web/` y `~/vdi/portal/ayuda/`: la web y el manual.
- `~/vdi/datos/`: los datos.
- `~/vdi/pupitre.conf`: por ejemplo `VDI_PUERTO=8088` y `VDI_PROXY=127.0.0.1`.

Rust solo escucha en la propia máquina: delante hace falta un proxy que ponga HTTPS, `X-Forwarded-For` y `X-Forwarded-Proto`. Declara su dirección en `VDI_PROXY`; si no, el portal ignora la que cuente.

Sin `PUPITRE_LIBVIRT` se niega a abrir los datos de una instalación (los que tienen `portal.conf` al lado) y sale con 78.

## Más de un disco para los escritorios

Sin nada más, todo va a `/var/lib/libvirt/images/vdi`. Para usar además otras carpetas, móntalas y dales un nombre en `~/vdi/pupitre.conf`:

```
VDI_ALMACENES="Grande=/srv/grande;Rápido=/srv/rapido"
```

Cada carpeta tiene que estar en un disco montado que no sea el del sistema ni el de otro almacén, ser del usuario del portal (poder escribir en ella) y colgar de carpetas que libvirt pueda atravesar. Al arrancar, el portal la comprueba, deja en ella `.pupitre-almacen` y crea `discos/`. Si un día no está montada, no escribe en su hueco y los escritorios que la usan dicen por qué no arrancan. Quitar una carpeta de la lista no mueve ni borra nada: antes, mueve sus discos a otro almacén desde la web (Almacenamiento).
