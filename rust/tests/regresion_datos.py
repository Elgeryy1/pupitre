"""Pasar un centro de Python a Rust y volver, varias veces, sobre la misma carpeta de datos.

Se comparan todas las tablas (salvo sesiones y muestras), todos los GET de cada papel, las sesiones, contraseñas y claves de API,
los tipos de cada columna y los archivos con sus permisos. Con un argumento «-v» se ve cada paso.
"""
import asyncio
import base64
from contextlib import asynccontextmanager, closing
import hashlib
import io
import json
from pathlib import Path
import re
import sqlite3
import stat
import sys
import tempfile
import time

import aiohttp
import copias_solo
from solo_base import MARCA, arrancar, otro_puerto, web
from aiohttp.test_utils import TestServer
from PIL import Image
from vdi.almacen import NoArranca, Almacen
from vdi.partes import NOMBRES
from vdi.version import ESQUEMA

CLAVE = "una clave bien larga {}"
PERSONAS = ((1, "jefa", "Jefa", "", "admin", "general"), (2, "gestor", "Gestora", "", "gestor", "general"), (3, "profe", "Profe", "", "docente", "general"),
            (4, "ana", "Ana", "A", "alumno", "general"), (5, "beto", "Beto", "B", "alumno", "otra"), (6, "cris", "Cris", "A", "alumno", "general"))
PAPELES = dict(admin=1, gestor=2, docente=3, alumno=4, ajena=5)
FUERA_DE_COMPARAR = {"sesiones", "muestras", "sqlite_sequence"}
VERBOSO = "-v" in sys.argv

# Python hace sus repasos cada pocos segundos, sin orden. Aquí se lanzan a mano al final de cada turno de Python.
TAREAS = {}


async def nada(self):
    pass


for _n in NOMBRES:
    _m = __import__("vdi.partes." + _n, fromlist=["Modulo"]).Modulo
    TAREAS[_n] = _m.tarea
    _m.tarea = nada


def paso(*x):
    if VERBOSO:
        print(*x, flush=True)


# --- Portales ---------------------------------------------------------------------------------------------

class Lado:
    def __init__(self, cliente, url, que):
        self.cliente, self.url, self.que = cliente, url, que

    async def pide(self, galleta, metodo, ruta, datos=None, portador=None, crudo=None, estado=None):
        h = {"Origin": self.url}
        if galleta:
            h["Cookie"] = "vdi_sesion=" + galleta
        if portador:
            h["Authorization"] = "Bearer " + portador
        async with self.cliente.request(metodo, self.url + "/api/" + ruta, headers=h, json=datos if crudo is None else None, data=crudo) as r:
            cuerpo = await r.read()
            if r.content_type == "application/json":
                cuerpo = json.loads(cuerpo)
            if estado:
                assert r.status in (estado if isinstance(estado, tuple) else (estado,)), (self.que, metodo, ruta, datos, r.status, cuerpo)
            return r.status, cuerpo, r


class Centro:
    def __init__(self, cliente, tmp):
        self.cliente, self.datos, self.motor = cliente, tmp / "datos", copias_solo.almacen()
        self.galletas, self.llaves, self.pendientes, self.difieren = {}, {}, set(), []

    @asynccontextmanager
    async def python(self):
        # Las máquinas siguen en marcha mientras se cambia de portal
        if (self.datos / "portal.db").exists():
            with closing(sqlite3.connect(self.datos / "portal.db")) as db:
                self.motor.vivos = {u for u, in db.execute("SELECT uuid FROM escritorios WHERE estado IN('listo','apagando','guardando','arrancando')")}
        app = self.app = web.montar(self.datos, self.motor)
        self.portal = app[web.PORTAL]
        srv = TestServer(app, host="127.0.0.1")
        try:
            await srv.start_server()
            yield Lado(self.cliente, str(srv.make_url("/")).rstrip("/"), "python")
            await self.quieto()
        finally:
            await srv.close()
            self.portal.a.db.close()

    async def quieto(self):
        for _ in range(500):
            if not self.portal.s.ocupados and not self.portal.s.tareas:
                return
            await asyncio.sleep(.02)
        raise AssertionError(("Python no termina", self.portal.s.ocupados))

    @asynccontextmanager
    async def rust(self):
        carpeta = self.datos / "discos-de-prueba"
        carpeta.mkdir(exist_ok=True)
        for f in carpeta.iterdir():
            if f.name not in self.motor.discos:
                f.unlink()
        for n in self.motor.discos:
            (carpeta / n).write_bytes(self.motor.dentro[n])
        antes = set(self.motor.discos)
        with closing(sqlite3.connect(self.datos / "portal.db")) as db:
            db.execute(f"PRAGMA application_id={MARCA}")
            otro_puerto(db)
        p = await arrancar(self.datos)
        errores = asyncio.create_task(p.stderr.read())
        try:
            linea = (await asyncio.wait_for(p.stdout.readline(), 20)).decode().strip()
            assert linea.startswith("Pupitre en http://127.0.0.1:"), (linea, await errores)
            yield Lado(self.cliente, linea.removeprefix("Pupitre en "), "rust")
        finally:
            if p.returncode is None:
                p.terminate()
            await asyncio.wait_for(p.wait(), 20)
        texto = (await errores).decode()
        assert "panicked" not in texto, texto
        if texto:
            paso("rust stderr:", texto[:2000])
        # Lo que Rust haya creado o tirado en su almacén pasa al de mentira de Python
        hay = {f.name for f in carpeta.iterdir()}
        for n in antes - hay:
            self.motor.discos.discard(n)
        with closing(sqlite3.connect(self.datos / "portal.db")) as db:
            bases = dict(db.execute("SELECT e.volumen,p.volumen FROM escritorios e JOIN plantillas p ON p.id=e.plantilla"))
            usados = {v for v, in db.execute("SELECT volumen FROM escritorios UNION SELECT volumen FROM plantillas UNION SELECT volumen FROM puntos UNION SELECT volumen FROM medios") if v and v != "ninguno"}
        for n in (usados | hay) - self.motor.discos:
            base = bases.get(n)
            self.motor.nuevo(n, base if base != n and base in self.motor.discos else None, (carpeta / n).read_bytes() if n in hay else b"")


