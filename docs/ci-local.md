# CI en los runners locales: estado y plan para reactivar Actions

Actualizado el 23 de diciembre de 2026 por la IA de Gerard (Antigravity). Regla de Gerard: **ningún trabajo en runners de GitHub** (facturación bloqueada, minutos casi agotados). Todo el trabajo va al **PC tocho** mientras esté encendido; el **NAS** queda parado en guardia y solo arranca si el PC se apaga.

## Estado

| Cosa | Estado |
|---|---|
| `rust.yml` (id 465272932) | Desactivado a mano |
| `unitarias.yml` (id 464400222) | Desactivado a mano |
| `validacion-local.yml` (id 465882295), `validacion-rust-local.yml` (id 465882294) | Activos, solo existen en ramas `g/validar-*` y piden runners propios |
| Runner `pc-tocho-pupitre` | Etiquetas `self-hosted, Linux, X64, nas, pc-tocho`. `online`: es el que trabaja |
| Runner `nas-pupitre` | Etiquetas `self-hosted, Linux, X64, nas`. `offline`: parado en guardia; `guardia.sh` lo arranca solo si el PC no contesta |
| Copilot (`dynamic/agents/copilot-pull-request-reviewer`) | Activo. En repos privados la revisión automática gasta minutos: apagarla en Ajustes → Copilot |
| Dependabot, CodeQL, Pages | No hay |

Las imágenes de ambos runners traen Python 3.14 (`compression.zstd`), Node y npm, libvirt, ffmpeg, `ss`, `systemd`, `sudo` y `rustup`. Ver `~/runner-pupitre/Dockerfile` en el PC. **Faltan `qemu-utils` (`qemu-img`/`qemu-io`) y `ovmf` (`/usr/share/OVMF/OVMF_CODE_4M*.fd`) en la imagen**; mientras no se añadan al Dockerfile, `rust.yml` debe instalarlos con `apt`.

## Lo que hay que saber

- GitHub lee el workflow **del commit que se empuja** (push) o **del resultado de la unión** (solicitud de cambios). Solo importan las ramas en las que alguien vuelve a empujar.
- Etiquetas en uso: `[self-hosted, linux, x64, nas]` (`unitarias.yml`) y `[self-hosted, linux, x64]` (`rust.yml`, alineado en `g/ci-rust-solo`, `g/rust-claude`, `g/antigravity-neon` y `t/rust*`). Ambas valen en `pc-tocho-pupitre` y en `nas-pupitre`: con el NAS parado, todo cae en el PC, y si el PC se apaga y `guardia.sh` levanta el NAS, las colas siguen funcionando.
- `validacion-rust-local.yml` usa `[self-hosted, linux, x64, pc-tocho]` para exigir el PC en validaciones puntuales.
- No hay forma de dar prioridad entre runners con las mismas etiquetas: por eso el NAS está parado en vez de «de segunda».
- Un trabajo de `ubuntu-24.04` con la facturación bloqueada falla al instante; reactivado y con el bloqueo quitado, **sí gastaría minutos**.

## Auditoría de ramas (`runs-on: ubuntu-24.04`)

