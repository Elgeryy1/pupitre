"""Entrar en un escritorio sin abrir su pantalla: por SSH y viendo la web que sirve. Solo dentro del centro y apagado hasta que administración lo active.

Aquí están los permisos y los datos; el servidor SSH está en entrada_ssh.py, las webs en webs.py y el camino hacia la máquina en tunel.py."""
import asyncio, contextlib, os, re, secrets, sqlite3, time
import asyncssh
from aiohttp import web
from .. import permisos
from ..almacen import Problema
from ..entrada_ssh import Puerta, leer_clave, sencillo
from ..rdp_web import RdpWeb
from ..tunel import Tuneles
from ..web import PERSONA, WEB, Conexion, con_clave, cuerpo, en_persona, log, segura, solo
from ..webs import Webs
from . import Parte
from .visores import tarjeta_cerrada

QUE = ("ssh", "web")
MAX_CLAVES = 10
# Lo que se suele encontrar dentro, para que quien elige puerto sepa cuál es el suyo. False: no es una web.
CONOCIDOS = {21: False, 22: False, 25: False, 53: False, 80: "Servidor web (Apache, Nginx)", 110: False, 111: False, 139: False, 143: False, 443: False, 445: False, 631: False, 3000: "Node o similar", 3306: False, 3350: False, 5355: False,
             3389: False, 4200: "Angular", 5000: "Flask", 5173: "Vite", 5432: False, 5900: False, 6379: False, 8000: "Django o Python", 8080: "Servidor web", 27017: False}


def rango(texto):
    m = re.fullmatch(r"(\d{4,5})-(\d{4,5})", (texto or "").strip())
    return range(int(m[1]), int(m[2]) + 1) if m and 1024 <= int(m[1]) <= int(m[2]) < 65536 and int(m[2]) - int(m[1]) < 1000 else range(0)


def puerto_de(x):
    if type(x) is not int or not 0 < x < 65536:
        raise Problema("El puerto es un número entre 1 y 65535.")
    return x


class Corte:
    """SSH va cifrado y no se puede dejar «solo mirando»: si el docente para la clase, a quien usa el escritorio se le corta."""
    x = y = 0
    def __init__(self, propia, cortar):
        self.manda, self.propia, self.cortar = True, propia, cortar

    def mandar(self, si):
        if not si and self.propia:
            self.cortar()
        return b""