# --- Lo que hay en la carpeta ----------------------------------------------------------------------------

def tablas(datos):
    with closing(sqlite3.connect(datos / "portal.db")) as db:
        nombres = [n for n, in db.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")]
        res = {}
        for t in nombres:
            if t in FUERA_DE_COMPARAR:
                continue
            columnas = [c[1] for c in db.execute(f"PRAGMA table_info({t})")]
            res[t] = sorted((tuple((c, type(v).__name__, v) for c, v in zip(columnas, f)) for f in db.execute(f"SELECT * FROM {t}")), key=repr)
        assert not db.execute("PRAGMA foreign_key_check").fetchall(), db.execute("PRAGMA foreign_key_check").fetchall()
        assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert db.execute("PRAGMA user_version").fetchone()[0] == ESQUEMA
    return res


def esquema(datos):
    with closing(sqlite3.connect(datos / "portal.db")) as db:
        return sorted(db.execute("SELECT type,name,tbl_name,sql FROM sqlite_master"), key=repr)


def archivos(datos):
    """Todo lo de la carpeta salvo la base: permisos y contenido."""
    res = {}
    for f in [*datos.rglob("*"), *((datos.parent / "copias").rglob("*"))]:
        n = str(f.relative_to(datos.parent))
        if re.search(r"portal\.db|discos-de-prueba|\.en-uso|\.estado\.json|/pantallas", n) or f.is_symlink():
            continue
        m = f.stat()
        res[n] = (stat.S_IMODE(m.st_mode), None if f.is_dir() else hashlib.sha256(f.read_bytes()).hexdigest())
    return res


def secretos_bien(datos):
    for n, (modo, _) in archivos(datos).items():
        if re.search(r"secretos\.json|clave|codigo|\.pem|\.key", n):
            assert not modo & 0o077, (n, oct(modo))
    for n in ("secretos.json", "portal.db"):
        assert stat.S_IMODE((datos / n).stat().st_mode) == 0o600, (n, oct((datos / n).stat().st_mode))


def tipos_bien(datos):
    """Cada columna guarda lo que dice su tipo: el otro portal no sabe leer otra cosa."""
    malos = []
    vale = dict(INTEGER=("integer", "null"), REAL=("real", "null"), TEXT=("text", "null"))
    with closing(sqlite3.connect(datos / "portal.db")) as db:
        for t, in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name<>'sqlite_sequence'").fetchall():
            for _, c, tipo, *_ in db.execute(f"PRAGMA table_info({t})").fetchall():
                for visto, in db.execute(f"SELECT DISTINCT typeof({c}) FROM {t}"):
                    if visto not in vale.get(tipo.upper(), (visto,)):
                        malos.append((t, c, tipo, visto))
    assert not malos, malos


def forma(x):
    if isinstance(x, dict):
        return {k: forma(v) for k, v in sorted(x.items())}
    if isinstance(x, list):
        return sorted({json.dumps(forma(v), sort_keys=True) for v in x})
    return "numero" if type(x) in (int, float) else type(x).__name__


def formas(t):
    """La forma del JSON que hay en cada columna, por tabla, columna y fila."""
    res = {}
    for tabla, filas in t.items():
        for f in filas:
            clave = (tabla, str(f[0][2]), str(f[1][2]) if len(f) > 1 else "")
            for c, tipo, v in f:
                if tipo == "str" and v[:1] in ("{", "["):
                    res[(*clave, c)] = forma(json.loads(v))
                elif tabla == "ajustes" and c == "valor":
                    res[(*clave, c)] = forma(json.loads(v))
    return res


def cambios(a, b):
    """Filas que sobran o faltan, tabla a tabla."""
    res = {}
    for t in sorted(a.keys() | b.keys()):
        x, y = a.get(t, []), b.get(t, [])
        if x != y:
            res[t] = dict(falta=[dict((c, v) for c, _, v in f) for f in x if f not in y], sobra=[dict((c, v) for c, _, v in f) for f in y if f not in x])
    return res


# --- La semilla -------------------------------------------------------------------------------------------

def sembrar(a, datos, motor):
    t = time.time()
    lejos = t + 40 * 86400
    a.hacer("INSERT INTO categorias VALUES('otra','Otra','Segunda')")
    for i, usuario, nombre, grupo, rol, categoria in PERSONAS:
        assert a.crear_persona(usuario, nombre, grupo, rol, CLAVE.format(i), categoria)[0] == i
    h = a.hacer
    h("INSERT INTO grupos VALUES('general','A','Primero'),('general','B',''),('otra','B','')")
    h("INSERT INTO docencia VALUES(3,'A')")
    h("INSERT INTO docencia_externa VALUES(3,'A')")
    h("INSERT INTO secundarios VALUES(6,'B')")
    h("UPDATE personas SET correo='ana@centro.invalid' WHERE id=4")
    for k, v in (("condiciones", {"activas": False, "version": 2, "texto": "Condiciones"}), ("mantenimiento", {"global": False, "categorias": [], "texto": ""}),
                 ("politica:alumno", {"minimo": 12, "ultimas": 3}), ("direccion", "https://pupitre.invalid"), ("bienvenida_desde", t), ("fabrica_compartida", True)):
        a.ajustar(k, v)
    h("INSERT INTO claves_antes(persona,clave) SELECT 4,clave FROM personas WHERE id=4")
    h("INSERT INTO cuotas VALUES('rol','alumno',?),('persona','4',?),('grupo','general/A',?),('categoria','general',?),('limite-grupo','general/A',?),('limite-categoria','general',?)",
      *(json.dumps(x) for x in ({"escritorios": 8, "marcha": 4, "cpu": 8, "ram": 16384, "plantillas": 1, "medios": 1, "despliegues": 0, "disco": 300},
                                {"escritorios": 9}, {"ram": 32768}, {"plantillas": 4}, {"escritorios": 100}, {"personas": 500})))
    h("INSERT INTO plantillas(id,nombre,detalle,volumen,estado,creado,dueno,version) VALUES('base','Base','Una','vdi-base','lista',1,3,1)")
    h("INSERT INTO compartido VALUES('plantilla','base','rol','docente'),('plantilla','base','grupo','general/A')")
    for i, dueno, estado, volumen in (("e", 4, "apagado", "vdi-e"), ("f", 3, "apagado", "vdi-f"), ("g", 6, "listo", "vdi-g")):
        h("INSERT INTO escritorios(id,nombre,dueno,creador,plantilla,uuid,volumen,ram,cpu,red,estado,creado,visto,tocado,encendido,version) VALUES(?,?,?,3,'base',?,?,1024,1,'aislada',?,100,?,5,?,1)",
          i, "Escritorio " + i, dueno, f"{i}0000000-0000-4000-8000-000000000000", volumen, estado, t, t if estado == "listo" else None)
    h("INSERT INTO puntos(id,escritorio,nombre,volumen,creado,tipo,quien,caduca) VALUES('p1','e','Antes','vdi-e-p1',?,'mano',4,?)", t, lejos)
    motor.disco_desde("vdi-base", "vdi-pap")
    h("INSERT INTO escritorios(id,nombre,dueno,plantilla,uuid,volumen,ram,cpu,red,estado,creado,version) VALUES('pap','En la papelera',4,'base','a0000000-0000-4000-8000-000000000000','vdi-pap',1024,1,'aislada','papelera',100,1)")
    h("INSERT INTO papelera(tipo,objeto,nombre,dueno,quien,quien_nombre,cuando,caduca) VALUES('escritorio','pap','En la papelera',4,4,'Ana',?,?)", t, lejos)
    h("INSERT INTO sobrantes VALUES('vdi-viejo')")
    motor.nuevo("vdi-viejo")
    h("INSERT INTO tpm_sobrantes VALUES('b0000000-0000-4000-8000-000000000000')")
    h("INSERT INTO medios(id,nombre,detalle,tipo,volumen,tam,recibido,estado,origen,archivo,dueno,creado,tocado) VALUES('m1','Instalador','d','iso','vdi-medio',100,100,'listo','','a.iso',3,1,1)")
    motor.nuevo("vdi-medio", dentro=b"x" * 100, gib=1)
    h("INSERT INTO escritorio_medios VALUES('f','m1',0)")
    h("INSERT INTO compartido VALUES('medio','m1','todos','')")
    h("INSERT INTO apagados VALUES('general',0,600)")
    # Redes, recursos, reservas y horarios
    h("INSERT INTO redes(id,nombre,clase,dueno,categoria,grupo,rango,dhcp,creado) VALUES(1,'Aula','grupo',3,'general','A','10.100.1.0/24',1,?),(2,'Mía','personal',4,'general','','10.100.2.0/24',1,?)", t, t)
    h("INSERT INTO compartido VALUES('red','1','grupo','general/A')")
    h("INSERT INTO tarjetas(escritorio,red,orden,numero,mac) VALUES('e',2,1,2,'')")
    h("INSERT INTO enchufes VALUES(21001,'g',1,'52:54:00:00:00:01')")
    h("INSERT INTO recursos VALUES('lic','Licencias','Diez',10,0,1,?)", t)
    h("INSERT INTO compartido VALUES('recurso','lic','todos','')")
    h("INSERT INTO usa(escritorio,recurso,hasta) VALUES('e','lic',0)")
    h("INSERT INTO reglas(nombre,prioridad,antelacion,duracion,maximo) VALUES('Normal',5,720,240,10)")
    h("INSERT INTO compartido VALUES('regla','1','rol','docente')")
    h("INSERT INTO reservas(serie,recurso,titulo,persona,categoria,ambito,objeto,unidades,inicio,fin,prioridad,creado) VALUES('s1','lic','Clase',3,'general','grupo','general/A',2,?,?,5,?)", lejos, lejos + 3600, t)
    h("INSERT INTO recados(persona,texto,cuando) VALUES(4,'Se ha anulado una reserva',?)", t)
    h("INSERT INTO horarios(nombre,persona,ambito,objeto,dias,encender,apagar,activo,creado) VALUES('Mañanas',3,'escritorio','e','01234','08:00','14:00',0,?)", t)
    # Despliegues y tareas
    h("INSERT INTO despliegues(id,nombre,detalle,dueno,categoria,creado) VALUES('d1','Taller','Uno',3,'general',?)", t)
    h("INSERT INTO despliegue_piezas VALUES('z1','d1','Puesto','base',1024,1,'aislada','{}',?)", t)
    h("INSERT INTO despliegue_para VALUES('d1','grupo','general/A')")
    h("INSERT INTO codocentes VALUES('d1',2)")
    h("INSERT INTO despliegue_ocultos VALUES('z1',6)")
    h("INSERT INTO tareas(id,titulo,detalle,carpeta,autor,despliegue,creado,limite,recoge,estado) VALUES('t1','Práctica','Lee','Práctica',3,NULL,?,?,1,'activa')", t, lejos)
    h("INSERT INTO tarea_para(tarea,escritorio,persona,nombre,usuario,grupo,reparto,entrega,entrega_cuando,n,bytes,lote) VALUES('t1','e',4,'Ana','ana','A','hecho','hecho',?,1,4,'L1')", t)
    h("INSERT INTO tarea_archivos VALUES('t1','enunciado.txt','1',5)")
    h("INSERT INTO entregas VALUES('t1','e','respuesta.txt','1')")
    for ruta, texto in (("tareas/t1/archivos/1", b"hola\n"), ("tareas/t1/entregas/e/1", b"bien")):
        f = datos / ruta
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(texto)
    # Aula, avisos y acceso
    h("INSERT INTO ayudas(persona,escritorio,cuando) VALUES(4,'e',?)", t)
    h("INSERT INTO mensajes(persona,de,texto,cuando) VALUES(4,'Profe','Hola',?)", t)
    h("INSERT INTO conexiones(persona,escritorio,inicio,fin) VALUES(4,'e',?,?)", t - 600, t - 300)
    h("INSERT INTO avisos(donde,titulo,texto,tono,autor,creado) VALUES('portal','Aviso','Mañana no hay clase','info',1,?)", t)
    h("INSERT INTO compartido VALUES('aviso','1','todos','')")
    h("INSERT INTO avisos_vistos VALUES(1,6)")
    h("INSERT INTO bienvenidas VALUES(4,?)", t)
    h("INSERT INTO bajas VALUES('persona','999',1,'')")
    h("INSERT INTO claves_ssh(persona,nombre,clave,huella,creado) VALUES(4,'mía','ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIOMqqnkVzrm0SdG6UOoqKLsabgH5C9okWi0dh2l9GKJl','SHA256:falsa',?)", t)
    h("INSERT INTO inscripciones(clave,categoria,grupo,rol,caduca,maximo,autor,creado) VALUES('PUPI-TRE1-2345','general','A','alumno',?,5,3,?)", lejos, t)
    h("INSERT INTO mudanzas(ficha,de,a,estado,creado,caduca) VALUES('huella-falsa','ana','','pendiente',?,?)", t, lejos)
    h("INSERT INTO fichas VALUES('huella-ficha','correo',4,?,?)", json.dumps({"correo": "nueva@centro.invalid"}), lejos)
    h("INSERT INTO registro(cuando,quien,que,persona,rol,categoria) VALUES(?,'profe','Algo',3,'docente','general')", t)
    h("INSERT INTO usos(escritorio,titulo,persona,usuario,nombre,rol,grupo,categoria,ram,cpu,desde,hasta,abierto) VALUES('e','Escritorio e',4,'ana','Ana','alumno','A','general',1024,1,?,?,0)", t - 3600, t - 1800)
    # Enlaces, webs
    h("INSERT INTO enlaces VALUES('e',?,?,?,4)", "h" * 64, t, lejos)
    h("INSERT INTO web_puertos VALUES('g',80,30001,'sena',?)", t)
    h("INSERT INTO web_compartida VALUES('g',80,6,?)", t)
    # Servidor
    h("INSERT INTO muestras VALUES(?,1.5,100,200,1,NULL,50)", int(t))
    h("INSERT INTO problemas VALUES('disco','aviso','Poco sitio','Borra algo',0,0,?,NULL,NULL)", t)
    h("INSERT INTO comprobaciones VALUES(?,'bien','Todo bien',3.5,'jefa','escritorio')", t - 100)
    # Examen acabado, con su grabación
    permite = {**dict.fromkeys(("portapapeles", "archivos", "sonido", "usb", "programa", "rdp", "enlace", "otros"), False), "red": "todo"}
    h("INSERT INTO examenes(id,titulo,autor,autor_nombre,tipo,valor,nombre,plantilla,empieza,minutos,permite,al_acabar,estado,creado,acabado,grabar) VALUES('x1','Final',3,'Profe','grupo','general/A','A','',?,60,?,?,'acabado',?,?,1)",
      t - 7200, json.dumps(permite), json.dumps({"apagar": True, "bloquear": False, "guardar": False}), t - 8000, t - 3600)
    h("INSERT INTO examen_extra VALUES('x1',4,15)")
    h("INSERT INTO examen_puestos(examen,escritorio,persona,nombre,fin,fase,entro,salio,cerrado) VALUES('x1','e',4,'Ana',?,'hecho',?,?,?)", t - 3600, t - 7000, t - 3600, t - 3600)
    h("INSERT INTO examen_intentos VALUES('x1',4,'portapapeles',2,?)", t - 4000)
    h("INSERT INTO examen_marcas VALUES('x1','e',?,'corte','Se cortó')", t - 5000)
    h("INSERT INTO examen_videos(examen,escritorio,persona,archivo,desde,hasta,bytes,fps,activo,cerrado) VALUES('x1','e',4,'v1.bin',?,?,4,1.0,'[]',1)", t - 7000, t - 6900)
    (datos / "videos").mkdir(exist_ok=True)
    (datos / "videos" / "v1.bin").write_bytes(b"vide")
    # Entregas de máquinas
    h("INSERT INTO maquinas_pedidas(id,titulo,detalle,autor,tipo,valor,para,categoria,creado,limite,conservar) VALUES('q1','Proyecto','d',3,'grupo','general/A','A','general',?,?,?)", t, lejos, lejos)
    h("INSERT INTO maquinas_entregadas(id,pedida,persona,nombre,usuario,grupo,escritorio,escritorio_nombre,disco,equipo,por,solicitada,congelada,viva,huella,huellas,bytes) VALUES('n1','q1',6,'Cris','cris','A','g','Escritorio g','vdi-entregado',?,'Cris',?,?,0,'abc',?,100)",
      json.dumps({"ram": 1024, "cpu": 1, "disco2_gb": 0, "plantilla": "Base"}), t, t, json.dumps({"vdi-entregado": "abc"}))
    motor.disco_desde("vdi-base", "vdi-entregado")
    h("INSERT INTO maquinas_turno(pedida,persona,escritorio,por,solicitada) VALUES('q1',4,'nada','Ana',?)", t)
    # Prácticas
    criterios = json.dumps([{"id": "c1", "titulo": "Archivo", "puntos": 10, "comprobacion": {"tipo": "archivo", "ruta": "a.txt"}}])
    h("INSERT INTO practicas(id,titulo,enunciado,plantilla,criterios,autor,creado,cambiado) VALUES('r1','Redes','Haz','base',?,3,?,?)", criterios, t, t)
    h("INSERT INTO practica_repartos(id,practica,titulo,enunciado,criterios,despliegue,pieza,autor,creado) VALUES('rp','r1','Redes','Haz',?,'d1','z1',3,?)", criterios, t)
    h("INSERT INTO practica_alumnos(reparto,persona,nombre,usuario,grupo,escritorio,estado) VALUES('rp',4,'Ana','ana','A','e','')")
    h("INSERT INTO practica_propuestas VALUES('pr','r1','rp',4,'Ana','ana','Motivo',?,?)", json.dumps({"criterios": []}), t)
    # Moodle
    h("INSERT INTO lti_plataformas VALUES('l1','Moodle falso',0,'https://moodle.invalid','cliente',?,'general',0,?,NULL)",
      json.dumps({"auth": "https://moodle.invalid/auth", "token": "https://moodle.invalid/token", "claves": "https://moodle.invalid/certs", "despliegue": "1"}), t)
    h("INSERT INTO lti_identidades(plataforma,sub,persona,creada,cuando) VALUES('l1','sub-4',4,0,?)", t)
    h("INSERT INTO lti_cursos(id,plataforma,contexto,nombre,grupo) VALUES(1,'l1','c1','Curso','A')")
    h("INSERT INTO lti_miembros VALUES(1,4,'alumno')")
    h("INSERT INTO lti_puestos VALUES('l1',4,'secundarios','A')")
    h("INSERT INTO lti_recursos VALUES('lr',1,'tarea','t1','Práctica','{}',3,?)", t)
    h("INSERT INTO lti_actividades(id,curso,enlace,titulo,recurso,visto) VALUES(1,1,'enl','Actividad','lr',?)", t)
    h("INSERT INTO lti_notas(actividad,persona,nota,autor) VALUES(1,4,7.5,3)")
    h("INSERT INTO lti_entregas VALUES('pet','l1','q1',4,'{}',?,0)", t)
    h("INSERT INTO lti_usados VALUES('nonce',?)", lejos)


# --- Lo que ve cada cual ---------------------------------------------------------------------------------

def rutas(todas):
    """Todos los GET que registra Python. Uno con un hueco que no se sepa rellenar hace fallar la prueba."""
    huecos = {"pid": "4", "cid": "general", "rol": "alumno", "n": "1", "persona": "4", "puerto": "80", "escritorio": "e", "i": "1", "prov": "ldap"}
    por_parte = {"entradas": "g", "equipos": "f", "escritorios": "e", "discos": "e", "windows": "e", "visores": "e", "recursos": "e", "medios": "m1", "entregas": "q1",
                 "plantillas": "base", "practicas": "r1", "repartos": "rp", "tareas": "t1", "examenes": "x1", "copias": "c"}
    fuera = re.compile(r"/pantalla$|/sonido$|^/api/enlace|^/api/lti/(alta|claves|entrar|fin)|^/api/acceso/(ir|vuelta|saml)/|^/api/asistente/pupitre|grabacion/\{pase")
    res = []
    for c in sorted({r.resource.canonical for r in todas if r.method == "GET"}):
        if not c.startswith("/api/") or fuera.search(c):
            continue
        parte = c.split("/")[2]
        r = c[5:]
        for h in re.findall(r"\{(\w+)[^}]*\}", c):
            if h == "id":
                valor = por_parte[parte]
                if "maquinas" in c:
                    valor = "n1"
                if "examenes/escritorio" in c:
                    valor = "e"
            else:
                valor = huecos[h]
            r = re.sub(r"\{" + h + r"[^}]*(\{[^}]*\})?\}", valor, r)
        assert "{" not in r, c
        res.append(r)
    return res + ["registro?desde=2020-01-01", "personas/csv"]


async def ver(centro, lado, l):
    """Todos los GET de cada papel, sin sesión y con las claves de API."""
    res = {}
    quienes = [*((p, dict(galleta=centro.galletas[p])) for p in PAPELES), ("nadie", dict(galleta=None)),
               *((n, dict(galleta=None, portador=k)) for n, k in centro.llaves.items())]
    for quien, con in quienes:
        for ruta in l:
            if quien not in PAPELES and ruta not in ("estado", "yo", "personas", "redes", "recursos", "registro?desde=2020-01-01"):
                continue
            g = con.pop("galleta", None)
            s, cuerpo, r = await lado.pide(g, "GET", ruta, **con)
            con["galleta"] = g
            assert s < 500 or s == 501, (lado.que, quien, ruta, s, cuerpo)
            res[quien, ruta] = (s, cuerpo)
    return res


# Lo que cambia solo, porque cada proceso lo mide por su cuenta
VIVOS = {("servidor",): {"cpu", "ram", "ram_total", "ram_libre", "temp", "temperatura", "disco", "disco_total", "disco_libre", "historial", "desde", "arrancado", "procesadores", "carga", "sistema", "nucleos", "ahora", "memoria", "almacen", "desde_arranque", "libvirt", "qemu", "maquinas", "ajenas"}}


def distintos(a, b, camino=()):
    if isinstance(a, dict) and isinstance(b, dict):
        res = []
        for k in sorted(a.keys() | b.keys(), key=str):
            if k in a and k in b:
                res += distintos(a[k], b[k], (*camino, k))
            else:
                res.append((*camino, k, "antes" if k in a else "después", a.get(k, b.get(k))))
        return res
    if isinstance(a, list) and isinstance(b, list):
        if len(a) != len(b):
            return [(*camino, "largo", a, b)]
        if camino and camino[-1] in ("para", "codocentes", "recursos", "compartida", "permite"):
            a, b = sorted(a, key=repr), sorted(b, key=repr)
        return [d for n, (x, y) in enumerate(zip(a, b)) for d in distintos(x, y, (*camino, n))]
    if type(a) in (int, float) and type(b) in (int, float) and a > 10**9 and abs(a - b) < 120:
        return []
    return [] if type(a) is type(b) and a == b else [(*camino, a, b)]


def comparar_vistas(centro, antes, despues, etapa):
    mal = []
    for clave in antes:
        (sa, a), (sb, b) = antes[clave], despues[clave]
        ruta = clave[1].split("?")[0]
        if 501 in (sa, sb):
            centro.pendientes.add(re.sub(r"/(e|f|g|q1|n1|x1|r1|rp|t1|m1|base|4|1)(?=/|$)", "/·", ruta))
            continue
        d = distintos(a, b) if isinstance(a, (dict, list)) else [] if a == b else [("cuerpo", a[:200], b[:200])]
        d = [x for x in d if not (ruta == "servidor" and x[0] in VIVOS["servidor",])]
        if sa != sb:
            mal.append((clave, "estado", sa, sb, a if sa >= 400 else b))
        elif d:
            mal.append((clave, d[:6]))
    if mal:
        # Se apuntan todas y se falla al final, para verlas de una vez
        centro.difieren.append((etapa, mal))


# --- Sesiones, contraseñas y claves ----------------------------------------------------------------------

async def entrar(lado, usuario, clave, estado=200):
    _, cuerpo, r = await lado.pide(None, "POST", "entrar", dict(usuario=usuario, clave=clave), estado=estado)
    return r.cookies["vdi_sesion"].value if estado == 200 else None


async def acceso(centro, lado):
    """Lo de antes sigue valiendo, y lo que se anuló no."""
    for papel, n in PAPELES.items():
        _, yo, _ = await lado.pide(centro.galletas[papel], "GET", "yo", estado=200)
        usuario = next(p for p in PERSONAS if p[0] == n)[1]
        assert yo["persona"]["usuario"] == usuario, (lado.que, papel, yo)
        await lado.pide(await entrar(lado, usuario, CLAVE.format(n)), "GET", "estado", estado=200)
    await entrar(lado, "jefa", "no es esta clave", 401)
    for n, k in centro.llaves.items():
        await lado.pide(None, "GET", "estado", portador=k, estado=200)
    for k in centro.anuladas:
        await lado.pide(None, "GET", "estado", portador=k, estado=401)
    for usuario, clave in centro.otras:
        await lado.pide(await entrar(lado, usuario, clave), "GET", "yo", estado=200)


# --- Lo que se hace en cada turno -------------------------------------------------------------------------

def foto(n):
    b = io.BytesIO()
    Image.new("RGB", (640, 360), (n * 40 % 255, 90, 160)).save(b, "PNG")
    return b.getvalue()


async def opera(centro, lado, n):
    """Cosas nuevas. Devuelve con qué tocarlas luego desde el otro portal."""
    p = {k: centro.galletas[k] for k in PAPELES}

    async def haz(papel, metodo, ruta, datos=None, estado=(200, 201, 202), **mas):
        _, d, _ = await lado.pide(p[papel], metodo, ruta, datos, estado=estado, **mas)
        if lado.que == "python":
            await centro.quieto()
        return d

    res = {}
    clave = f"clave nueva numero {n}"
    res["persona"] = (await haz("admin", "POST", "personas", dict(usuario=f"nuevo{n}", nombre=f"Nuevo {n}", grupo="A", rol="alumno")))
    propia = await entrar(lado, f"nuevo{n}", res["persona"]["clave"])
    await lado.pide(propia, "POST", "clave", dict(actual=res["persona"]["clave"], nueva=clave), estado=200)
    centro.otras.append((f"nuevo{n}", clave))
    await haz("admin", "POST", "grupos", dict(nombre=f"Grupo {n}", categoria="general"))
    await haz("admin", "POST", "cuotas", dict(ambito="persona", clave=str(res["persona"]["id"]), cuota={"escritorios": n + 1, "disco": 50}))
    res["llave"] = (await haz("admin", "POST", "acceso/claves", dict(nombre=f"Llave {n}", dias=30, permiso="lectura", clave=CLAVE.format(1))))["clave"]
    centro.llaves[f"llave{n}"] = res["llave"]
    res["escritorio"] = (await haz("docente", "POST", "escritorios", dict(nombre=f"Nuevo {n}", plantilla="base", ram=1024, cpu=1, red="aislada", encender=False)))["id"]
    await haz("docente", "POST", f"escritorios/{res['escritorio']}/encender", {})
    await haz("docente", "POST", f"escritorios/{res['escritorio']}/apagar", {})
    await haz("docente", "PUT", f"equipos/{res['escritorio']}/portada", crudo=foto(n))
    await haz("docente", "POST", "tareas", dict(titulo=f"Tarea {n}", detalle="Haz", escritorios=["e"], recoge=True))
    res["tarea"] = next(t for t in (await haz("docente", "GET", "estado"))["tareas"] if t["titulo"] == f"Tarea {n}")["id"]
    await haz("docente", "PUT", f"tareas/{res['tarea']}/archivos?nombre=a{n}.txt", crudo=b"hola %d" % n)
    res["despliegue"] = (await haz("docente", "POST", "despliegues", dict(nombre=f"Despliegue {n}", para=[dict(con="grupo", valor="general/A")],
                                                                          piezas=[dict(nombre="Puesto", plantilla="base", ram=1024, cpu=1, red="aislada")], detalle="")))["id"]
    await haz("docente", "POST", "redes", dict(nombre=f"Red {n}", grupo="A"))
    res["red"] = next(r["id"] for r in (await haz("docente", "GET", "estado"))["redes_usables"] if r["nombre"] == f"Red {n}")
    await haz("docente", "POST", "mensajes", dict(texto=f"Mensaje {n}", escritorio="e"))
    await haz("alumno", "POST", "ayuda", dict(escritorio="e", pedir=True))
    res["aviso"] = (await haz("admin", "POST", "acceso/avisos", dict(donde="portal", titulo=f"Aviso {n}", texto="Texto", tono="info", destinos=[dict(con="todos", valor="")])))["id"]
    res["inscripcion"] = await haz("docente", "POST", "acceso/inscripciones", dict(grupo="A", rol="alumno", dias=3, maximo=4))
    await haz("admin", "POST", "recursos", dict(nombre=f"Recurso {n}", detalle="", unidades=3, obligatoria=False, activo=True, con=[dict(con="todos", valor="")]))
    await haz("admin", "POST", "acceso/ajustes/correo", dict(servidor="correo.centro.invalid", puerto=465, cifrado="tls", usuario="pupitre", remitente="pupitre@centro.invalid", ca="", clave=f"secreto falso {n}"))
    res["proveedor"] = (await haz("admin", "POST", "acceso/proveedores", dict(tipo="oidc", nombre=f"OIDC {n}", activo=False, secreto=f"secreto OIDC falso {n}",
                                                                              ajustes=dict(emisor="https://id.centro.invalid/r", cliente="pupitre", ambitos="openid email", correo_fiable=True, campo_grupos="groups", reglas=[]))))["id"]
    return res


async def toca(centro, lado, de, n):
    """Lo que creó el otro portal: se lee, se cambia y parte se elimina."""
    p = {k: centro.galletas[k] for k in PAPELES}

    async def haz(papel, metodo, ruta, datos=None, estado=(200, 201, 202), **mas):
        _, d, _ = await lado.pide(p[papel], metodo, ruta, datos, estado=estado, **mas)
        if lado.que == "python":
            await centro.quieto()
        return d

    e = de["escritorio"]
    await haz("docente", "POST", f"escritorios/{e}/encender", {})
    await haz("docente", "POST", f"escritorios/{e}/apagar", {})
    await haz("docente", "PUT", f"equipos/{e}/portada", crudo=foto(n + 3))
    await haz("docente", "GET", f"equipos/{e}/portada", estado=200)
    await haz("docente", "DELETE", f"escritorios/{e}")                  # a la papelera
    await haz("docente", "POST", "papelera/recuperar", dict(ids=[x["id"] for x in (await haz("docente", "GET", "papelera"))["elementos"] if x["objeto"] == e]))
    await haz("docente", "POST", f"tareas/{de['tarea']}/repartir", {})
    await haz("docente", "DELETE", f"tareas/{de['tarea']}")
    await haz("docente", "POST", f"despliegues/{de['despliegue']}/editar", dict(nombre=f"Cambiado {n}", detalle="Otro", restaurable=False))
    await haz("docente", "DELETE", f"despliegues/{de['despliegue']}")
    await haz("docente", "DELETE", f"redes/{de['red']}")
    await haz("admin", "DELETE", f"acceso/avisos/{de['aviso']}")
    await haz("admin", "DELETE", f"acceso/proveedores/{de['proveedor']}")
    nueva = next(k for k in (await haz("admin", "GET", "acceso/claves"))["claves"] if k["nombre"] == f"Llave {n}")
    await haz("admin", "DELETE", f"acceso/claves/{nueva['id']}")
    centro.llaves.pop(f"llave{n}")
    centro.anuladas.append(de["llave"])
    persona = de["persona"]["id"]
    await haz("admin", "POST", "cuotas", dict(ambito="persona", clave=str(persona), cuota={}))


async def copia(centro, lado):
    """Cada portal hace una copia de seguridad y comprueba las del otro."""
    g = centro.galletas["admin"]

    async def fin():
        for _ in range(1000):
            _, v, _ = await lado.pide(g, "GET", "copias", estado=200)
            if not v["trabajo"]:
                return (await lado.pide(g, "GET", "copias", estado=200))[1]
            await asyncio.sleep(.02)
        raise AssertionError("La copia no acaba")

    await lado.pide(g, "POST", "copias", {}, estado=202)
    v = await fin()
    assert v["ultima"]["ok"], (lado.que, v["ultima"])
    for c in v["copias"]:
        await lado.pide(g, "POST", f"copias/{c['id']}/comprobar", {}, estado=202)
        w = await fin()
        assert w["aviso"]["ok"], (lado.que, c, w["aviso"])
    return len(v["copias"])


# --- El recorrido -----------------------------------------------------------------------------------------

async def turno(centro, que, etapa, ultima, l, hacer):
    """Abre un portal: primero mira que todo esté como lo dejó el otro y después trabaja."""
    paso("==", etapa, que)
    abre = centro.python if que == "python" else centro.rust
    antes_t, antes_a = tablas(centro.datos), archivos(centro.datos)
    async with abre() as lado:
        visto = await ver(centro, lado, l)
    despues_t, despues_a = tablas(centro.datos), archivos(centro.datos)
    d = cambios(antes_t, despues_t)
    # Lo que se apunta por mirar
    d.pop("registro", None)                                             # descargar las cuentas
    for t, quita in (("claves_api", ("usada",)), ("usos", ("hasta",)), ("web_puertos", ("usado",))):
        if t in d:
            limpia = lambda filas: sorted(({k: v for k, v in f.items() if k not in quita} for f in filas), key=repr)
            if limpia(d[t]["falta"]) == limpia(d[t]["sobra"]):
                del d[t]
    if d:
        centro.difieren.append((etapa + " al abrir: tablas", d))
    perdidos = {n: v for n, v in antes_a.items() if despues_a.get(n) != v}
    if perdidos:
        centro.difieren.append((etapa + " al abrir: archivos", {n: (v, despues_a.get(n)) for n, v in perdidos.items()}))
    if ultima is not None:
        comparar_vistas(centro, ultima, visto, etapa)
    async with abre() as lado:
        await acceso(centro, lado)
        await hacer(lado)
        visto = await ver(centro, lado, l)
        if que == "python":
            # Sus repasos periódicos tienen que entender todo lo que ha escrito Rust
            for parte in centro.portal.partes:
                nombre = type(parte).__module__.rsplit(".", 1)[1]
                await TAREAS[nombre](parte)
            await centro.portal.s.conciliar()
            await centro.quieto()
            visto = await ver(centro, lado, l)
    tipos_bien(centro.datos)
    secretos_bien(centro.datos)
    return visto


async def recorrido(cliente):
    with tempfile.TemporaryDirectory() as t:
        centro = Centro(cliente, Path(t))
        centro.anuladas, centro.otras = [], []
        hechas = {}
        async with centro.python():
            sembrar(centro.portal.a, centro.datos, centro.motor)
            secretos = next(x for x in centro.portal.partes if type(x).__module__.endswith(".acceso")).secretos
            secretos.poner("correo", "secreto SMTP falso")
            secretos.poner("saml:viejo", "firma falsa")
        async with centro.python() as lado:
            for papel, n in PAPELES.items():
                centro.galletas[papel] = await entrar(lado, PERSONAS[n - 1][1], CLAVE.format(n))
            g = centro.galletas["admin"]
            await lado.pide(g, "PUT", "equipos/e/portada", crudo=foto(1), estado=200)
            await lado.pide(g, "POST", "acceso/proveedores", dict(tipo="ldap", nombre="Directorio", activo=False, secreto="secreto LDAP falso", ajustes=dict(
                servidor="ldap.centro.invalid", cifrado="ldaps", base="dc=centro", cuenta="cn=s,dc=centro", base_grupos="ou=g,dc=centro", atributo_id="objectGUID",
                categoria="general", grupo="A", alta=True, recalcular=False, rol="alumno", rol_maximo="docente", reglas=[])), estado=201)
            _, prov, _ = await lado.pide(g, "GET", "acceso/ajustes", estado=200)
            prov = prov["proveedores"][0]["id"]
            centro.portal.a.hacer("INSERT INTO identidades VALUES(?,'externo-6',6,?,NULL)", prov, time.time())
            centro.portal.a.hacer("INSERT INTO plazos(huella,fin,proveedor) VALUES(?,?,?)", hashlib.sha256(centro.galletas["ajena"].encode()).hexdigest(), time.time() + 86400, prov)
            # «Ver como otra persona» deja la suplencia abierta
            otra = await entrar(lado, "jefa", CLAVE.format(1))
            _, _, r = await lado.pide(otra, "POST", "personas/6/ver-como", {}, estado=200)
            centro.galletas_suplente = r.cookies["vdi_sesion"].value
            _, llave, _ = await lado.pide(g, "POST", "acceso/claves", dict(nombre="Fija", dias=300, permiso="todo", clave=CLAVE.format(1)), estado=201)
            centro.llaves["fija"] = llave["clave"]
            await copia(centro, lado)
            l = rutas(centro.app.router.routes())
            vacias = [n for n, f in tablas(centro.datos).items() if not f]
            assert not vacias, ("Tablas sin sembrar", vacias)
            ultima = await ver(centro, lado, l)
            ok = sum(s == 200 for s, _ in ultima.values())
            paso("GET:", len(l), "rutas,", len(ultima), "respuestas,", ok, "con 200")
        inicial = esquema(centro.datos)
        for vuelta, que in enumerate(("rust", "python", "rust", "python", "rust", "python"), 1):
            async def hacer(lado, vuelta=vuelta):
                _, v, _ = await lado.pide(centro.galletas_suplente, "GET", "yo", estado=200)
                assert v["persona"]["usuario"] == "cris", v
                if vuelta - 1 in hechas:
                    await toca(centro, lado, hechas[vuelta - 1], vuelta - 1)
                if vuelta < 6:
                    hechas[vuelta] = await opera(centro, lado, vuelta)
                await copia(centro, lado)
                await acceso(centro, lado)
            antes_formas = formas(tablas(centro.datos))
            ultima = await turno(centro, que, f"vuelta {vuelta} ({que})", ultima, l, hacer)
            despues = formas(tablas(centro.datos))
            raras = {k: (antes_formas[k], despues[k]) for k in antes_formas.keys() & despues.keys() if antes_formas[k] != despues[k] and k[0] != "ajustes"}
            if raras:
                centro.difieren.append((f"vuelta {vuelta} ({que}): forma del JSON", raras))
            assert esquema(centro.datos) == inicial, f"vuelta {vuelta}: ha cambiado el esquema"
        if centro.pendientes:
            paso("Sin hacer en Rust (501):", sorted(centro.pendientes))
        assert not centro.difieren, "\n" + "\n".join(f"--- {e}\n{str(x)[:3000]}" for e, x in centro.difieren)