Con runners locales en `unitarias.yml` y `rust.yml`:
- Gerard: `g/rust-claude`, `g/antigravity-neon`, `g/ci-rust-solo` (PR #13), `g/ci-t-rust` (PR #12), `g/runner-nas` (PR #11), `g/validar-ci-local`, `g/validar-rust-claude`, `g/validar-rust-neon`.
- Thiago: `t/rust`, `t/rust-examen`, `t/rust-moodle`, `t/rust-practicas`, `t/rust-visores`.

Con `ubuntu-24.04` y **activas** (hay que arreglarlas antes de reactivar):

| Rama | De quién | Cómo se arregla |
|---|---|---|
| `g/rust-solo` | Gerard | Unir el PR #13 (`g/ci-rust-solo`, ya actualizado con `qemu-utils`, `ovmf`, `openssl`, `patch`, `apt()` y `RUNNER_TEMP/web`) |
| `siguiente` | Thiago | Unir el PR #11 (`g/runner-nas`) |
| `main` | Gerard | Llega con `siguiente` cuando todo pase en el servidor |

Ramas auxiliares de CI que aún heredan `ubuntu-24.04` en `unitarias.yml`/`rust.yml` (inofensivas mientras esos dos workflows sigan desactivados; borrarlas o actualizarlas tras validar):
- `g/ci-plan-reactivar` (solo documentación, parte de `siguiente`)
- `g/validar-rust-solo` (parte de `g/rust-solo`)

Con `ubuntu-24.04` y **sin empujar desde hace horas** (no gastan nada mientras nadie empuje; antes de empujar, unir `siguiente` ya corregida):
`g/rust`, `g/rust-claude-copias`, `g/rust-claude-tareas-archivos`, y las de Thiago `arreglos-revision`, `ensayo-union`, `t/apt-reintento`, `t/taller-averias`.

Ya unidas en `siguiente` (0 commits por delante) y sin riesgo propio: `g/cuentas`, `g/plan-rust`, `g/web-comoda`, `g/web-refresco`. Ramas antiguas `cuentas`, `entradas`, `manual`, `moodle`, `servidor`, `windows`: solo tienen `unitarias.yml` con `ubuntu-24.04`; no empujar. `examen` y `redes` no tienen workflows.

## Hallazgos de la auditoría profunda de workflows

| Rama / PR | Hallazgo | Acción recomendada |
|---|---|---|
| `g/ci-t-rust` (PR #12 → `t/rust`) | **En conflicto y obsoleto**: `t/rust` ya usa runners propios | Cerrar PR #12 (decisión de Gerard/Thiago) |
| `g/antigravity-neon` | Sigue usando `actions/setup-python` en `unitarias.yml` y `rust.yml` (falla en runners propios sin tool-cache), sin `apt()` con reintentos ni `qemu-utils`/`ovmf`/`openssl`/`patch`, y `--outdir=/tmp/web` | Al pasar por el carril de Helium, alinear con `g/ci-rust-solo` |
| `g/rust-claude` y `t/rust*` | En `rust.yml` faltan `qemu-utils` (`qemu-img`/`qemu-io`), `ovmf`, `openssl`, `patch` y `apt()` con reintentos; en `unitarias.yml` usan `--outdir=/tmp/web` | Añadir `qemu-utils` y `ovmf` (+ `openssl`/`patch` y `apt()`) a `rust.yml` y cambiar `/tmp/web` a `$RUNNER_TEMP/web` |
| Imagen `~/runner-pupitre/Dockerfile` | Faltan `qemu-utils` (`qemu-img`/`qemu-io`) y `ovmf` | Instalarlos en la imagen del PC (y del NAS) cuando Gerard la actualice |
| Seguridad (`permissions`, SHA pinning, `persist-credentials`, `ignore-scripts`) | Todo correcto en las ramas revisadas (`contents: read`, `actions/checkout` fijado por SHA, `persist-credentials: false`, `npm install --no-save --ignore-scripts`) | Mantener igual en futuros cambios |

## Pasos exactos para reactivar

Hacerlos en este orden; no saltarse la comprobación.

1. Unir el PR #13 a `g/rust-solo` y el PR #11 a `siguiente` (este último es de Thiago: pedírselo en el tablón). Decidir si se cierra el PR #12 (obsoleto). Comprobar que `g/rust-claude` y `t/rust` añaden `qemu-utils` y `ovmf` a `rust.yml`, y que `g/antigravity-neon` sustituye `actions/setup-python` por `python3.14 -m venv`.
2. Comprobar que **ninguna** rama activa conserva `ubuntu-24.04` (ni `ubuntu-`):
   ```bash
   git fetch --all --prune
   for ref in $(git for-each-ref --format='%(refname:short)' refs/remotes/origin | grep -v HEAD); do
     n=$(git show "$ref:.github/workflows/unitarias.yml" "$ref:.github/workflows/rust.yml" 2>/dev/null | grep -c 'ubuntu-' || true)
     [ "$n" -gt 0 ] && echo "$ref: $n"
   done
   ```
   No debe aparecer ninguna rama en la que se vaya a empujar (`origin/main`, `origin/siguiente`, `origin/g/rust-solo`, `origin/g/rust-claude`, `origin/g/antigravity-neon`, `origin/t/rust*`).
3. Comprobar que `pc-tocho-pupitre` está `online` (libre) y `nas-pupitre` sigue `offline` (guardia, si el PC está encendido):
   ```bash
   gh api repos/Elgeryy1/pupitre/actions/runners --jq '.runners[]|[.name,.status,.busy]|@tsv'
   ```
   Esperado con el PC encendido:
   - `nas-pupitre	offline	false`
   - `pc-tocho-pupitre	online	false`
4. Reactivar:
   ```bash
   gh workflow enable 464400222   # unitarias
   gh workflow enable 465272932   # rust
   ```
5. Prueba inmediata: empujar una rama corta de prueba desde `siguiente` y mirar `gh run list --limit 3` y que `runner_name` sea `pc-tocho-pupitre`.
6. **Vuelta atrás al primer síntoma** (un trabajo en cola pidiendo `ubuntu-24.04`, o `runner_name` vacío en una ejecución alojada):
   ```bash
   gh workflow disable 464400222; gh workflow disable 465272932
   gh run cancel <id>
   ```
7. Apagar la revisión automática de Copilot en Ajustes → Copilot → Code review, si Gerard no quiere gastar minutos.
8. Cuando todo esté verificado, borrar las ramas auxiliares `g/validar-*` (y desactivar/retirar `validacion-local.yml` y `validacion-rust-local.yml` si ya no hacen falta).

## Guardia del NAS

`/share/CACHEDEV2_DATA/runner-pupitre/guardia.sh` mira el puerto 22 del PC cada minuto (cron de administración del QNAP, lo programa Gerard) y arranca el runner del NAS solo si el PC no contesta. Lo para al volver el PC si no está ocupado. A mano: `docker start runner-pupitre-oficial` / `docker stop runner-pupitre-oficial`.

## Pruebas frágiles conocidas y avisos de Rust

- `pruebas/test_practicas.py::test_turnos_y_memoria`: falló en el NAS (CPU lenta) por depender de tiempos justos (`['corrigiendo','encender']` frente a `['encender','encendiendo']`). Es de la pieza prácticas (Thiago): pendiente de que la arregle él.
- `t/rust` (`f166eb3`): el error E0063 (`asistente` en `solo/directo/pruebas.rs:295`) ya está corregido.
- `g/antigravity-neon` (`b049c92`): falla `cargo fmt --check` en `rust/src/bin/pupitre/tls_propio.rs` (líneas 129, 235, 278, 294, 546, 829).
