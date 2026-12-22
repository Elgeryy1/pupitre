"""Redes de prácticas: quién las usa, qué tarjetas tiene cada escritorio y el proceso que las une (conmutador.py).

La tarjeta de internet sigue siendo cosa de escritorios.red y de motor.xml_red/xml_filtro; aquí solo se guarda su sitio en el orden."""
import hashlib, ipaddress, itertools, json, logging, pathlib, socket, subprocess, sys, threading, time
from xml.etree import ElementTree
from . import permisos
from .almacen import Problema, texto
from .conmutador import MAC_SERVICIO

log = logging.getLogger("vdi")
ESQUEMA = """
CREATE TABLE IF NOT EXISTS redes(
  id INTEGER PRIMARY KEY AUTOINCREMENT, nombre TEXT NOT NULL, clase TEXT NOT NULL CHECK(clase IN('grupo','personal')), dueno INTEGER NOT NULL,
  categoria TEXT NOT NULL, grupo TEXT NOT NULL DEFAULT '', rango TEXT NOT NULL, dhcp INTEGER NOT NULL DEFAULT 1, falsear INTEGER NOT NULL DEFAULT 0, creado REAL NOT NULL);
CREATE TABLE IF NOT EXISTS tarjetas(escritorio TEXT NOT NULL, red INTEGER NOT NULL, orden INTEGER NOT NULL, numero INTEGER NOT NULL, PRIMARY KEY(escritorio,red));
CREATE TABLE IF NOT EXISTS enchufes(puerto INTEGER PRIMARY KEY, escritorio TEXT NOT NULL, red INTEGER NOT NULL, mac TEXT NOT NULL);
"""
# Las redes que ya existían siguen sin proteger: puede haber prácticas a medias que cuenten con ello.
# mac: solo si la que le tocaba ya estaba cogida.
COLUMNAS = {"redes": {"proteger": "INTEGER NOT NULL DEFAULT 0"}, "tarjetas": {"mac": "TEXT NOT NULL DEFAULT ''"}}
PUERTOS = range(20000, 28000)           # por debajo de los que el sistema reparte solo
MAX_TARJETAS = 5
OCUPADAS = [ipaddress.ip_network(x) for x in ("10.77.0.0/24", "10.78.0.0/16", "10.0.2.0/24")]    # internet de los escritorios, acceso desde fuera y tarjeta de RDP
PRIVADAS = [ipaddress.ip_network(x) for x in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")]


def mac(identidad, red):
    h = hashlib.sha256(f"{identidad}/{red}".encode()).hexdigest()
    return "52:54:01:" + ":".join(h[i:i + 2] for i in (0, 2, 4))


def rango(valor):
    try:
        n = ipaddress.ip_network(str(valor).strip(), strict=True)
    except ValueError:
        raise Problema("Escribe un rango como 192.168.10.0/24.")
    if n.version != 4 or not 16 <= n.prefixlen <= 27 or not any(n.subnet_of(p) for p in PRIVADAS):
        raise Problema("El rango tiene que ser de direcciones privadas, entre /16 y /27.")
    if any(n.overlaps(o) for o in OCUPADAS):
        raise Problema("Ese rango ya lo usa Pupitre. Elige otro.")
    return n


def primero(n):         # las direcciones bajas quedan libres para ponerlas a mano
    return min(100, n.num_addresses // 3)


class Redes:
    def __init__(self, almacen):
        self.a, self.proceso, self.enviado, self.cerrojo, self.vivo = almacen, None, None, threading.RLock(), False
        self.cuenta, self.mbps = {}, lambda e: 200

    # Permisos
    def ver(self, persona, i):
        r = self.a.uno("SELECT * FROM redes WHERE id=?", i if type(i) is int else -1)
        if not r or not self.puede_usar(persona, r):
            raise Problema("Esa red no existe.", 404)
        return r

    def puede_usar(self, persona, r):
        return permisos.accesible(self.a, persona, "red", r["id"], r["dueno"]) or permisos.al_menos(persona, "docente") and permisos.alcanza(self.a, persona, r["dueno"])

    def gobierna(self, persona, r):
        return r["dueno"] == persona["id"] or permisos.al_menos(persona, "gestor") and permisos.alcanza(self.a, persona, r["dueno"])

    def suya(self, persona, i):
        r = self.ver(persona, i)
        if not self.gobierna(persona, r):
            raise Problema("Esa red es de otra persona.", 403)
        return r

    # Alta y cambios
    def propia(self, dueno):
        """La red personal, que nace la primera vez que hace falta."""
        r = self.a.uno("SELECT * FROM redes WHERE clase='personal' AND dueno=?", dueno)
        if not r:
            p = self.a.uno("SELECT * FROM personas WHERE id=?", dueno)
            i = self.a.hacer("INSERT INTO redes(nombre,clase,dueno,categoria,rango,creado) VALUES('Red personal','personal',?,?,'',?)", dueno, p["categoria"], time.time()).lastrowid
            self.a.hacer("UPDATE redes SET rango=? WHERE id=?", self.rango_libre(i), i)
            r = self.a.uno("SELECT * FROM redes WHERE id=?", i)
        return r

    @staticmethod
    def rango_libre(i):
        return f"10.{100 + i // 250 % 100}.{i % 250 + 1}.0/24"

    def crear(self, persona, d):
        nombre, grupo = texto(d.get("nombre"), "el nombre de la red", 40), d.get("grupo")
        categoria = d.get("categoria") or persona["categoria"] if persona["rol"] == "admin" else persona["categoria"]
        if not isinstance(grupo, str) or not self.a.uno("SELECT 1 FROM personas WHERE grupo=? AND grupo<>'' AND categoria=?", grupo, categoria) or (
                persona["rol"] == "docente" and not self.a.uno("SELECT 1 FROM docencia WHERE persona=? AND grupo=?", persona["id"], grupo)):
            raise Problema("Elige uno de tus grupos.")
        n = rango(d["rango"]) if d.get("rango") else None
        if self.a.uno("SELECT COUNT(*) n FROM redes WHERE clase='grupo' AND dueno=?", persona["id"])["n"] >= 60:
            raise Problema("Tienes demasiadas redes. Elimina las que ya no uses.", 409)
        i = self.a.hacer("INSERT INTO redes(nombre,clase,dueno,categoria,grupo,rango,dhcp,falsear,proteger,creado) VALUES(?,'grupo',?,?,?,'',?,?,?,?)", nombre, persona["id"],
                         categoria, grupo, int(d.get("dhcp") is not False), int(d.get("falsear") is True), int(d.get("proteger") is not False), time.time()).lastrowid
        self.a.hacer("UPDATE redes SET rango=? WHERE id=?", str(n) if n else self.rango_libre(i), i)
        self.a.hacer("INSERT INTO compartido VALUES('red',?,'grupo',?)", str(i), f"{categoria}/{grupo}")
        return self.a.uno("SELECT * FROM redes WHERE id=?", i)

    def cambiar(self, r, d):
        nombre = r["nombre"] if r["clase"] == "personal" else texto(d.get("nombre", r["nombre"]), "el nombre de la red", 40)
        n = ipaddress.ip_network(r["rango"]) if d.get("rango") in (None, "", r["rango"]) else rango(d["rango"])     # uno de antes puede estar ya reservado
        if str(n) != r["rango"]:
            en = self.a.todos("SELECT escritorio FROM tarjetas WHERE red=? ORDER BY numero", r["id"])
            if len(en) > n.num_addresses - 3 - primero(n):
                raise Problema("En ese rango no caben los escritorios que ya están conectados.", 409)
            for k, x in enumerate(en):
                self.a.hacer("UPDATE tarjetas SET numero=? WHERE red=? AND escritorio=?", primero(n) + k, r["id"], x["escritorio"])
        self.a.hacer("UPDATE redes SET nombre=?, rango=?, dhcp=?, falsear=?, proteger=? WHERE id=?", nombre, str(n), *(int(bool(d.get(k, r[k]))) for k in ("dhcp", "falsear", "proteger")), r["id"])
        self.sincronizar()

    def borrar(self, r):
        for t in ("tarjetas", "enchufes"):
            self.a.hacer(f"DELETE FROM {t} WHERE red=?", r["id"])
        self.a.hacer("DELETE FROM compartido WHERE tipo='red' AND objeto=?", str(r["id"]))
        self.a.hacer("DELETE FROM redes WHERE id=?", r["id"])
        self.sincronizar()

    def olvidar_escritorio(self, i):
        self.a.hacer("DELETE FROM tarjetas WHERE escritorio=?", i)
        self.a.hacer("DELETE FROM enchufes WHERE escritorio=?", i)

    def limpiar(self):
        """Redes y tarjetas de quien ya no está."""
        for r in self.a.todos("SELECT r.id FROM redes r LEFT JOIN personas p ON p.id=r.dueno WHERE p.id IS NULL"):
            self.borrar(r)

    # Tarjetas de un escritorio
    def lista(self, e):
        l = [{"red": x["red"], "nombre": x["nombre"], "clase": x["clase"], "orden": x["orden"], "ip": self.ip(x), "mac": x["mac"] or mac(e["uuid"], x["red"])}
             for x in self.a.todos("SELECT t.*, r.nombre, r.clase, r.rango, r.dhcp FROM tarjetas t JOIN redes r ON r.id=t.red WHERE t.escritorio=?", e["id"])]
        if e["red"] == "internet":
            l.append({"red": 0, "nombre": "Internet", "clase": "internet", "orden": e["red_sitio"], "ip": "", "mac": ""})
        return sorted(l, key=lambda x: (x["orden"], x["red"]))

    @staticmethod
    def ip(x):
        return str(ipaddress.ip_network(x["rango"])[x["numero"]]) if x["dhcp"] else ""

    def choque(self, i):
        """Aviso si un escritorio tiene dos redes con las mismas direcciones: el sistema de dentro manda todo por una y la otra parece rota."""
        l = [(f"«{x['nombre']}»", ipaddress.ip_network(x["rango"])) for x in
             self.a.todos("SELECT r.nombre, r.rango FROM tarjetas t JOIN redes r ON r.id=t.red WHERE t.escritorio=? ORDER BY t.orden", i)]
        for (a, n), (b, o) in itertools.combinations(l, 2):
            if n.overlaps(o):
                return f"{a} y {b} usan las mismas direcciones: en un mismo escritorio solo funcionará una. Cambia el rango de una de las dos."
        for a, n in l:
            if any(n.overlaps(o) for o in OCUPADAS):
                return f"El rango de {a} también lo usa Pupitre por dentro y puede fallar. Cámbialo."

    def chocan(self, ids):
        """Lo mismo para muchos escritorios a la vez, en una frase. Vacío si no hay nada que avisar."""
        l = [c for c in map(self.choque, ids) if c]
        return l[0] if len(l) == 1 else f"En {len(l)} escritorios. {l[0]}" if l else ""

    def conectar(self, e, red):
        """Añade el escritorio a una red. Vale desde el siguiente encendido."""
        if self.a.uno("SELECT 1 FROM tarjetas WHERE escritorio=? AND red=?", e["id"], red["id"]):
            return False
        if red["clase"] == "personal" and red["dueno"] != e["dueno"]:
            raise Problema("Una red personal solo sirve para los escritorios de su dueño.")
        n, usados = ipaddress.ip_network(red["rango"]), {x["numero"] for x in self.a.todos("SELECT numero FROM tarjetas WHERE red=?", red["id"])}
        numero = next((k for k in range(primero(n), n.num_addresses - 2) if k not in usados), None)
        if numero is None:
            raise Problema("No quedan direcciones en esa red.", 409)
        orden = max([x["orden"] for x in self.lista(e)] + [0]) + 1
        if len(self.lista(e)) >= MAX_TARJETAS:
            raise Problema(f"Un escritorio admite {MAX_TARJETAS} conexiones como mucho.")
        self.a.hacer("INSERT INTO tarjetas(escritorio,red,orden,numero,mac) VALUES(?,?,?,?,?)", e["id"], red["id"], orden, numero, self.mac_libre(e, red["id"]))
        return True

    def mac_libre(self, e, red):
        """Vacío si le vale la de siempre, que sale de su identificador; otra si ya la usa alguien en esa red o el propio escritorio."""
        usadas = {MAC_SERVICIO.hex(":")} | {x["mac"] or mac(x["uuid"], x["red"]) for x in self.a.todos(
            "SELECT t.red, t.mac, e.uuid FROM tarjetas t JOIN escritorios e ON e.id=t.escritorio WHERE t.red=? OR t.escritorio=?", red, e["id"])}
        if mac(e["uuid"], red) not in usadas:
            return ""
        return next(m for k in itertools.count(1) if (m := mac(e["uuid"], f"{red}/{k}")) not in usadas)

    def desconectar(self, e, red):
        """Quita la red. Si está en marcha, el cable se corta ya."""
        for t in ("tarjetas", "enchufes"):
            self.a.hacer(f"DELETE FROM {t} WHERE escritorio=? AND red=?", e["id"], red)

    def ordenar(self, persona, e, ids):
        """Deja exactamente esas conexiones y en ese orden. 0 es internet."""
        if not isinstance(ids, list) or not all(type(x) is int for x in ids) or len(set(ids)) != len(ids) or len(ids) > MAX_TARJETAS:
            raise Problema(f"Elige hasta {MAX_TARJETAS} redes distintas.")
        tenia = {x["red"] for x in self.lista(e)}
        ajeno = persona["rol"] == "alumno" and e["creador"] != persona["id"]
        if ajeno and (e["red"] == "aislada" or 0 not in ids):
            raise Problema("Quien te dio este escritorio decide si tiene internet. Pídele el cambio.", 403)
        redes = [self.ver(persona, x) for x in ids if x and x not in tenia]
        with self.a.cerrojo:
            for x in tenia - set(ids) - {0}:
                self.desconectar(e, x)
            for r in redes:
                self.conectar(e, r)
            for k, x in enumerate(ids):
                self.a.hacer("UPDATE tarjetas SET orden=? WHERE escritorio=? AND red=?", k, e["id"], x)
            self.a.hacer("UPDATE escritorios SET red=?, red_sitio=? WHERE id=?", "internet" if 0 in ids else "aislada", ids.index(0) if 0 in ids else 0, e["id"])
        self.sincronizar()

    # Encendido: se llama desde otro hilo, justo antes de crear el dominio
    def puerto_libre(self):
        usados = {x["puerto"] for x in self.a.todos("SELECT puerto FROM enchufes")} | {self.a.ajuste("conmutador")}
        for p in PUERTOS:
            if p not in usados:
                try:
                    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                        s.bind(("127.0.0.1", p))
                    return p
                except OSError:
                    continue
        raise Problema("No quedan puertos para las redes de prácticas.")

    def dominio(self, e, raiz):
        aparatos, l = raiz.find("devices"), self.lista(e)
        if all(x["red"] == 0 for x in l):
            return
        internet = next((x for x in aparatos.findall("interface") if x.get("type") == "network"), None)
        sitio = list(aparatos).index(internet) if internet is not None else len(list(aparatos))
        if internet is not None:
            aparatos.remove(internet)
        ver = e.get("solo_ver")
        with self.a.cerrojo:
            if not ver:
                self.a.hacer("DELETE FROM enchufes WHERE escritorio=?", e["id"])
            for x in l:
                if x["red"] == 0:
                    nodo = internet
                else:
                    puerto = 0 if ver else self.puerto_libre()
                    if not ver:
                        self.a.hacer("INSERT INTO enchufes VALUES(?,?,?,?)", puerto, e["id"], x["red"], x["mac"])
                    nodo = ElementTree.Element("interface", type="udp")
                    ElementTree.SubElement(nodo, "mac", address=x["mac"])
                    s = ElementTree.SubElement(nodo, "source", address="127.0.0.1", port=str(self.a.ajuste("conmutador")))
                    ElementTree.SubElement(s, "local", address="127.0.0.1", port=str(puerto))
                    ElementTree.SubElement(nodo, "model", type=e.get("tarjeta_red") or "virtio")
                if nodo is not None:
                    aparatos.insert(sitio, nodo)
                    sitio += 1
        if not ver:
            self.sincronizar()

    def apagado(self, i):
        if self.a.hacer("DELETE FROM enchufes WHERE escritorio=?", i).rowcount:
            self.sincronizar()

    # El proceso que une las tarjetas
    def abrir(self):
        with self.cerrojo:
            quiere = self.a.ajuste("conmutador", 0) or next(p for p in PUERTOS if self._libre(p))
            self.proceso = subprocess.Popen([sys.executable, "-m", "vdi.conmutador", str(quiere)], cwd=pathlib.Path(__file__).resolve().parents[1],
                                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, close_fds=True)
            puerto = json.loads(self.proceso.stdout.readline())["puerto"]
            if puerto != self.a.ajuste("conmutador"):
                self.a.ajustar("conmutador", puerto)
                for x in self.a.todos("SELECT DISTINCT escritorio FROM enchufes"):      # se arrancaron contra el puerto de antes
                    self.a.hacer("UPDATE escritorios SET aviso='Para e inicia el escritorio para recuperar la red de prácticas.' WHERE id=?", x["escritorio"])
            self.enviado, self.vivo = None, True
            threading.Thread(target=self._leer, args=(self.proceso,), daemon=True).start()
        self.sincronizar()

    @staticmethod
    def _libre(p):
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            try:
                s.bind(("127.0.0.1", p))
                return True
            except OSError:
                return False

    def _leer(self, proceso):
        with proceso.stdout:
            for linea in proceso.stdout:
                d = json.loads(linea)
                if "cuenta" in d:
                    self.cuenta = {int(k): v for k, v in d["cuenta"].items()}
                else:
                    log.error("conmutador: %s", d)

    def configuracion(self):
        redes, tarjetas = {}, []
        for x in self.a.todos("SELECT n.puerto, n.mac, n.escritorio, r.*, t.numero FROM enchufes n JOIN redes r ON r.id=n.red JOIN tarjetas t ON t.red=n.red AND t.escritorio=n.escritorio"):
            n = ipaddress.ip_network(x["rango"])
            if x["id"] not in redes:
                redes[x["id"]] = {"id": x["id"], "falsear": bool(x["falsear"]), "servidor": str(n[-2]) if x["dhcp"] else None, "prefijo": n.prefixlen, "dadas": self.dadas(x, n)}
            tarjetas.append({"puerto": x["puerto"], "red": x["id"], "mac": x["mac"], "ip": self.ip(x) or None, "mbps": self.mbps(x["escritorio"])})
        return {"redes": list(redes.values()), "tarjetas": tarjetas}

    def dadas(self, r, n):
        """Direcciones que solo puede usar su tarjeta, también si está parada, y la del propio servicio. Sin protección, ninguna."""
        return [str(n[k]) for k in [-2, *(x["numero"] for x in self.a.todos("SELECT numero FROM tarjetas WHERE red=? ORDER BY numero", r["id"]))]] if r["proteger"] and r["dhcp"] else []

    def sincronizar(self):
        with self.cerrojo:
            if not self.vivo:
                return
            linea = json.dumps(self.configuracion())
            if linea != self.enviado:
                self.mandar(linea)
                self.enviado = linea

    def mandar(self, linea):
        try:
            self.proceso.stdin.write(linea + "\n")
            self.proceso.stdin.flush()
        except (OSError, ValueError):
            log.warning("el conmutador no responde")

    def vigilar(self):
        """Si el proceso ha muerto, vuelve con el mismo puerto: los escritorios en marcha recuperan la red solos."""
        if self.vivo and self.proceso.poll() is not None:
            log.error("el conmutador ha terminado (%s); se vuelve a iniciar", self.proceso.returncode)
            self.abrir()

    def cerrar(self):
        with self.cerrojo:
            self.vivo = False
            if self.proceso:
                self.proceso.stdin.close()
                try:
                    self.proceso.wait(3)
                except subprocess.TimeoutExpired:
                    self.proceso.kill()
