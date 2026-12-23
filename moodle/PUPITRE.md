# Lo que el plugin de entrega le pide a Pupitre

`assignsubmission_pupitre` habla con Pupitre de servidor a servidor. Moodle llama siempre y Pupitre nunca llama a Moodle, así que no hay ninguna puerta nueva en el aula. Este documento es el trato entre los dos lados; `pruebas/doble.py` lo cumple entero, sin máquinas de verdad.

Quién hace cada cosa:

| Pieza | Dónde |
|---|---|
| Lado de Moodle | `plugins/assignsubmission_pupitre` |
| Conexión, firmas, cuentas y las ocho operaciones | `vdi/moodle_plugin.py`, dentro de la parte «moodle» |
| Guardar, abrir y borrar máquinas | `vdi/partes/entregas.py`, que usa la anterior |
| Notas de prácticas | Parte «moodle», `publicar_nota`, por LTI. Este plugin ni manda ni recibe notas |

Las notas no pasan por aquí. Quien corrige una entrega de este plugin pone la nota en la propia Tarea de Moodle. Las prácticas que se corrigen solas llegan a Moodle por LTI, y solo cuando su docente las ha aprobado y publicado.

## Peticiones

Todas son `POST /api/moodle/v1/<operación>` con un objeto JSON y responden otro.

| Operación | Recibe | Responde |
|---|---|---|
| `estado` | `{}` | `{nombre, categoria, version}` |
| `plantillas` | `{}` | `{plantillas: [{id, nombre}]}` |
| `escritorios` | `{persona, plantilla}` | `{escritorios: [{id, nombre, encendido, bytes, pega, aviso}]}` |
| `preparar` | `{persona, plantilla}` | `{}`. Le crea un escritorio si no tiene |
| `entrada` | `{persona, escritorio}` | `{pase}` |
| `entrada` | `{persona, peticion, rotulo}` | `{pase}`, a una copia de usar y tirar de lo entregado |
| `entregar` | `{peticion, persona, escritorio, titulo, solicitada, tarea, intento}` | Recibo |
| `entrega` | `{peticion}` | Recibo, o 404 si no la conoce |
| `soltar` | `{peticiones: [...]}` | `{}`. Ya no hacen falta: se borran, y si alguna se estaba guardando, se deja |

- `persona` es `{id, rol, nombre?}`. `id` es el número de usuario de Moodle, el mismo `sub` de LTI. `rol` es `alumno` o `docente`, nunca otro. `nombre` solo va si administración lo permite. El correo no va nunca.
- `plantilla` vacía significa cualquiera de sus escritorios.
- `pega` es el motivo por el que ese escritorio no se puede entregar; `aviso`, algo que conviene saber antes.
- `peticion` es un UUID que pone Moodle. Repetir `entregar` con el mismo no guarda otra máquina: devuelve cómo va.
- `tarea` e `intento` dicen qué sitio ocupa la máquina. Una nueva de la misma persona, tarea e intento sustituye a la anterior, y solo cuando ya está guardada. Otro intento no sustituye a nada.
- `solicitada` es la hora en que se entregó en Moodle. El plazo, las prórrogas y los reenvíos los lleva Moodle: Pupitre no vuelve a juzgarlos.
- `rotulo` es el nombre que se enseña en la copia. Con calificación anónima dice «Participante 12»: Pupitre **no** debe poner el nombre de la persona.
- `pase` tiene de 32 a 128 caracteres `[A-Za-z0-9_-]`, sirve una vez y caduca en un par de minutos. El navegador va a `<dirección pública>/moodle/entrar?pase=…`.

Recibo: `{estado, congelada, bytes, huella, se_borra, motivo}`.

- `estado`: `guardando`, `guardada`, `fallo` (con `motivo`, que lee el alumnado) o `borrada`.
- `congelada` y `se_borra`: segundos desde 1970. `se_borra` puede faltar.
- `huella`: SHA-256 en 64 cifras hexadecimales. Sin ella Moodle no da la entrega por guardada.

Errores: `{"error": "texto para la persona"}`.

- 4xx y 507 (disco lleno): definitivo. Se enseña el motivo y se puede reintentar a mano.
- Otros 5xx, sin firma o sin respuesta: Moodle insiste cada minuto durante un día, con el mismo `peticion`.

## Firma

Cabeceras de la petición: `X-Pupitre-Conexion`, `X-Pupitre-Fecha` (segundos), `X-Pupitre-Unica` (32 hexadecimales al azar) y `X-Pupitre-Firma`. La respuesta trae la suya en `X-Pupitre-Firma`.

La firma es HMAC-SHA256 en hexadecimal, con el secreto como clave, de estas líneas unidas con `\n`:

    petición:   PUPITRE-MOODLE-1 | peticion | conexión | POST | ruta | fecha | única | sha256(cuerpo)
    respuesta:  PUPITRE-MOODLE-1 | respuesta | conexión | única | código HTTP | sha256(cuerpo)

Vale 60 segundos arriba o abajo y cada `Unica` sirve una sola vez. Una petición con mala firma recibe un 401 sin firmar que no dice qué ha fallado. Los relojes de los dos servidores tienen que ir en hora.

Para comprobar otra implementación, con secreto `secreto-de-ejemplo`, conexión `moodle-1` y única `000102030405060708090a0b0c0d0e0f`:

- Petición a `/api/moodle/v1/estado`, fecha `1800000000`, cuerpo `{}`: `b9cfd985864156edbcaaf2e6c51f4933dc8b3b65a54232cb907e736d212b1319`
- Respuesta 200, cuerpo `{"nombre":"Aula"}`: `4d9ae4778f24bd84a991e9989141bfa7971ea2a9491562c0c2d2f4d9680d67d2`

`pruebas/contrato.py` recorre todas las operaciones contra el doble o contra un Pupitre de pruebas.

## Límites que tiene que poner Pupitre

- Cada conexión pertenece a una categoría y no ve nada de fuera.
- Nunca crea ni usa una cuenta de gestión o administración, diga lo que diga la petición.
- Un docente de Moodle solo recibe por aquí copias de las entregas de su conexión. No gana por ello el resto de poderes docentes.
- `peticion` se busca siempre junto con la conexión: la de otra conexión responde 404.

## Lo que conviene vigilar

- **Rama.** El lado de Pupitre está en la rama `lti`. Sin ella, un Pupitre no responde a este plugin.
- **Dos relojes de borrado.** «Entregas» borra las máquinas a los 90 días si nadie cambia el ajuste, y Moodle enseña esa fecha en el recibo. Una reclamación de notas puede llegar después: el centro tiene que decidir cuánto guarda.
- **Cambios en el trato.** Se cambian a la vez este documento, `pruebas/doble.py` y `pruebas/contrato.py`, y se pasa el contrato contra los dos lados.
