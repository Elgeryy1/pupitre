"""Redes de prácticas, límites, reservas, horarios y servidor con el motor simulado. El conmutador sí es el de verdad, con zócalos locales."""
import asyncio, datetime, socket, struct, time, unittest, uuid
from unittest import mock
from xml.etree import ElementTree
from pruebas.test_portal import Caso as Base
from vdi import conmutador, limites, motor, redes, reservas, servidor
from vdi.almacen import Problema

DIFUSION = b"\xff" * 6


class Conmuta(unittest.TestCase):
    def setUp(self):
        self.c = conmutador.Conmutador(0)
        self.p = {}
        for n in "abcd":
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); s.bind(("127.0.0.1", 0)); s.settimeout(0.05); self.p[n] = s
            self.addCleanup(s.close)
        self.addCleanup(self.c.s.close)
        self.c.s.settimeout(0.2)
        self.poner()

    def ip(self, n): return f"10.100.1.{100 + ord(n)}"

    def poner(self, falsear=False, mbps=100, quitar="", dadas=()):
        self.c.poner({"redes": [{"id": 1, "falsear": falsear, "servidor": "10.100.1.254", "prefijo": 24, "dadas": dadas}, {"id": 2, "falsear": falsear, "servidor": None, "prefijo": 24}],
                      "tarjetas": [{"puerto": self.p[n].getsockname()[1], "red": 1 if n in "abd" else 2, "mac": self.mac(n).hex(":"), "ip": self.ip(n) if n in "abd" else None, "mbps": mbps}
                                   for n in "abcd" if n not in quitar]})

    def mac(self, n): return bytes.fromhex("5254010000") + n.encode()

    def manda(self, de, a, carga=b"hola", origen=None, tipo=b"\x88\xb5"):
        trama = a + (origen or self.mac(de)) + tipo + carga
        self.p[de].sendto(trama, self.c.s.getsockname())
        t, x = self.c.s.recvfrom(65535); self.c.tratar(t, x[1])
        return trama

    def oye(self, n):
        try: return self.p[n].recv(65535)
        except TimeoutError: return None

    def test_cada_red_por_su_lado(self):
        t = self.manda("a", DIFUSION)
        self.assertEqual([self.oye(n) for n in "abcd"], [None, t, None, t])         # c está en otra red
        t = self.manda("a", self.mac("b"))
        self.assertEqual([self.oye(n) for n in "bcd"], [t, None, None])             # d no ve lo que no es suyo
        self.manda("a", self.mac("c"))
        self.assertIsNone(self.oye("c"))
        self.manda("c", DIFUSION)
        self.assertEqual([self.oye(n) for n in "abd"], [None] * 3)

    def test_puerto_desconocido(self):
        self.poner(quitar="a")
        self.manda("a", DIFUSION)
        self.assertIsNone(self.oye("b"))

    def test_mac_falseada_solo_si_la_red_lo_permite(self):
        falsa = bytes.fromhex("020000000099")
        self.manda("a", DIFUSION, origen=falsa); self.assertIsNone(self.oye("b"))
        self.poner(falsear=True)
        t = self.manda("a", DIFUSION, origen=falsa); self.assertEqual((self.oye("b"), self.oye("d")), (t, t))
        t = self.manda("b", falsa); self.assertEqual((self.oye("a"), self.oye("d")), (t, None))     # la ha aprendido
        self.poner(falsear=False)
        self.manda("b", falsa); self.assertIsNone(self.oye("a"))

    def test_inventar_direcciones_no_estorba_a_otras_redes(self):
        self.poner(falsear=True)
        t = self.c.tarjetas[self.p["a"].getsockname()[1]]
        for k in range(21000):
            t.cupo = 10                                     # el tope de tramas por segundo es otra prueba
            self.c.aprender(t, b"\2\0" + struct.pack("!I", k), time.monotonic())
        self.assertEqual((len(t.aprendidas), len(self.c.aprendidas)), (conmutador.APRENDE, conmutador.APRENDE))
        falsa = bytes.fromhex("020000000099")
        x = self.manda("d", DIFUSION, origen=falsa); self.assertEqual((self.oye("a"), self.oye("b")), (x, x))
        x = self.manda("a", falsa); self.assertEqual((self.oye("d"), self.oye("b")), (x, None))       # se sigue aprendiendo

    def test_lo_aprendido_caduca_y_vuelve_a_su_duena(self):
        self.poner(falsear=True)
        falsa = bytes.fromhex("020000000099")
        self.manda("a", DIFUSION, origen=falsa); self.oye("b"), self.oye("d")
        self.c.tarjetas[self.p["a"].getsockname()[1]].aprendidas[falsa] -= conmutador.CADUCA + 1
        x = self.manda("b", falsa); self.assertEqual((self.oye("a"), self.oye("d")), (x, x))          # no se sabe dónde está: a todas
        self.assertEqual(self.c.aprendidas, {})
        self.manda("a", DIFUSION, origen=self.mac("b")); self.oye("b"), self.oye("d")                 # «a» se pone la MAC de «b»
        x = self.manda("d", self.mac("b")); self.assertEqual((self.oye("a"), self.oye("b")), (x, None))
        self.manda("b", DIFUSION); self.oye("a"), self.oye("d")                                       # y «b» la recupera al hablar
        x = self.manda("d", self.mac("b")); self.assertEqual((self.oye("a"), self.oye("b")), (None, x))
        self.manda("a", DIFUSION, origen=falsa); self.poner(falsear=True)
        self.assertEqual(list(self.c.aprendidas), [(1, falsa)])                                       # un cambio de redes no la olvida
        self.poner(falsear=False); self.assertEqual(self.c.aprendidas, {})

    def test_nadie_usa_la_direccion_de_otro(self):
        b4 = lambda ip: bytes(map(int, ip.split(".")))
        arp = lambda ip, que=2: b"\0\1\x08\0\6\4\0" + bytes([que]) + self.mac("a") + b4(ip) + self.mac("b") + b4("10.100.1.5")
        def ip(de, proto=17, puertos=(5000, 5000), opciones=b"", trozo=b"\0\0"):
            x = conmutador.ipv4(b4(de), b"\xff" * 4, proto, struct.pack("!HHHH", *puertos, 8, 0))
            return bytes([0x45 + len(opciones) // 4]) + x[1:6] + trozo + x[8:20] + opciones + x[20:]
        A, I = b"\x08\x06", b"\x08\0"
        malas = {"ARP de otro": (A, arp(self.ip("b"))), "pregunta ARP": (A, arp(self.ip("b"), 1)), "ARP del servicio": (A, arp("10.100.1.254")), "ARP de uno parado": (A, arp("10.100.1.120")),
                 "IP de otro": (I, ip(self.ip("b"))), "TCP": (I, ip(self.ip("b"), 6)), "un trozo": (I, ip(self.ip("b"), trozo=b"\0\5")),
                 "reparte DHCP": (I, ip("10.100.1.5", puertos=(67, 68))), "desde otro puerto": (I, ip("10.100.1.5", puertos=(6767, 68))), "con opciones": (I, ip("10.100.1.5", puertos=(67, 68), opciones=b"\1" * 8)),
                 "primer trozo": (I, ip("10.100.1.5", puertos=(67, 68), trozo=b"\x20\0"))}
        for k, (t, x) in list(malas.items()):       # escondidas donde el que recibe no mira
            malas[k + ", VLAN 0"] = (b"\x81\0", b"\xe0\0" + t + x)
            malas[k + ", VLAN 0 dos veces"] = (b"\x88\xa8", b"\0\0\x81\0\0\0" + t + x)
            malas[k + ", SNAP"] = (struct.pack("!H", len(x) + 8), b"\xaa\xaa\3\0\0\0" + t + x)
        buenas = {"su ARP": (A, arp(self.ip("a"))), "a mano": (A, arp("10.100.1.5")), "¿está libre?": (A, arp("0.0.0.0", 1)), "su IP": (I, ip(self.ip("a"))), "IP a mano": (I, ip("10.100.1.5")),
                  "enruta desde otra red": (I, ip("192.168.7.9", 6)), "otra VLAN": (b"\x81\0", b"\0\7" + A + arp(self.ip("b"))), "puerto 68 en TCP": (I, ip("10.100.1.5", 6, (67, 68))),
                  "trozo que no es el primero": (I, ip("10.100.1.5", puertos=(67, 68), trozo=b"\0\5")), "IPv6": (b"\x86\xdd", b"\x60" + b"\0" * 60)}
        dadas = [self.ip(n) for n in "abd"] + ["10.100.1.254", "10.100.1.120"]
        self.poner(dadas=dadas)
        for k, (t, x) in malas.items():
            with self.subTest(k): self.manda("a", DIFUSION, x, tipo=t); self.assertIsNone(self.oye("b"))
        for k, (t, x) in buenas.items():
            with self.subTest(k): x = self.manda("a", DIFUSION, x, tipo=t); self.assertEqual(self.oye("b"), x)
        self.manda("a", DIFUSION, self.dhcp(1), tipo=I); self.assertEqual(self.oye("a")[42 + 242], 2)       # lo nuestro sigue
        self.poner()                                                                                         # sin proteger, todo pasa
        for k, (t, x) in malas.items():
            with self.subTest(k): x = self.manda("a", DIFUSION, x, tipo=t); self.assertEqual(self.oye("b"), x)
        self.poner(dadas=dadas)
        for corta in range(40): self.c.tratar(DIFUSION + self.mac("a") + (I + ip(self.ip("b")))[:corta], self.p["a"].getsockname()[1])

    def test_topes(self):
        t = lambda n: self.c.tarjetas[self.p[n].getsockname()[1]]
        self.poner(quitar="a"); self.poner(mbps=1)          # 1 Mbit/s: la ráfaga es de un cuarto de segundo, 31 kB
        for _ in range(60): self.manda("a", self.mac("b"), b"x" * 1400)
        self.assertTrue(20 <= t("a").tramas <= 30, t("a").tramas)
        self.poner(quitar="d"); self.poner()
        for _ in range(600): self.manda("d", DIFUSION)
        self.assertTrue(400 <= t("d").tramas < 500, t("d").tramas)     # una tormenta de difusión no llega a las demás

    def test_tramas_rotas(self):
        for t in (b"", b"x" * 13, DIFUSION + self.mac("a") + b"\x08\0" + b"\x4f" * 30, DIFUSION + self.mac("a") + b"\x08\x06"):
            self.c.tratar(t, self.p["a"].getsockname()[1])

    def dhcp(self, tipo, pide=b"", servidor=b""):
        b = b"\1\1\6\0" + b"ABCD" + b"\0" * 20 + self.mac("a") + b"\0" * 202 + b"\x63\x82\x53\x63" + bytes((53, 1, tipo)) + pide + servidor + b"\xff"
        return conmutador.ipv4(b"\0" * 4, b"\xff" * 4, 17, struct.pack("!HHHH", 68, 67, 8 + len(b), 0) + b)

    def test_dhcp(self):
        self.manda("a", DIFUSION, self.dhcp(1), tipo=b"\x08\0")
        r = self.oye("a")
        self.assertIsNone(self.oye("b"))                    # la respuesta es solo para quien pregunta
        b = r[42:]
        self.assertEqual((b[0], b[4:8], b[16:20], b[242]), (2, b"ABCD", bytes((10, 100, 1, 197)), 2))
        self.assertEqual(conmutador.suma(r[14:34]), 0)
        self.assertNotIn(bytes((3, 4, 10, 100)), b[240:])   # sin puerta de enlace
        self.manda("a", DIFUSION, self.dhcp(3, b"\x32\4" + bytes((10, 100, 1, 197))), tipo=b"\x08\0"); self.assertEqual(self.oye("a")[42 + 242], 5)
        self.manda("a", DIFUSION, self.dhcp(3, b"\x32\4" + bytes((10, 100, 1, 5))), tipo=b"\x08\0"); self.assertEqual(self.oye("a")[42 + 242], 6)
        t = self.manda("a", DIFUSION, self.dhcp(3, servidor=b"\x36\4" + bytes((10, 100, 1, 1))), tipo=b"\x08\0")
        self.assertEqual((self.oye("a"), self.oye("b")), (None, t))         # va dirigida a otro servidor, uno montado en clase


class Caso(Base):
    locals().update({n: None for n in dir(Base) if n.startswith("test_")})      # las del portal ya corren en su archivo

    async def asyncSetUp(self):
        await super().asyncSetUp()
        await self.configurar()
        self.r = self.p.por_nombre["recursos"]
        self.ana, self.ana_id = await self.alumno_listo("ana")
        self.eva, self.eva_id = await self.alumno_listo("eva")

    async def docente(self, usuario, *grupos):
        _, d = await self.ped(self.admin, "POST", "personas", dict(usuario=usuario, nombre=usuario.title(), grupo="", rol="docente"))
        c = await self.cliente()
        await self.ped(c, "POST", "entrar", dict(usuario=usuario, clave=d["clave"])); await self.ped(c, "POST", "clave", dict(actual=d["clave"], nueva="mi clave propia"))
        for g in grupos: self.p.a.hacer("INSERT INTO docencia VALUES(?,?)", d["id"], g)
        return c, d["id"]

    def dom(self, i):
        e = self.p.a.escritorio(i)
        raiz = ElementTree.fromstring(motor.xml_dominio(e, "x", "/d", "/b"))
        self.r.dominio(e, raiz)
        return raiz

    async def bien(self, *a):
        s, d = await self.ped(*a)
        self.assertIn(s, (200, 201), d)
        return d

    async def mal(self, codigo, *a):
        s, d = await self.ped(*a)
        self.assertEqual(s, codigo, d)
        return d["error"]


class RedesDePracticas(Caso):
    async def test_red_de_grupo(self):
        leo, _ = await self.docente("leo", "G"); mia, _ = await self.docente("mia")
        await self.mal(403, self.ana, "POST", "redes", dict(nombre="R", grupo="G"))
        await self.mal(400, mia, "POST", "redes", dict(nombre="R", grupo="G"))
        for rango in ("8.8.8.0/24", "10.77.0.0/16", "192.168.1.5/24", "10.0.0.0/8", "fd00::/64", "x"):
            await self.mal(400, leo, "POST", "redes", dict(nombre="R", grupo="G", rango=rango))
        n = (await self.bien(leo, "POST", "redes", dict(nombre="Cliente y servidor", grupo="G", rango="192.168.10.0/24")))["id"]
        a, b = await self.crear(self.ana_id, encender=False), await self.crear(self.eva_id, encender=False)
        await self.mal(404, mia, "POST", f"redes/{n}/conectar", dict(grupo="general/G"))
        self.assertEqual((await self.bien(leo, "POST", f"redes/{n}/conectar", dict(grupo="general/G")))["hechos"], 2)
        self.assertEqual((await self.bien(leo, "POST", f"redes/{n}/conectar", dict(grupo="general/G")))["hechos"], 0)
        l = (await self.bien(leo, "GET", "redes"))[0]
        self.assertEqual([x["ip"] for x in l["escritorios"]], ["192.168.10.85", "192.168.10.86"])
        self.assertEqual(await self.bien(mia, "GET", "redes"), [])
        i = self.dom(a).findall("devices/interface")
        self.assertEqual([x.get("type") for x in i], ["network", "udp"])
        self.assertEqual(i[1].find("source").get("address"), "127.0.0.1")
        self.assertEqual(i[1].find("source/local").get("address"), "127.0.0.1")
        self.assertIsNotNone(i[0].find("filterref")); self.assertEqual(i[0].find("port").get("isolated"), "yes")
        self.assertEqual(len(self.r.redes.configuracion()["tarjetas"]), 1)
        # Otro orden, y sin internet
        await self.bien(leo, "POST", f"recursos/escritorio/{a}/redes", dict(redes=[n, 0]))
        self.assertEqual([x.get("type") for x in self.dom(a).findall("devices/interface")], ["udp", "network"])
        await self.bien(leo, "POST", f"recursos/escritorio/{a}/redes", dict(redes=[n]))
        self.assertEqual([x.get("type") for x in self.dom(a).findall("devices/interface")], ["udp"])
        self.assertEqual(self.p.a.escritorio(a)["red"], "aislada")
        await self.mal(403, self.ana, "POST", f"recursos/escritorio/{a}/redes", dict(redes=[0, n]))        # no se da internet a sí misma
        await self.mal(404, self.ana, "POST", f"recursos/escritorio/{b}/redes", dict(redes=[0]))
        await self.bien(leo, "DELETE", f"redes/{n}")
        self.assertEqual(self.r.redes.configuracion(), {"redes": [], "tarjetas": []})
        self.assertEqual(self.p.a.todos("SELECT * FROM compartido WHERE tipo='red'"), [])

    async def test_proteccion_de_direcciones(self):
        leo, _ = await self.docente("leo", "G")
        n = (await self.bien(leo, "POST", "redes", dict(nombre="R", grupo="G", rango="192.168.10.0/24")))["id"]
        a, b = await self.crear(self.ana_id, encender=False), await self.crear(self.eva_id, encender=False)
        await self.bien(leo, "POST", f"redes/{n}/conectar", dict(grupo="general/G")); self.dom(a)
        dadas = lambda: self.r.redes.configuracion()["redes"][0]["dadas"]
        self.assertEqual(dadas(), ["192.168.10.254", "192.168.10.85", "192.168.10.86"])     # también la de quien está parado
        await self.bien(leo, "POST", f"redes/{n}", dict(proteger=False)); self.assertEqual(dadas(), [])
        await self.bien(leo, "POST", f"redes/{n}", dict(nombre="S")); self.assertEqual(dadas(), [])     # no se activa sola
        await self.bien(leo, "POST", f"redes/{n}", dict(proteger=True, dhcp=False)); self.assertEqual(dadas(), [])      # sin nuestro DHCP no hay nada que guardar
        self.assertTrue((await self.bien(leo, "GET", "redes"))[0]["proteger"])
        self.assertEqual(self.r.redes.propia(self.ana_id)["proteger"], 0)                       # en la suya, cada cual hace lo que quiera

    async def test_rangos_repetidos(self):
        leo, _ = await self.docente("leo", "G")
        red = lambda **x: self.bien(leo, "POST", "redes", dict(dict(nombre="R", grupo="G"), **x))
        for rango in ("10.0.2.0/24", "10.0.0.0/16"): await self.mal(400, leo, "POST", "redes", dict(nombre="R", grupo="G", rango=rango))
        a, b = await self.crear(self.ana_id, encender=False), await self.crear(self.eva_id, encender=False)
        n1, n2, n3 = [(await red(nombre=x, rango=r))["id"] for x, r in (("Uno", "192.168.10.0/24"), ("Dos", "192.168.0.0/16"), ("Tres", None))]
        self.assertEqual((await self.bien(leo, "POST", f"redes/{n1}/conectar", dict(grupo="general/G")))["aviso"], "")
        self.assertEqual((await self.bien(leo, "POST", f"redes/{n3}/conectar", dict(grupo="general/G")))["aviso"], "")
        x = (await self.bien(leo, "POST", f"redes/{n2}/conectar", dict(grupo="general/G")))["aviso"]      # avisa, pero se conecta: puede ser a propósito
        self.assertIn("En 2 escritorios", x); self.assertIn("«Uno» y «Dos»", x)
        self.assertIn("«Dos»", (await self.bien(leo, "GET", f"recursos/escritorio/{a}"))["choque"])
        self.assertEqual((await self.bien(leo, "POST", f"recursos/escritorio/{a}/redes", dict(redes=[0, n1, n3])))["aviso"], "")
        self.assertIn("«Uno» y «Dos»", (await self.bien(leo, "POST", f"recursos/escritorio/{a}/redes", dict(redes=[0, n1, n2])))["aviso"])
        self.assertEqual((await self.bien(leo, "POST", f"redes/{n2}", dict(rango="172.16.5.0/24")))["aviso"], "")
        self.assertIn("«Tres»", (await self.bien(leo, "POST", f"redes/{n3}", dict(rango="172.16.0.0/20")))["aviso"])
        # Una de antes que usaba el rango reservado se puede seguir editando, y se avisa
        self.p.a.hacer("UPDATE redes SET rango='10.0.2.0/24' WHERE id=?", n3)
        self.assertIn("Pupitre", (await self.bien(leo, "POST", f"redes/{n3}", dict(nombre="Vieja", rango="10.0.2.0/24")))["aviso"])
        self.assertEqual(self.r.redes.ver(self.p.a.uno("SELECT * FROM personas WHERE usuario='leo'"), n3)["nombre"], "Vieja")

    async def test_direcciones_mac_sin_repetir(self):
        leo, _ = await self.docente("leo", "G")
        repetido, otro = "abcdef00-0000-4000-8000-000000000001", "123456ff-0000-4000-8000-000000000002"
        # Los pares son el nombre corto y el identificador de cada uno; el segundo escritorio saca primero uno con la misma MAC
        salen = [uuid.UUID(x) for x in ("a1" * 16, repetido, "b2" * 16, repetido.replace("0001", "0009"), otro)]
        with mock.patch("vdi.almacen.uuid.uuid4", side_effect=salen):
            ids = [self.p.a.nuevo_escritorio(n, self.ana_id, "debian13xfce", 1024, 1, "internet", "vdi")["id"] for n in "AB"]
        self.assertEqual([self.p.a.escritorio(i)["uuid"] for i in ids], [repetido, otro])
        a, b = (self.p.a.escritorio(i) for i in ids)
        n, k = [(await self.bien(leo, "POST", "redes", dict(nombre=x, grupo="G")))["id"] for x in ("Uno", "Dos")]
        igual, de = "52:54:01:aa:aa:aa", redes.mac
        with mock.patch.object(redes, "mac", lambda u, r: de(u, r) if "/" in str(r) else igual):       # la misma para todos y en todas las redes
            for e in (a, b): self.r.redes.conectar(e, self.r.redes.ver(self.p.a.uno("SELECT * FROM personas WHERE usuario='leo'"), n))
            self.r.redes.conectar(a, self.r.redes.ver(self.p.a.uno("SELECT * FROM personas WHERE usuario='leo'"), k))
            macs = [x["mac"] for e in (a, b) for x in self.r.redes.lista(e) if x["red"]]
        self.assertEqual((macs[0], len(set(macs))), (igual, 3), macs)
        self.assertTrue(all(x.startswith("52:54:01:") for x in macs))
        self.assertEqual([x["mac"] for x in self.p.a.todos("SELECT mac FROM tarjetas ORDER BY rowid")][0], "")        # las de siempre no se apuntan

    async def test_red_personal(self):
        a, b = await self.crear(self.ana_id, encender=False), await self.crear(self.eva_id, encender=False)
        await self.bien(self.ana, "POST", f"recursos/escritorio/{a}/redes", dict(redes=[0, "personal"]))
        n = self.r.redes.propia(self.ana_id)["id"]
        await self.mal(404, self.eva, "POST", f"recursos/escritorio/{b}/redes", dict(redes=[0, n]))
        await self.mal(400, self.admin, "POST", f"recursos/escritorio/{b}/redes", dict(redes=[0, n]))      # ni siquiera quien administra las mezcla
        await self.bien(self.admin, "POST", "redes-personales", dict(grupo="general/G"))
        self.assertEqual(len({x["red"] for x in self.p.a.todos("SELECT red FROM tarjetas")}), 2)
        self.r.al_borrar_persona({"id": self.ana_id}, 1)        # aunque alguien herede, la red personal se va con su dueño
        self.assertIsNone(self.p.a.uno("SELECT 1 FROM redes WHERE dueno=?", self.ana_id))

    async def test_al_crear_y_al_borrar(self):
        self.p.a.ajustar("papelera", {"horas": 0})
        a = await self.crear(self.ana_id, red_practicas="personal")
        await self.hasta(a, "listo")
        self.dom(a)
        self.assertEqual(len(self.p.a.todos("SELECT * FROM enchufes")), 1)
        await self.ped(self.admin, "POST", f"escritorios/{a}/apagar", {}); await self.hasta(a, "apagado")
        self.assertEqual(self.p.a.todos("SELECT * FROM enchufes"), [])
        s, _ = await self.ped(self.ana, "POST", "escritorios", dict(nombre="E", plantilla="debian13xfce", ram=1024, cpu=1, red="internet", red_practicas="999"))
        self.assertEqual(s, 400)            # la plantilla no es suya: ni llega a la red
        await self.mal(404, self.admin, "POST", "escritorios", dict(nombre="E", dueno=self.ana_id, plantilla="debian13xfce", ram=1024, cpu=1, red="internet", red_practicas="999"))
        self.assertEqual(self.p.a.uno("SELECT COUNT(*) n FROM escritorios")["n"], 1)
        await self.ped(self.admin, "DELETE", f"escritorios/{a}")
        for _ in range(50):
            if not self.p.a.escritorio(a): break
            await asyncio.sleep(0.02)
        self.assertEqual(self.p.a.todos("SELECT * FROM tarjetas"), [])

    async def test_otro_programa_coge_el_puerto(self):
        """Entre mirar si un puerto está libre y que lo use QEMU, puede cogerlo cualquiera."""
        leo, _ = await self.docente("leo", "G")
        n = (await self.bien(leo, "POST", "redes", dict(nombre="R", grupo="G")))["id"]
        a = await self.crear(self.ana_id, encender=False); await self.bien(leo, "POST", f"redes/{n}/conectar", dict(escritorios=[a]))
        def falla(veces, error="can't bind ip=127.0.0.1 to socket: Address already in use"):
            vistos, ajenos = [], []
            def crear(x, _):
                vistos.append(int(ElementTree.fromstring(x).find("devices/interface/source/local").get("port")))
                if len(vistos) <= veces:
                    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); s.bind(("127.0.0.1", vistos[-1])); ajenos.append(s); self.addCleanup(s.close)
                    raise motor.libvirt.libvirtError(error)
            de_verdad = motor.Motor()
            with mock.patch.object(motor.Motor, "c", mock.Mock(createXML=crear)), mock.patch.object(motor.Motor, "dominio", lambda *_: None), mock.patch.object(de_verdad, "definicion", lambda e: self.dom(e["id"])):
                try: de_verdad.encender(self.p.a.escritorio(a))
                except motor.libvirt.libvirtError: return vistos, False
            return vistos, True
        await self.bien(leo, "POST", f"recursos/escritorio/{a}/redes", dict(redes=[n]))
        vistos, bien = falla(2)
        self.assertTrue(bien); self.assertEqual(len(set(vistos)), 3)
        self.assertEqual([x["puerto"] for x in self.p.a.todos("SELECT puerto FROM enchufes")], vistos[-1:])       # no queda ninguno a medias
        self.assertEqual([x["puerto"] for x in self.r.redes.configuracion()["tarjetas"]], vistos[-1:])
        vistos, bien = falla(9); self.assertEqual((len(vistos), bien), (3, False))          # no se insiste para siempre
        vistos, bien = falla(9, "no hay disco"); self.assertEqual((len(vistos), bien), (1, False))         # ni con otros fallos

    async def test_el_conmutador_vuelve(self):
        puerto = self.p.a.ajuste("conmutador")
        self.r.redes.proceso.kill(); self.r.redes.proceso.wait()
        self.r.redes.vigilar()
        self.assertIsNone(self.r.redes.proceso.poll()); self.assertEqual(self.p.a.ajuste("conmutador"), puerto)


class Topes(Caso):
    async def test_limites(self):
        a = await self.crear(self.ana_id, encender=False)
        d = self.dom(a)
        self.assertEqual(d.find("devices/interface/bandwidth/inbound").get("average"), str(200 * 125))
        self.assertEqual(d.findtext("devices/disk/iotune/read_bytes_sec"), "400000000")
        await self.bien(self.admin, "POST", "limites", dict(limites=dict(bajada=100)))
        await self.bien(self.admin, "POST", "limites", dict(categoria="general", limites=dict(bajada=40, lectura=0)))
        d = self.dom(a)
        self.assertEqual(d.find("devices/interface/bandwidth/inbound").get("average"), str(40 * 125)); self.assertIsNone(d.find("devices/disk/iotune/read_bytes_sec"))
        leo, _ = await self.docente("leo", "G")
        await self.mal(403, leo, "POST", "limites", dict(limites={}))
        await self.mal(403, leo, "POST", f"recursos/escritorio/{a}/limites", dict(limites=dict(bajada=500)))
        await self.mal(403, leo, "POST", f"recursos/escritorio/{a}/limites", dict(limites=dict(bajada=0)))
        await self.mal(403, self.ana, "POST", f"recursos/escritorio/{a}/limites", dict(limites=dict(bajada=1)))
        await self.bien(leo, "POST", f"recursos/escritorio/{a}/limites", dict(limites=dict(bajada=8)))
        self.assertEqual(self.dom(a).find("devices/interface/bandwidth/inbound").get("average"), "1000")
        await self.mal(400, self.admin, "POST", "limites", dict(limites=dict(bajada="mucho")))


class Reservar(Caso):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.leo, self.leo_id = await self.docente("leo", "G")
        self.lunes = datetime.datetime(2026, 10, 19, 8, 0)
        self.poner_hora(self.lunes)

    def poner_hora(self, d): self.r.reservas.reloj = d.timestamp

    def pet(self, **x): return {**dict(recurso="memoria", ambito="grupo", objeto="general/G", puestos=2, ram=2048, fecha="2026-10-19", desde="09:00", hasta="11:00", titulo="1A"), **x}

    async def test_memoria_de_una_clase(self):
        """6 GB en total; la clase aparta 4. Al resto le quedan 2."""
        await self.bien(self.leo, "POST", "reservas", self.pet())
        otro = [await self.crear(1, encender=False) for _ in range(2)]
        a, b = await self.crear(self.ana_id, encender=False), await self.crear(self.eva_id, encender=False)
        self.poner_hora(self.lunes.replace(hour=9, minute=30))
        await self.bien(self.admin, "POST", f"escritorios/{otro[0]}/encender", {}); await self.hasta(otro[0], "listo")
        self.assertIn("hasta las 11:00", await self.mal(409, self.admin, "POST", f"escritorios/{otro[1]}/encender", {}))
        for c, i in ((self.ana, a), (self.eva, b)):
            await self.bien(c, "POST", f"escritorios/{i}/encender", {}); await self.hasta(i, "listo")
        await self.mal(409, self.admin, "POST", f"escritorios/{otro[1]}/encender", {})
        await self.ped(self.ana, "POST", f"escritorios/{a}/apagar", {}); await self.hasta(a, "apagado")
        await self.mal(409, self.admin, "POST", f"escritorios/{otro[1]}/encender", {})       # lo que deja Ana sigue siendo de la clase
        self.poner_hora(self.lunes.replace(hour=11, minute=1))
        await self.bien(self.admin, "POST", f"escritorios/{otro[1]}/encender", {})

    async def test_se_aparta_un_poco_antes(self):
        await self.bien(self.leo, "POST", "reservas", self.pet(puestos=3))
        o = await self.crear(1, encender=False)
        self.poner_hora(self.lunes.replace(hour=8, minute=50))
        await self.mal(409, self.admin, "POST", f"escritorios/{o}/encender", {})
        self.poner_hora(self.lunes.replace(hour=8, minute=40))
        await self.bien(self.admin, "POST", f"escritorios/{o}/encender", {})

    async def test_hacer_sitio(self):
        _, tom = await self.docente("tom")
        o = await self.crear(tom); await self.hasta(o, "listo")
        self.assertEqual((await self.bien(self.leo, "POST", "reservas", self.pet(puestos=3, sitio=True)))["hechas"], 1)
        self.assertEqual(self.p.a.uno("SELECT sitio FROM reservas")["sitio"], 0)          # un docente no puede parar lo de otros
        await self.bien(self.leo, "DELETE", "reservas/1")
        await self.bien(self.admin, "POST", "reservas", self.pet(puestos=3, sitio=True))
        self.poner_hora(self.lunes.replace(hour=8, minute=50))
        self.assertEqual([x["id"] for x in self.r.reservas.estorban()], [o])
        self.p.s.mirando[o] = 1; self.assertEqual(self.r.reservas.estorban(), []); self.p.s.mirando[o] = 0
        self.r.reservas.reloj = lambda: self.lunes.replace(hour=9).timestamp()
        self.r.terminar()
        self.assertIn("con reserva", (await self.hasta(o, "apagado"))["aviso"])

    async def test_quien_se_esta_guardando_ya_deja_sitio(self):
        _, tom = await self.docente("tom")
        a, b = await self.crear(tom), await self.crear(tom); await self.hasta(a, "listo"); await self.hasta(b, "listo")
        await self.bien(self.admin, "POST", "reservas", self.pet(puestos=2, sitio=True))
        self.poner_hora(self.lunes.replace(hour=8, minute=50))
        self.assertEqual(len(self.r.reservas.estorban()), 1)
        self.p.s.marcar(a, "guardando")
        self.assertEqual(self.p.s.ram_en_uso(), 4096); self.assertEqual(self.r.reservas.estorban(), [])

    async def test_reglas(self):
        await self.mal(404, self.ana, "POST", "reservas", self.pet())
        self.assertIn("5 minutos y 8 horas", await self.mal(400, self.leo, "POST", "reservas", self.pet(hasta="18:00")))
        await self.mal(400, self.leo, "POST", "reservas", self.pet(desde="07:00", hasta="07:30"))
        await self.mal(400, self.leo, "POST", "reservas", self.pet(hasta="09:03"))
        await self.mal(400, self.leo, "POST", "reservas", self.pet(objeto="general/H"))
        await self.mal(409, self.leo, "POST", "reservas", self.pet(puestos=4))
        for malo in (dict(fecha="ayer"), dict(puestos="2"), dict(puestos=0), dict(objeto=[]), dict(recurso=3), dict(semanas=99), dict(titulo="x" * 80)):
            self.assertIn((await self.ped(self.leo, "POST", "reservas", self.pet(**malo)))[0], (400, 404), malo)
        i = (await self.bien(self.admin, "POST", "reglas", dict(nombre="Leo", prioridad=60, antelacion=120, duracion=60, maximo=1, con=[dict(con="persona", valor=str(self.leo_id))])))["id"]
        self.assertIn("2 horas de antelación", await self.mal(400, self.leo, "POST", "reservas", self.pet(hasta="10:00")))
        await self.bien(self.leo, "POST", "reservas", self.pet(desde="12:00", hasta="13:00"))
        self.assertIn("máximo", await self.mal(409, self.leo, "POST", "reservas", self.pet(desde="15:00", hasta="16:00")))
        await self.bien(self.admin, "DELETE", f"reglas/{i}")
        self.assertEqual(self.r.reservas.regla(self.p.a.uno("SELECT * FROM personas WHERE id=?", self.leo_id))["nombre"], "Profesorado")

    async def test_cada_semana_y_cambio_de_hora(self):
        self.assertEqual((await self.bien(self.leo, "POST", "reservas", self.pet(semanas=3)))["hechas"], 3)
        self.assertEqual([datetime.datetime.fromtimestamp(x["inicio"]).strftime("%d %H:%M") for x in self.p.a.todos("SELECT inicio FROM reservas ORDER BY inicio")], ["19 09:00", "26 09:00", "02 09:00"])
        self.assertIn("26/10", await self.mal(409, self.leo, "POST", "reservas", self.pet(fecha="2026-10-26", desde="10:00", hasta="12:00")))
        seg = self.p.a.todos("SELECT id FROM reservas ORDER BY inicio")[1]["id"]
        await self.bien(self.leo, "DELETE", f"reservas/{seg}?serie=1")
        self.assertEqual(self.p.a.uno("SELECT COUNT(*) n FROM reservas")["n"], 1)

    async def test_prioridad(self):
        mia, _ = await self.docente("mia", "G")
        await self.bien(self.leo, "POST", "reservas", self.pet())
        await self.mal(409, mia, "POST", "reservas", self.pet(puestos=2, desde="10:00", ambito="grupo", objeto="general/G"))
        i = await self.crear(1, encender=False, ram=4096)
        r = await self.bien(self.admin, "POST", "reservas", self.pet(ambito="escritorio", objeto=i, desde="10:00"))
        self.assertEqual(len(r["sustituye"]), 1); self.assertEqual(self.p.a.uno("SELECT COUNT(*) n FROM reservas")["n"], 1)
        await self.bien(self.admin, "POST", "reservas", self.pet(ambito="escritorio", objeto=i, desde="10:00", sustituir=True))
        self.assertEqual([x["ambito"] for x in self.p.a.todos("SELECT ambito FROM reservas")], ["escritorio"])
        d = await self.bien(self.leo, "GET", "estado")
        self.assertIn("más prioridad", d["recados"][0]["texto"])
        await self.bien(self.leo, "DELETE", f"recados/{d['recados'][0]['id']}")
        self.assertEqual((await self.bien(self.leo, "GET", "estado"))["recados"], [])

    async def test_licencias(self):
        n = (await self.bien(self.admin, "POST", "recursos", dict(nombre="AutoCAD", unidades=1, con=[dict(con="grupo", valor="general/G")])))["id"]
        await self.mal(403, self.leo, "POST", "recursos", dict(nombre="X", unidades=1))
        a, b = await self.crear(self.ana_id, encender=False), await self.crear(self.eva_id, encender=False)
        for c, i in ((self.ana, a), (self.eva, b)): await self.bien(c, "POST", f"recursos/escritorio/{i}/usos", dict(usos=[n]))
        self.assertIn("necesita una reserva", await self.mal(409, self.ana, "POST", f"escritorios/{a}/encender", {}))
        p = dict(recurso=n, ambito="escritorio", objeto=a, fecha="2026-10-19", desde="09:00", hasta="10:00", titulo="Plano")
        await self.bien(self.ana, "POST", "reservas", p)
        self.assertIn("lunes 19/10 a las 09:00", await self.mal(409, self.ana, "POST", f"escritorios/{a}/encender", {}))
        await self.mal(409, self.eva, "POST", "reservas", {**p, "objeto": b})
        await self.mal(404, self.eva, "POST", "reservas", p)
        t = int(self.lunes.timestamp())
        r = (await self.bien(self.eva, "GET", f"reservas?recurso={n}&desde={t}&hasta={t + 86400}"))["reservas"][0]
        self.assertEqual((r["titulo"], r["de"], r["puedo"]), ("Ocupado", "", False))
        await self.mal(404, self.eva, "DELETE", f"reservas/{r['id']}")
        self.poner_hora(self.lunes.replace(hour=9, minute=5))
        await self.bien(self.ana, "POST", f"escritorios/{a}/encender", {}); await self.hasta(a, "listo")
        self.r.terminar(); self.assertEqual(self.p.a.escritorio(a)["estado"], "listo")
        self.poner_hora(self.lunes.replace(hour=10, minute=3)); self.r.terminar()
        self.assertIn("Ha terminado", (await self.hasta(a, "apagado"))["aviso"])

    async def test_sin_reserva_no_se_apaga_lo_que_ya_estaba(self):
        a = await self.crear(self.ana_id); await self.hasta(a, "listo")
        n = (await self.bien(self.admin, "POST", "recursos", dict(nombre="Licencia", unidades=1)))["id"]
        await self.bien(self.admin, "POST", f"recursos/escritorio/{a}/usos", dict(usos=[n]))
        self.poner_hora(self.lunes + datetime.timedelta(days=3)); self.r.terminar()
        self.assertEqual(self.p.a.escritorio(a)["estado"], "listo")

    async def test_3d(self):
        a = await self.crear(self.ana_id, encender=False)
        self.p.a.hacer("INSERT INTO usa(escritorio,recurso) VALUES(?,'grafica')", a)
        with mock.patch("vdi.partes.recursos.tarjeta_grafica", lambda: "/dev/dri/renderD129"):
            d = self.dom(a)
        self.assertEqual(d.find("devices/video/model/acceleration").get("accel3d"), "yes")
        self.assertEqual([g.get("type") for g in d.findall("devices/graphics")], ["vnc", "egl-headless"])
        with mock.patch("vdi.partes.recursos.tarjeta_grafica", lambda: None), self.assertRaises(Problema):
            self.dom(a)
        self.assertIn("desactivado", await self.mal(409, self.admin, "POST", f"escritorios/{a}/encender", {}))


class PorHoras(Caso):
    async def test_horario(self):
        leo, _ = await self.docente("leo", "G"); mia, _ = await self.docente("mia")
        a, b = await self.crear(self.ana_id, encender=False), await self.crear(self.eva_id, encender=False)
        h = self.r.horarios
        h.ahora = lambda: datetime.datetime(2026, 10, 19, 8, 0)
        d = dict(nombre="Mañanas", ambito="grupo", objeto="general/G", dias=[0, 2], encender="08:50", apagar="11:00")
        for malo in (dict(dias=[]), dict(dias=[7]), dict(encender="25:00"), dict(encender="", apagar=""), dict(apagar="08:50"), dict(objeto="general/X"), dict(ambito="x")):
            await self.mal(400, leo, "POST", "horarios", {**d, **malo})
        await self.mal(403, self.ana, "POST", "horarios", d); await self.mal(400, mia, "POST", "horarios", d)
        await self.bien(leo, "POST", "horarios", d)
        i = (await self.bien(leo, "GET", "horarios"))["horarios"][0]
        self.assertEqual((i["cuantos"], (await self.bien(mia, "GET", "horarios"))["horarios"]), (2, []))
        h.pasar(); self.assertEqual(self.p.a.escritorio(a)["estado"], "apagado")
        h.ahora = lambda: datetime.datetime(2026, 10, 19, 8, 58)          # el portal estaba caído a las 8:50
        h.pasar()
        for x in (a, b): await self.hasta(x, "listo")
        await self.ped(self.ana, "POST", f"escritorios/{a}/apagar", {}); await self.hasta(a, "apagado")
        h.pasar(); self.assertEqual(self.p.a.escritorio(a)["estado"], "apagado")        # una vez al día
        h.ahora = lambda: datetime.datetime(2026, 10, 19, 10, 55)
        self.assertEqual(set(h.por_parar()), {a, b}); self.r.terminar()
        e = next(x for x in (await self.bien(self.eva, "GET", "estado"))["escritorios"])
        self.assertEqual((e["fin"]["por"], e["fin"]["horario"]), ("horario", 0))
        await self.bien(leo, "POST", f"horarios/{i['id']}/saltar", {}); self.assertEqual(h.por_parar(), {})
        h.ahora = lambda: datetime.datetime(2026, 10, 19, 11, 1); h.pasar(); self.assertEqual(self.p.a.escritorio(b)["estado"], "listo")
        h.ahora = lambda: datetime.datetime(2026, 10, 21, 11, 1); h.pasar(); await self.hasta(b, "apagado")
        await self.bien(self.admin, "POST", "festivos", dict(fechas=["2026-10-26"])); await self.mal(400, self.admin, "POST", "festivos", dict(fechas=["ayer"]))
        h.ahora = lambda: datetime.datetime(2026, 10, 26, 8, 50); h.pasar(); self.assertEqual(self.p.a.escritorio(b)["estado"], "apagado")
        h.ahora = lambda: datetime.datetime(2026, 10, 28, 9, 30); h.pasar(); self.assertEqual(self.p.a.escritorio(b)["estado"], "apagado")   # demasiado tarde

    async def test_despliegue(self):
        leo, l = await self.docente("leo", "G"); mia, m = await self.docente("mia"); h = self.r.horarios
        a, b = await self.crear(self.ana_id, encender=False), await self.crear(self.eva_id, encender=False)
        d = dict(nombre="Examen", ambito="despliegue", objeto="d1", dias=[0], encender="08:50", apagar="")
        h.ahora = lambda: datetime.datetime(2026, 10, 19, 8, 0)
        await self.mal(404, leo, "POST", "horarios", d)
        dueno = self.p.a.uno("SELECT id FROM personas WHERE usuario='leo'")["id"]
        self.p.a.hacer("INSERT INTO despliegues(id,nombre,dueno,categoria,creado) VALUES('d1','Examen',?,'general',1)", dueno); self.p.a.hacer("UPDATE escritorios SET despliegue='d1' WHERE id=?", a)
        await self.mal(404, mia, "POST", "horarios", d); await self.mal(403, self.ana, "POST", "horarios", d); await self.bien(leo, "POST", "horarios", d)
        h.ahora = lambda: datetime.datetime(2026, 10, 19, 8, 51); h.pasar(); await self.hasta(a, "listo"); self.assertEqual(self.p.a.escritorio(b)["estado"], "apagado")
        self.p.a.hacer("DELETE FROM despliegues"); h.limpiar(); self.assertEqual(self.p.a.todos("SELECT 1 FROM horarios"), [])


class Equipo(Caso):
    async def test_servidor(self):
        self.r.servidor.fijo = {"nombre": "x"}
        self.r.servidor.maquinas = lambda: ([], {"cuantas": 0, "ram": 0})
        self.r.servidor.anotar(); time.sleep(1.1); self.r.servidor.anotar()
        await self.mal(403, self.ana, "GET", "servidor")
        d = await self.bien(self.admin, "GET", "servidor")
        self.assertGreater(d["ram_total"], 1000); self.assertEqual(len(d["historia"]), 1); self.assertTrue(0 <= d["cpu"] <= 100)
        self.p.s.ram_max = 10**6
        self.assertTrue(any("mayor que la del equipo" in t for _, t in (await self.bien(self.admin, "GET", "servidor"))["avisos"]))

    def test_nunca_nvidia(self):
        with mock.patch("glob.glob", lambda p: ["/sys/class/drm/renderD128", "/sys/class/drm/renderD129"]), mock.patch("os.path.realpath", lambda p: "/x/nvidia" if "128" in p else "/x/amdgpu"):
            self.assertEqual(servidor.tarjeta_grafica(), "/dev/dri/renderD129")
        with mock.patch("glob.glob", lambda p: ["/sys/class/drm/renderD128"]), mock.patch("os.path.realpath", lambda p: "/x/nvidia"):
            self.assertIsNone(servidor.tarjeta_grafica())


del Base
