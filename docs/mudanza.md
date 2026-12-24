# Traer un centro desde otro portal

Pupitre lee una carpeta con un formato propio. Si el otro portal también es Pupitre, la saca él mismo; para otros
productos hace falta un programa aparte que escriba ese formato.

## Sacarla de otro Pupitre

En el servidor de origen, con la cuenta del portal y sitio para todas las plantillas (dos veces la mayor de más):

```sh
VDI_DATOS=~/vdi/datos PUPITRE_LIBVIRT=qemu:///system pupitre centro sacar /ruta/vacia "nombre del centro"
```

- El portal de Rust tiene que estar parado; el de Python puede seguir. De la base y de los discos solo se lee. Hace falta `qemu-img`.
- Cada plantilla sale en un solo disco, sin base. El nombre del final es el `origen`: si se saca otra vez, usa el mismo.
- No salen las cuentas desactivadas, las plantillas desactivadas, los grupos secundarios ni las variables UEFI (lo dice al acabar),
  ni las redes personales, las prácticas, los medios o los escritorios. La plantilla de fábrica solo si la usa un despliegue.

## Cómo se hace

1. Copia la carpeta en el servidor, en `mudanza` dentro de la carpeta de datos. Para usar otro sitio (un disco grande, por
   ejemplo), arranca el portal con `VDI_MUDANZA=/ruta/absoluta`. El sitio no se puede elegir desde la web.
   El usuario del portal tiene que poder leerla.
2. En «Personas», administración pulsa «Traer un centro» y después «Ensayar». El ensayo no toca nada: dice qué se creará,
   qué ya está, qué choca, qué no viene y por qué, y cuánto ocupan los discos.
3. Si una cuenta choca por usuario o correo, se elige: no traerla (lo normal), crearla con otro usuario o emparejarla con la
   que ya hay. Nunca se une por parecerse el nombre, y en una cuenta emparejada no se cambia nada.
4. Se puede traer todo o solo unos grupos o docentes. La mudanza sigue en el servidor aunque se cierre la ventana, se puede
   pausar y continuar, y repetirla no duplica nada.
5. «Deshacer lo traído» quita lo que nadie haya usado.
6. **Borra la carpeta al terminar**: tiene datos personales. Pupitre no la borra. No entra en las copias de seguridad si está
   en su sitio por defecto.

## Qué no viene

- **Contraseñas.** Con un acceso del centro elegido (y `externo` en cada persona), la cuenta queda enlazada a él. Si no, queda
  sin contraseña: en «Personas» se eligen las cuentas y «Contraseñas nuevas» da las temporales. No se manda ningún correo.
- **Escritorios del alumnado.** Solo plantillas y despliegues, que llegan sin repartir: cada docente reparte el suyo.
- **Administradores.** Quien lo era entra como docente.
- Las plantillas de Pupitre no guardan memoria, procesadores ni redes: eso va en cada escritorio de los despliegues.

## La carpeta

`mudanza.json` y, a su lado (sin subcarpetas ni enlaces), los discos en qcow2, completos: sin disco base, sin archivo de datos
aparte y sin cifrar. De cada disco se dice su tamaño en bytes y su SHA-256.

```json
{
  "version": 1,
  "origen": "instituto-2026",
  "categorias": [{"id": "c1", "nombre": "Informática"}],
  "grupos": [{"id": "g1", "nombre": "SMX1", "categoria": "c1", "docentes": ["p1"]}],
  "personas": [
    {"id": "p1", "usuario": "marta", "nombre": "Marta Soler", "correo": "marta@ejemplo.test", "rol": "docente", "categoria": "c1"},
    {"id": "p2", "usuario": "ana.perez", "nombre": "Ana Pérez", "rol": "alumno", "grupo": "g1", "externo": "abc-123"}
  ],
  "plantillas": [{
    "id": "t1", "nombre": "Debian de redes", "detalle": "", "dueno": "p1", "ram": 2048, "cpu": 2,
    "so": "linux", "uefi": "no_se", "redes": ["internet"],
    "compartida": [{"con": "grupo", "valor": "g1"}],
    "disco": {"archivo": "t1.qcow2", "bytes": 1234567, "sha256": "…64 cifras…"}
  }],
  "redes": [{"id": "r1", "nombre": "Prácticas", "grupo": "g1", "dueno": "p1", "rango": "192.168.50.0/24"}],
  "despliegues": [{
    "id": "d1", "nombre": "Redes SMX1", "dueno": "p1", "para": [{"con": "grupo", "valor": "g1"}],
    "escritorios": [{"nombre": "Equipo", "plantilla": "t1", "ram": 2048, "cpu": 2, "red": "internet"}]
  }]
}
```

- `origen` identifica de dónde viene. Con el mismo `origen` e `id`, algo no se trae dos veces.
- `rol`: `alumno`, `docente`, `gestor` o `admin`. `usuario`: de 2 a 32 letras sin tilde, números, punto y guiones.
- `so`: `linux`, `win10`, `win11`, `winserver` o vacío. `uefi`: `si`, `no` o `no_se` (queda con BIOS y sale a revisar).
- `compartida`: `con` es `todos`, `rol`, `categoria`, `grupo` o `persona`; `valor` es el `id` en este archivo (o el rol).
- Topes: 16 MB de JSON, 16 niveles, 20 000 personas, 2 000 grupos, 1 000 plantillas, redes o despliegues y 100 categorías.
  Cada despliegue lleva de 1 a 6 escritorios.