class Modulo(Parte):
    esquema = """CREATE TABLE IF NOT EXISTS claves_ssh(id INTEGER PRIMARY KEY, persona INTEGER NOT NULL REFERENCES personas(id) ON DELETE CASCADE,
      nombre TEXT NOT NULL, clave TEXT NOT NULL, huella TEXT UNIQUE NOT NULL, creado REAL NOT NULL, usado REAL);
    CREATE INDEX IF NOT EXISTS claves_ssh_de ON claves_ssh(persona);
    CREATE TABLE IF NOT EXISTS web_puertos(escritorio TEXT NOT NULL REFERENCES escritorios(id) ON DELETE CASCADE, dentro INTEGER NOT NULL, fuera INTEGER UNIQUE NOT NULL,
      sena TEXT NOT NULL, usado REAL NOT NULL, PRIMARY KEY(escritorio,dentro));
    CREATE TABLE IF NOT EXISTS web_compartida(escritorio TEXT PRIMARY KEY REFERENCES escritorios(id) ON DELETE CASCADE, puerto INTEGER NOT NULL, quien INTEGER, cuando REAL NOT NULL);"""
    cada = 30

    def __init__(self, portal):
        super().__init__(portal)
        e = os.environ.get
        self.donde, self.puerto_ssh, self.rango, self.nombre = e("VDI_ESCUCHA", "127.0.0.1"), int(e("VDI_PUERTO_SSH") or 0), rango(e("VDI_PUERTOS_WEB")), (e("VDI_WEB_NOMBRE") or "").strip()
        self.tuneles = Tuneles(self.m, lambda x, p: self.p.por_nombre["visores"].paso_local(x, p))
        self.puerta, self.webs, self.cambio, self.rdp = None, None, asyncio.Lock(), RdpWeb(self, Corte)

    def rutas(self):
        g, d, a = lambda f: solo("alumno", f), lambda f: solo("docente", f), lambda f: solo("admin", f)
        return [web.get("/api/claves-ssh", g(self.claves)), web.post("/api/claves-ssh", g(en_persona(self.clave_nueva))), web.delete(r"/api/claves-ssh/{n:\d{1,12}}", g(en_persona(self.clave_quitar))),
                web.get("/api/entradas/clase", d(self.clase)), web.get("/api/entradas/clase/{puerto:\\d{1,5}}", d(self.clase_escucha)), web.post("/api/entradas/compartir", d(self.compartir)),
                web.get("/api/entradas/companeros", g(self.companeros)), web.get("/api/ajustes/entradas", a(self.ver_ajustes)), web.post("/api/ajustes/entradas", a(self.ajustes)),
                web.get("/api/entradas/{id}", g(self.ver)), web.get("/api/entradas/{id}/puertos", g(self.puertos)), web.post("/api/entradas/{id}/web", g(en_persona(self.abrir_web))),
                web.get("/ver", self.pagina), web.get("/rdp", self.rdp.pagina), web.post("/api/entradas/{id}/rdp", g(en_persona(self.rdp.comprobar))), web.get("/api/entradas/{id}/rdp", g(en_persona(self.rdp.canal)))]

    # Qué está activado y para quién
    def general(self):
        return {"ssh": False, "web": False, **(self.a.ajuste("entradas") or {})}

    def disponible(self, que):
        return bool(self.puerto_ssh if que == "ssh" else self.rango)

    def permite(self, persona, que):
        """Activado, y para esta persona: todo el profesorado, y el alumnado que diga administración."""
        return bool(self.disponible(que) and self.general()[que] and (permisos.al_menos(persona, "docente") or permisos.accesible(self.a, persona, "entradas", que)))

    def exigir(self, persona, e, que):
        """Todo lo que hace falta para entrar ahora mismo en un escritorio que ya se sabe que alcanza."""
        if not self.permite(persona, que):
            raise Problema("Aquí no se puede entrar así. Pídeselo a tu docente.", 403)
        if e["so"].startswith("win"):
            raise Problema("Esto solo funciona con escritorios Linux.", 409)
        if e["estado"] != "listo":
            raise Problema(f"El escritorio «{e['nombre']}» está arrancando. Espera un momento." if e["estado"] == "arrancando" else f"El escritorio «{e['nombre']}» está parado. Inícialo en Pupitre y vuelve a probar.", 409)
        for x in self.p.partes:
            x.antes_de_ver(persona, e, que)
        if persona["id"] == e["dueno"] and not persona.get("suplente") and not all(x.manda(Conexion(persona, e)) for x in self.p.partes):
            raise Problema("Tu docente ha parado la clase. Espera a que la reanude.", 409)

    def dominio(self, e, raiz):
        g = self.general()
        if (g["ssh"] or g["web"]) and not e["so"].startswith("win"):
            tarjeta_cerrada(e, raiz)

    def estado(self, persona, res):
        res["entradas"] = {q: self.permite(persona, q) for q in QUE}
        if res["entradas"]["web"]:
            if persona["rol"] == "alumno":
                res["entradas"]["companeros"] = len(self.webs_de_companeros(persona))
            vistas = {x["escritorio"]: x["puerto"] for x in self.a.todos("SELECT * FROM web_compartida")}
            for e in res["escritorios"]:
                if e["id"] in vistas:
                    e["web_compartida"] = vistas[e["id"]]

    # Claves SSH
    async def claves(self, r):
        """Tus claves públicas de SSH."""
        return web.json_response(self.a.todos("SELECT id, nombre, huella, creado, usado FROM claves_ssh WHERE persona=? ORDER BY id", r[PERSONA]["id"]))

    async def clave_nueva(self, r):
        """Añade una clave pública de SSH: clave y nombre."""
        d, p = await cuerpo(r), r[PERSONA]
        clave, huella, nota = leer_clave(d.get("clave"))
        nombre = re.sub(r"\s+", " ", str(d.get("nombre") or "")).strip()[:40] or nota or "Mi equipo"
        if len(self.a.todos("SELECT 1 FROM claves_ssh WHERE persona=?", p["id"])) >= MAX_CLAVES:
            raise Problema(f"Ya tienes {MAX_CLAVES} claves. Quita antes una que no uses.", 409)
        try:
            self.a.hacer("INSERT INTO claves_ssh(persona,nombre,clave,huella,creado) VALUES(?,?,?,?,?)", p["id"], nombre, clave, huella, time.time())
        except sqlite3.IntegrityError:
            raise Problema("Esa clave ya está puesta. Cada persona necesita la suya: crea una nueva.", 409)
        self.p.anotar(r, f"Añade la clave SSH «{nombre}»")
        return web.json_response({"huella": huella}, status=201)

    async def clave_quitar(self, r):
        """Quita una clave de SSH y corta lo que tenga abierto."""
        x = self.a.uno("SELECT * FROM claves_ssh WHERE id=? AND persona=?", int(r.match_info["n"]), r[PERSONA]["id"])
        if not x:
            raise Problema("Esa clave no existe.", 404)
        self.a.hacer("DELETE FROM claves_ssh WHERE id=?", x["id"])
        self.p.anotar(r, f"Quita la clave SSH «{x['nombre']}»")
        for y in self.puerta.vivas if self.puerta else ():
            if y.clave and y.clave["id"] == x["id"]:
                self.echar(y, "Se ha quitado esta clave.")
        return web.json_response({"ok": True})

    def persona(self, pid):
        """La persona, si ahora mismo puede usar el portal."""
        p = self.a.uno("SELECT * FROM personas WHERE id=? AND activa=1", pid)
        p = p and {**p, "suplente": None}
        return p if p and not p["cambiar"] and not self.p.bloqueo(p) and not self.p.pendiente(p) else None

    def de_clave(self, huella):
        """(clave, persona) de una huella, o None."""
        k = self.a.uno("SELECT * FROM claves_ssh WHERE huella=?", huella)
        p = k and self.persona(k["persona"])
        return (k, p) if p and self.permite(p, "ssh") else None

    # Entrada por SSH
    def nombre_ssh(self, e, usuario):
        return f"{usuario}.{sencillo(e['nombre']) or e['id']}"

    def alcanzables(self, p):
        donde, args = self.p.alcance(p)
        return self.a.todos(f"SELECT e.*, p.usuario FROM escritorios e JOIN personas p ON p.id=e.dueno WHERE e.estado<>'papelera' AND {donde} ORDER BY e.dueno<>?, p.usuario, e.creado", *args, p["id"])

    async def escritorio_ssh(self, x):
        """A cuál quiere entrar: su identificador, su nombre si solo hay uno, o usuario.nombre."""
        p, quiere, todos = x.persona, x.destino.lower(), self.alcanzables(x.persona)
        cuales = [e for e in todos if e["id"] == quiere] or [e for e in todos if self.nombre_ssh(e, e["usuario"]).lower() == quiere] or [e for e in todos if e["dueno"] == p["id"] and sencillo(e["nombre"]) == quiere]
        if len(cuales) != 1:
            mios = [e for e in todos if e["dueno"] == p["id"]]
            lista = "".join(f"\n  {sencillo(e['nombre']) if sum(sencillo(y['nombre']) == sencillo(e['nombre']) for y in mios) == 1 and sencillo(e['nombre']) else e['id']}" for e in mios[:30])
            raise Problema(("Tienes varios escritorios con ese nombre." if cuales else "No tienes ningún escritorio con ese nombre.") + (" Pon delante de la @ uno de estos:" + lista if lista else ""), 404)
        e = self.a.escritorio(cuales[0]["id"])
        self.p.puede(p, e)
        self.exigir(p, e, "ssh")
        return e

    def sigue_ssh(self, x, e):
        """La persona, o None si hay que cortar: clave quitada, cuenta cerrada, permiso retirado, escritorio parado o de otra persona."""
        k, p, y = self.a.uno("SELECT persona FROM claves_ssh WHERE id=?", x.clave["id"]), self.persona(x.persona["id"]), self.a.escritorio(e["id"])
        return p if k and p and k["persona"] == p["id"] and self.permite(p, "ssh") and y and y["dueno"] == e["dueno"] and y["estado"] == "listo" and y["encendido"] == e["encendido"] else None

    def echar(self, x, motivo):
        with contextlib.suppress(OSError, asyncssh.Error):
            x.conn.disconnect(asyncssh.DISC_BY_APPLICATION, motivo)
        asyncio.get_running_loop().call_later(2, x.conn.abort)        # si el otro extremo no lee, no se le espera

    async def vigilar_ssh(self, x, e, listo):
        c = Conexion(x.persona, e)
        c.anuncio, c.filtro = None, Corte(c.propia, c.fin.set)
        try:
            with self.p.dentro(c):
                self.a.anotar(x.persona["usuario"], f"Entra por SSH en «{e['nombre']}» de {self.p.dueno(e)}")
                self.a.hacer("UPDATE claves_ssh SET usado=? WHERE id=?", time.time(), x.clave["id"])
                listo.set_result(None)
                await self.p.vigilar(c, lambda: self.sigue_ssh(x, e))
                self.echar(x, "Se ha cerrado la entrada: el escritorio se ha parado o ya no tienes permiso.")
        except Problema as err:
            if not listo.done():
                listo.set_exception(err)

    async def conexion(self, escritorio):
        e = self.a.escritorio(escritorio)
        if not e or e["estado"] != "listo":
            raise Problema("El escritorio está parado.", 409)
        return await self.tuneles.conectar(e)

    # Ver la web
    def compartida(self, persona, e, puerto=None):
        """¿Puede verla por ser de su clase? Solo si un docente lo ha permitido, y solo ese puerto."""
        x = e and self.a.uno("SELECT w.puerto, p.id FROM web_compartida w JOIN escritorios y ON y.id=w.escritorio JOIN personas p ON p.id=y.dueno WHERE w.escritorio=? AND p.activa=1", e["id"])
        return bool(x and persona["rol"] == "alumno" and puerto in (None, x["puerto"]) and permisos.grupos_de(self.a, x["id"]) & permisos.grupos_de(self.a, persona["id"]))

    def que_vea(self, persona, e, puerto):
        try:
            self.p.puede(persona, e)
        except Problema:
            if not e or e["estado"] == "papelera" or not self.compartida(persona, e, puerto):
                raise
        self.exigir(persona, e, "web")

    async def abrir_web(self, r):
        """Billete de un solo uso para ver la web de un escritorio: puerto."""
        d, p, e = await cuerpo(r), r[PERSONA], self.a.escritorio(r.match_info["id"])
        puerto = puerto_de(d.get("puerto"))
        self.que_vea(p, e, puerto)
        i, de = e["id"], (e["dueno"], e["encendido"])

        def vale():
            q, y = self.p.persona_de(r), self.a.escritorio(i)
            with contextlib.suppress(Problema):
                if q and q["id"] == p["id"] and not q["cambiar"] and not self.p.pendiente(q) and y and (y["dueno"], y["encendido"]) == de:
                    self.que_vea(q, y, puerto)
                    return q
        url = await self.webs.billete(self.p.por_nombre["visores"].servidor(r), i, puerto, p, vale)
        if p["id"] != e["dueno"] or p.get("suplente"):
            self.p.anotar(r, f"Abre la web de «{e['nombre']}» de {self.p.dueno(e)}")
        return web.json_response({"url": url})

    def web_usada(self, escritorio, persona):
        """Quien está viendo su web está usando el escritorio: no se le apaga por inactividad."""
        if equipos := self.p.por_nombre.get("equipos"):
            e = self.a.escritorio(escritorio)
            if e and e["dueno"] == persona["id"]:
                equipos.mirado[escritorio] = time.time()

    # Qué puerto del portal enseña cada web. Se recuerda para que la dirección no cambie de un día para otro.
    def orden_puertos(self, escritorio, dentro):
        """(puerto que ya tenía, {puerto: última vez}): se prefieren los que no han sido de nadie."""
        filas = self.a.todos("SELECT * FROM web_puertos")
        return next((x["fuera"] for x in filas if (x["escritorio"], x["dentro"]) == (escritorio, dentro)), None), {x["fuera"]: x["usado"] for x in filas}

    def apuntar_puerto(self, escritorio, dentro, fuera):
        x = self.a.uno("SELECT sena FROM web_puertos WHERE escritorio=? AND dentro=? AND fuera=?", escritorio, dentro, fuera)
        sena = x["sena"] if x else secrets.token_hex(8)
        with self.a.cerrojo:
            self.a.hacer("DELETE FROM web_puertos WHERE fuera=?", fuera)
            self.a.hacer("INSERT OR REPLACE INTO web_puertos VALUES(?,?,?,?,?)", escritorio, dentro, fuera, sena, time.time())
        return sena

    @con_clave("lectura")
    async def ver(self, r):
        """Cómo se entra en un escritorio sin abrir su pantalla."""
        p, e = r[PERSONA], self.a.escritorio(r.match_info["id"])
        try:
            self.p.puede(p, e)
            mio = True
        except Problema:
            if not e or not self.compartida(p, e) or not self.permite(p, "web"):
                raise
            mio = False
        d, w = self.a.uno("SELECT nombre, usuario FROM personas WHERE id=?", e["dueno"]), self.a.uno("SELECT puerto FROM web_compartida WHERE escritorio=?", e["id"])
        res = {"nombre": e["nombre"], "persona": d["nombre"], "propio": e["dueno"] == p["id"] and not p.get("suplente"), "estado": e["estado"], "web": self.permite(p, "web"), "compartida": w and w["puerto"]}
        if mio and self.permite(p, "ssh"):
            iguales = self.a.todos("SELECT nombre FROM escritorios WHERE dueno=? AND estado<>'papelera'", e["dueno"])
            corto, claro = sencillo(e["nombre"]), sum(sencillo(x["nombre"]) == sencillo(e["nombre"]) for x in iguales) == 1
            res["ssh"] = {"puerto": self.puerto_ssh, "huella": self.puerta and self.puerta.huella, "claves": len(self.a.todos("SELECT 1 FROM claves_ssh WHERE persona=?", p["id"])),
                          "nombre": e["id"] if not corto or not claro else corto if e["dueno"] == p["id"] else self.nombre_ssh(e, d["usuario"])}
        return web.json_response(res)

    async def puertos(self, r):
        """Puertos que escuchan ahora en un escritorio: puerto, qué suele ser y si parece una web."""
        p, e = r[PERSONA], self.p.suyo(r)
        self.exigir(p, e, "web")
        return web.json_response([{"puerto": n, "que": CONOCIDOS.get(n) or "", "web": CONOCIDOS.get(n, True) is not False} for n in await self.tuneles.puertos(e)])

    # La clase entera
    def filas_clase(self, r):
        p, tipo, valor = r[PERSONA], r.query.get("tipo"), r.query.get("valor", "")
        if tipo == "despliegue":
            self.p.por_nombre["clase"].el_despliegue(p, valor)
            donde, args = "e.despliegue=?", [valor]
        elif tipo == "grupo":
            donde, args = permisos.en_grupo() + " AND p.rol='alumno'", [valor]
        else:
            raise Problema("Elige un grupo o un despliegue.")
        alcanza, mas = self.p.alcance(p)
        return self.a.todos(f"SELECT e.*, p.usuario, p.nombre persona, p.grupo, w.puerto compartida FROM escritorios e JOIN personas p ON p.id=e.dueno LEFT JOIN web_compartida w ON w.escritorio=e.id "
                            f"WHERE e.estado<>'papelera' AND {donde} AND {alcanza} ORDER BY p.nombre, e.nombre LIMIT 400", *args, *mas)

    @con_clave("lectura")
    async def clase(self, r):
        """Cómo entrar en los escritorios de un grupo o de un despliegue. En la dirección: tipo (grupo o despliegue) y valor (categoría/grupo, o el identificador)."""
        l = self.filas_clase(r)
        veces = {}
        for e in l:
            veces[self.nombre_ssh(e, e["usuario"])] = veces.get(self.nombre_ssh(e, e["usuario"]), 0) + 1
        return web.json_response({"ssh": self.permite(r[PERSONA], "ssh") and self.puerto_ssh, "web": self.permite(r[PERSONA], "web"), "escritorios": [
            {"id": e["id"], "nombre": e["nombre"], "persona": e["persona"], "usuario": e["usuario"], "grupo": e["grupo"], "estado": e["estado"], "compartida": e["compartida"], "linux": not e["so"].startswith("win"),
             "ssh": e["id"] if veces[self.nombre_ssh(e, e["usuario"])] > 1 else self.nombre_ssh(e, e["usuario"])} for e in l]})

    async def clase_escucha(self, r):
        """En cuáles de esos escritorios hay algo escuchando en un puerto."""
        if not self.permite(r[PERSONA], "web"):
            raise Problema("Aquí no se puede entrar así.", 403)
        puerto, turno = puerto_de(int(r.match_info["puerto"])), asyncio.Semaphore(6)

        async def uno(e):
            async with turno:
                try:
                    return e["id"], puerto in await self.tuneles.puertos(e)
                except Problema:
                    return e["id"], None
        return web.json_response(dict(await asyncio.gather(*(uno(e) for e in self.filas_clase(r) if e["estado"] == "listo" and not e["so"].startswith("win")))))

    async def compartir(self, r):
        """Deja, o deja de dejar, que cada clase vea la web de sus compañeros: escritorios, puerto (o null para quitarlo)."""
        d, p = await cuerpo(r), r[PERSONA]
        ids, puerto = d.get("escritorios"), d.get("puerto")
        if not isinstance(ids, list) or not 1 <= len(ids) <= 400 or not all(isinstance(i, str) for i in ids):
            raise Problema("Elige al menos un escritorio.")
        if puerto is not None:
            puerto_de(puerto)
            if not self.permite(p, "web"):
                raise Problema("Aquí no se puede entrar así.", 403)
        for i in set(ids):
            self.p.puede(p, self.a.escritorio(i))
        for i in set(ids):
            self.a.hacer("DELETE FROM web_compartida WHERE escritorio=?", i)
            if puerto is not None:
                self.a.hacer("INSERT INTO web_compartida VALUES(?,?,?,?)", i, puerto, p["id"], time.time())
        n = len(set(ids))
        self.p.anotar(r, (f"Permite ver a la clase la web de {n} escritorio" if puerto is not None else f"Deja de enseñar a la clase la web de {n} escritorio") + ("s" if n > 1 else ""))
        return web.json_response({"ok": True})

    async def companeros(self, r):
        """Webs de tu clase que tu docente deja ver."""
        return web.json_response(self.webs_de_companeros(r[PERSONA]))

    def webs_de_companeros(self, p):
        if p["rol"] != "alumno" or not self.permite(p, "web"):
            return []
        mios = sorted(permisos.grupos_de(self.a, p["id"]))
        return self.a.todos("SELECT e.id, e.nombre, e.estado, p.nombre persona, w.puerto FROM web_compartida w JOIN escritorios e ON e.id=w.escritorio JOIN personas p ON p.id=e.dueno "
                         f"WHERE e.estado<>'papelera' AND p.activa=1 AND ({' OR '.join([permisos.en_grupo()] * len(mios))}) AND p.id<>? ORDER BY p.nombre, e.nombre", *mios, p["id"]) if mios else []

    async def pagina(self, _):
        return web.FileResponse(WEB / "ver.html")

    # Administración
    async def ver_ajustes(self, r):
        """Si se puede entrar por SSH y ver las webs, y quién."""
        g = self.general()
        return web.json_response({q: {"activa": g[q], "puede": self.disponible(q), "quien": permisos.compartido_con(self.a, "entradas", q)} for q in QUE} |
                                 {"puerto_ssh": self.puerto_ssh, "puertos_web": [self.rango[0], self.rango[-1]] if self.rango else None, "cifrado": bool(self.p.tls), "delante": segura(r) and not r.secure, "nombre": self.nombre})

    async def ajustes(self, r):
        """Activa o desactiva la entrada por SSH y las webs (ssh, web) y elige quién las usa (quien: {ssh: […], web: […]})."""
        d, g = await cuerpo(r), self.general()
        pon, quien = {k: d[k] for k in QUE if k in d}, d.get("quien", {})
        if set(d) - {*QUE, "quien"} or any(type(x) is not bool for x in pon.values()) or not isinstance(quien, dict) or set(quien) - set(QUE):
            raise Problema("Petición no válida.")
        for q in pon:
            if pon[q] and not self.disponible(q):
                raise Problema("Falta indicar su puerto en el servicio del portal.", 409)
        async with self.cambio:
            for q, lista in quien.items():
                permisos.compartir(self.a, r[PERSONA], "entradas", q, lista)
            if pon:
                await self.aplicar({**g, **pon})
                self.a.ajustar("entradas", {**g, **pon})
        for q, si in pon.items():
            if si != g[q]:
                self.p.anotar(r, ("Activa " if si else "Desactiva ") + ("la entrada por SSH" if q == "ssh" else "ver las webs de los escritorios"))
        if quien:
            self.p.anotar(r, "Cambia quién puede entrar por SSH o ver webs")
        return web.json_response({"ok": True})

    async def aplicar(self, g):
        """Escucha solo lo que está activado."""
        if g["ssh"] and self.puerto_ssh and not self.puerta:
            puerta = Puerta(self)
            try:
                await puerta.abrir(self.donde, self.puerto_ssh, self.p.datos / "clave-ssh")
            except OSError:
                raise Problema(f"No se puede usar el puerto {self.puerto_ssh}: lo ocupa otro programa.", 409)
            self.puerta = puerta
        elif not g["ssh"] and self.puerta:
            puerta, self.puerta = self.puerta, None
            await puerta.cerrar()
        if g["web"] and self.rango and not self.webs:
            self.webs = Webs(self, self.donde, self.rango, self.nombre, self.p.tls and self.p.tls.ctx)
            await self.webs.abrir()
        elif not g["web"] and self.webs:
            webs, self.webs = self.webs, None
            await webs.cerrar()

    # Vida
    async def abrir(self):
        try:
            await self.aplicar(self.general())
        except Problema as err:                 # el portal arranca igualmente
            log.error("entradas: %s", err)

    async def cerrar(self):
        await self.aplicar({"ssh": False, "web": False})
        for i in list(self.tuneles.vivos):
            self.tuneles.cerrar(i)

    async def tarea(self):
        en_uso = {x.dentro["id"] for x in self.puerta.vivas if x.dentro} if self.puerta else set()
        if self.webs:
            await self.webs.repasar()
            en_uso |= self.webs.en_uso()
        self.tuneles.repasar(en_uso)

    def soltar(self, i):
        self.tuneles.cerrar(i)
        if self.webs:
            self.webs.cortar(i)
        for x in self.puerta.vivas if self.puerta else ():
            if x.dentro and x.dentro["id"] == i:
                self.echar(x, "El escritorio se ha parado.")

    def al_cambiar(self, e, antes):
        if antes == "listo" and e["estado"] != "listo":
            self.soltar(e["id"])

    def al_borrar(self, e):
        self.soltar(e["id"])
        self.tuneles.olvidar(e["id"])

    def al_cambiar_dueno(self, e, nuevo):
        self.soltar(e["id"])
        for h in self.webs.huecos.values() if self.webs else ():
            if h.escritorio == e["id"]:
                h.sena = secrets.token_hex(8)       # lo que dejó en los navegadores la web de quien lo tenía no es para quien lo recibe
        self.a.hacer("DELETE FROM web_compartida WHERE escritorio=?", e["id"])
        self.a.hacer("DELETE FROM web_puertos WHERE escritorio=?", e["id"])

    def al_mudar(self, de, a):
        self.a.hacer("UPDATE claves_ssh SET persona=? WHERE persona=?", a["id"], de["id"])
