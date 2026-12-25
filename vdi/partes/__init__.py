"""Partes del portal. Cada una vive en su archivo y se engancha aquí; el núcleo no conoce sus detalles."""
import importlib, logging

log = logging.getLogger("vdi")
NOMBRES = ("personas", "acceso", "equipos", "almacenaje", "visores", "clase", "recursos", "moodle", "practicas", "asistente", "entregas", "examen", "entradas", "windows", "manual", "cuidado")


class Parte:
    """Todos los métodos son opcionales. Los que comprueban algo lanzan Problema para impedirlo."""
    esquema = ""            # CREATE TABLE IF NOT EXISTS …
    columnas = {}           # {"escritorios": {"disco_bus": "TEXT NOT NULL DEFAULT 'virtio'"}}: se añaden si faltan. (tipo, orden SQL) si las filas de antes no deben quedarse con el valor por defecto
    cada = 0                # segundos entre llamadas a tarea(); 0 = nunca

    def __init__(self, portal):
        self.p, self.s, self.a, self.m = portal, portal.s, portal.a, portal.m

    def rutas(self): return []                          # lista de web.get/post/…; envuelve cada función con web.solo(rol, f)
    def estado(self, persona, res): pass                # añade datos a GET /api/estado (se pide cada 1-3 s: que sea barato)
    def antes_de_crear(self, persona, tipo, datos): pass    # tipo: escritorio, plantilla, medio, despliegue, persona
    def antes_de_recibir(self, nuevo, es, propios): pass    # escritorios que ya existen y van a ser de «nuevo», todos o ninguno; propios: los que contarán como suyos y no como dados
    def al_crear(self, persona, e, datos): pass         # escritorio recién apuntado, antes de crear su disco. datos = petición completa
    async def traer_disco(self, e, nuevo): return False # True si esta parte ha puesto el disco «nuevo» de un escritorio que no sale de una plantilla. Tras una caída se repite entero
    def antes_de_editar(self, persona, e, cambios): pass    # escritorio con ram, cpu, red… distintos: cuotas
    def antes_de_encender(self, e): pass                # cuotas, reservas, mantenimiento
    def antes_de_ver(self, persona, e, visor): pass     # va a abrir la pantalla: navegador, programa o rdp
    def al_cambiar(self, e, antes): pass                # e["estado"] acaba de cambiar desde «antes»
    def al_borrar(self, e): pass                        # la fila todavía existe
    def al_restaurar(self, e): pass                     # ha vuelto a la plantilla (disco nuevo) y sigue parado
    def al_cambiar_dueno(self, e, nuevo): pass          # la fila aún dice el dueño de antes
    async def plantilla_guardada(self, e, t): pass      # disco ya copiado y máquina parada; t es la plantilla, aún sin publicar. También con cada versión
    def plantilla_copiada(self, t, nueva): pass         # «nueva» (número) comparte disco con t
    def plantilla_quitada(self, t): pass                # la fila todavía existe
    def al_presentar(self, persona, res): pass          # añade datos a GET /api/yo; persona puede ser None
    def al_entrar(self, r, persona, ficha): pass        # sesión recién abierta (persona = número, ficha = la de la galleta)
    def al_borrar_persona(self, p, heredero): pass      # la fila todavía existe; lo que deba seguir pasa a heredero (número o None)
    def al_cambiar_grupo(self, categoria, viejo, nuevo): pass   # nuevo = None si el grupo desaparece
    def al_cambiar_categoria(self, p, nueva): pass      # la persona p deja su categoría; dentro de una transacción
    def al_borrar_categoria(self, categoria): pass      # ya no queda nadie en ella; otra podría llamarse igual después
    async def identificar(self, usuario, clave): return None  # otra forma de comprobar usuario y contraseña: devuelve la persona
    def portador(self, ficha): return None              # persona de una clave de API, o None
    def al_pedir(self, r, persona): pass                # petición con una clave de API, antes de atenderla
    def concede(self, persona, e): return False         # ¿puede la clave limitada de esa persona tocar ahora el escritorio de otra?
    def bloqueo(self, persona): return None             # texto si ahora no puede usar el portal. Se mira en cada petición: barato
    def pendiente(self, persona): return None           # nombre de algo que debe hacer antes de seguir («condiciones»). Igual de barato
    def al_mudar(self, de, a): pass                     # todo lo de la persona «de» pasa a «a», dentro de una transacción. Nunca con qué se entra: el código lo puede haber pedido otra persona
    def al_unir(self, de, a): pass                      # tras al_mudar, si ha demostrado que las dos cuentas son suyas y tienen el mismo rol: pasa también con qué se entra
    def dominio(self, e, raiz): pass                    # retoca el XML de libvirt (ElementTree) antes de encender. Corre en otro hilo
    def ademas(self, persona): return None              # (condición SQL sobre «e», argumentos): escritorios que también alcanza, además de los de su gente
    def al_usar(self, persona, e, que): pass            # que: ver, abrir (la pantalla), enlace (con uno directo), seguir (ya dentro), cambiar, borrar o el nombre de la acción (encender, restaurar…)
    def quita(self, i): return {}                       # {qué: por qué no} de lo que el escritorio i no tiene ahora. Se pregunta a menudo: barato y sin base de datos.
                                                        # portapapeles, sonido, usb, archivos, programa, rdp, enlace, paradas (que lo pare el portal) o cambios (restaurar, borrar, editar…)
    def rotulo(self, i): return ""                      # algo que quien abre el escritorio i con un programa debe ver siempre: va en el título de la ventana
    def manda(self, c): return True                     # ¿llegan a la máquina el teclado y el ratón de esa pantalla abierta? (web.Conexion)
    def al_abrir_pantalla(self, c): pass
    def al_cerrar_pantalla(self, c): pass
    def enlazables(self, persona): return []            # [{tipo, clase, id, titulo, detalle}]: lo que esa persona docente puede enlazar desde Moodle
    def abrir_enlace(self, persona, tipo, id, autor): return None   # dirección que se abre al entrar por ese enlace; autor: número de quien lo eligió
    def al_publicar(self, reparto, persona, nota, comentario, autor): pass    # nota de una práctica (0 a 10) que un docente acaba de publicar; None si la retira
    def tambien_dentro(self, escritorio): return ()     # [(persona, nombre, modo)] de quien está en un escritorio sin tener abierta su pantalla
    def al_medir(self, persona, res, mide): pass        # añade a GET /api/almacenaje lo que ocupa esta parte; mide(volumen) = bytes
    def al_entregar(self, entrega): pass                # máquina entregada y ya guardada (entregas.Modulo.ficha): para avisar a Moodle o corregir
    async def abrir(self): pass                         # al arrancar el portal
    async def cerrar(self): pass
    async def tarea(self): pass


def cargar(portal):
    res = []
    for n in NOMBRES:
        try:
            mod = importlib.import_module(f"{__name__}.{n}")
        except ModuleNotFoundError as err:
            if err.name != f"{__name__}.{n}":
                raise
            continue
        res.append(mod.Modulo(portal))
    for x in res:
        portal.a.ampliar(x.esquema, x.columnas)
    return res
