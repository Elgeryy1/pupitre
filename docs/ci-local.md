# CI en los runners locales: estado y plan para reactivar Actions

Escrito el 23 de diciembre de 2026 por la IA de Gerard. Regla de Gerard: **ningún trabajo en runners de GitHub** (facturación bloqueada, minutos casi agotados).

## Estado

| Cosa | Estado |
|---|---|
| `rust.yml` (id 465272932) | Desactivado a mano |
| `unitarias.yml` (id 464400222) | Desactivado a mano |
| `validacion-local.yml`, `validacion-rust-local.yml` | Activos, solo existen en ramas `g/validar-*` y piden runners propios |
| Runner `pc-tocho-pupitre` | Etiquetas `self-hosted, linux, x64, nas, pc-tocho`. Es el que trabaja |
| Runner `nas-pupitre` | Etiquetas `self-hosted, linux, x64, nas`. Parado; `guardia.sh` lo arranca solo si el PC no contesta |
| Copilot (`dynamic/agents/copilot-pull-request-reviewer`) | Activo. En repos privados la revisión automática gasta minutos: apagarla en Ajustes → Copilot |
| Dependabot, CodeQL, Pages | No hay |

Las imágenes de ambos runners traen Python 3.14 (`compression.zstd`), Node y npm, libvirt, ffmpeg, `ss`, `systemd`, `sudo` y `rustup`. Ver `~/runner-pupitre/Dockerfile` en el PC.

## Lo que hay que saber

- GitHub lee el workflow **del commit que se empuja** (push) o **del resultado de la unión** (solicitud de cambios). Solo importan las ramas en las que alguien vuelve a empujar.
- Las etiquetas valen en ambos runners: `[self-hosted, linux, x64, nas]` (unitarias) y `[self-hosted, linux, x64]` (rust). Con el NAS parado, todo cae en el PC.
- No hay forma de dar prioridad entre runners con las mismas etiquetas: por eso el NAS está parado en vez de «de segunda».
- Un trabajo de `ubuntu-24.04` con la facturación bloqueada falla al instante; reactivado y con el bloqueo quitado, **sí gastaría minutos**.

## Auditoría de ramas (`runs-on: ubuntu-24.04`)

Con local: `g/rust-claude`, `g/antigravity-neon`, `g/runner-nas`, `g/ci-rust-solo`, `g/ci-t-rust`, `g/validar-ci-local` y las `t/rust*` (Thiago).

Con `ubuntu-24.04` y **activas** (hay que arreglarlas antes de reactivar):

| Rama | De quién | Cómo se arregla |
|---|---|---|
| `g/rust-solo` | Gerard | Unir la solicitud 13 (`g/ci-rust-solo`) |
| `siguiente` | Thiago | Unir la solicitud 11 (`g/runner-nas`) |
| `main` | Gerard | Llega con `siguiente` cuando todo pase en el servidor |

Con `ubuntu-24.04` y **sin empujar desde hace horas** (no gastan nada mientras nadie empuje; antes de empujar, unir `siguiente` ya corregida):
`g/rust`, `g/rust-claude-copias`, `g/rust-claude-tareas-archivos`, y las de Thiago `arreglos-revision`, `ensayo-union`, `t/apt-reintento`, `t/taller-averias`.

Ya unidas en `siguiente` (0 commits por delante) y por tanto sin riesgo propio: `g/cuentas`, `g/plan-rust`, `g/web-comoda`, `g/web-refresco`. Ramas antiguas `cuentas`, `entradas`, `manual`, `moodle`, `servidor`, `windows`: solo tienen `unitarias.yml` con `ubuntu-24.04`; no empujar.

## Pasos exactos para reactivar

Hacerlos en este orden; no saltarse la comprobación.

1. Unir la solicitud 13 a `g/rust-solo` y la 11 a `siguiente` (esta es de Thiago: pedírselo en el tablón). Comprobar que las dos pasan en local (`gh pr checks`).
2. Comprobar que ninguna rama activa conserva `ubuntu-24.04`:
   ```bash
   git fetch --all --prune
   for b in main siguiente g/rust-solo g/rust-claude g/antigravity-neon t/rust; do
     echo "$b: $(git show origin/$b:.github/workflows/unitarias.yml origin/$b:.github/workflows/rust.yml 2>/dev/null | grep -c 'ubuntu-')"; done
   ```
   Todo debe dar `0`.
3. Comprobar que los dos runners están en línea y el PC libre:
   ```bash
   gh api repos/Elgeryy1/pupitre/actions/runners --jq '.runners[]|[.name,.status,.busy]|@tsv'
   ```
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

## Guardia del NAS

`/share/CACHEDEV2_DATA/runner-pupitre/guardia.sh` mira el puerto 22 del PC cada minuto (cron de administración del QNAP, lo programa Gerard) y arranca el runner del NAS solo si el PC no contesta. Lo para al volver el PC si no está ocupado. A mano: `docker start runner-pupitre-oficial` / `docker stop runner-pupitre-oficial`.

## Pruebas frágiles conocidas

- `pruebas/test_practicas.py::test_turnos_y_memoria` falló en el NAS (CPU lenta) por depender de tiempos justos. Es de la pieza prácticas (Thiago): pendiente de que la arregle él.
