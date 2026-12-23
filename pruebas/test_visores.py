"""Pruebas de los visores con un motor simulado. Uso: python -m unittest pruebas.test_visores"""
import asyncio, json, os, socket, struct, time, unittest, zlib
from unittest import mock
from xml.etree import ElementTree
from vdi import vnc, spice
from vdi.motor import xml_dominio
from vdi.partes import visores
from pruebas.test_portal import Caso as Base


class Caso(Base):
    locals().update({n: None for n in dir(Base) if n.startswith("test_")})       # solo el andamio: las del núcleo ya corren en test_portal

    async def asyncSetUp(self):
        mock.patch.dict(os.environ, VDI_PUERTO_SPICE="1", VDI_PUERTO_RDP="1").start()
        mock.patch.object(visores.asyncio, "start_server", self.servidor_falso).start()
        await super().asyncSetUp()
        await self.configurar()
        self.v = self.p.por_nombre["visores"]

    async def servidor_falso(self, f, *_, **__):
        self.entradas = [*getattr(self, "entradas", []), f]
        return mock.Mock(sockets=[])

    def fila(self, i): return self.p.a.escritorio(i)

    async def ver(self, c, i): return next((e for e in (await self.ped(c, "GET", "estado"))[1]["escritorios"] if e["id"] == i), None)

    async def test_por_escritorio(self):
        c, uid = await self.alumno_listo("ana")
        i = await self.crear(uid); await self.hasta(i, "listo")
        self.assertEqual((await self.ver(c, i))["visores"], ["navegador", "programa"])
        solo = {"navegador": False, "programa": True}
        self.assertEqual((await self.ped(c, "POST", f"visores/{i}", solo))[0], 403)             # lo ha creado su docente
        self.assertEqual((await self.ped(self.admin, "POST", f"visores/{i}", solo))[0], 200)
        self.assertEqual((await self.ver(c, i))["visores"], ["programa"])
        cab = {"Origin": str(self.srv.make_url("")).rstrip("/")}
        self.assertEqual((await c.get(f"/api/escritorios/{i}/pantalla", headers=cab)).status, 403)
        self.assertEqual((await c.get(f"/api/escritorios/{i}/sonido", headers=cab)).status, 403)
        self.assertEqual((await self.admin.get(f"/api/escritorios/{i}/pantalla", headers=cab)).status, 409)      # quien da la clase sí llega a la máquina
        for malo in ({"navegador": False, "programa": False}, {"pantallas": 5}, {"pantallas": True}, {"otro": 1}, {"rdp_usuario": "a\nb:s:c"}, {"navegador": 1}):
            self.assertEqual((await self.ped(self.admin, "POST", f"visores/{i}", malo))[0], 400, malo)

    async def test_ajeno(self):
        c, uid = await self.alumno_listo("ana"); d, _ = await self.alumno_listo("ben")
        i = await self.crear(uid)
        for m, r in (("GET", f"visores/{i}"), ("POST", f"visores/{i}"), ("POST", f"visores/{i}/programa"), ("POST", f"visores/{i}/rdp"), ("POST", f"visores/{i}/enlace"), ("DELETE", f"visores/{i}/enlace")):
            self.assertEqual((await self.ped(d, m, r, {}))[0], 404, r)
            self.assertEqual((await self.ped(await self.cliente(), m, r, {}))[0], 401, r)
        self.assertEqual((await self.ped(c, "POST", "ajustes/visores", {"usb": False}))[0], 403)

    async def test_general(self):
        i = await self.crear(1); await self.hasta(i, "listo")
        self.assertEqual((await self.ped(self.admin, "POST", "ajustes/visores", {"programa": False, "sonido": False}))[0], 200)
        self.assertEqual((await self.ver(self.admin, i))["visores"], ["navegador"])
        self.assertEqual((await self.ped(self.admin, "POST", f"visores/{i}/programa", {}))[0], 403)
        for malo in ({"navegador": False, "rdp": False}, {"usb": 1}, {"x": True}, {"rdp_certificado": 7}):
            self.assertEqual((await self.ped(self.admin, "POST", "ajustes/visores", malo))[0], 400, malo)

    async def test_al_crear(self):
        i = await self.crear(1, visores={"rdp": True, "pantallas": 2})
        self.assertEqual(self.v.propio(self.fila(i))["pantallas"], 2)
        antes = len(self.p.a.todos("SELECT id FROM escritorios"))
        s, _ = await self.ped(self.admin, "POST", "escritorios", dict(nombre="E", dueno=1, plantilla="debian13xfce", ram=2048, cpu=2, red="internet", encender=False, visores={"pantallas": 9}))
        self.assertEqual((s, len(self.p.a.todos("SELECT id FROM escritorios"))), (400, antes))

    def xml(self, **x):
        e = {"id": "a", "uuid": "11111111-2222-3333-4444-555555555555", "nombre": "E", "ram": 1024, "cpu": 1, "red": "internet", "visores": json.dumps(x)}
        r = ElementTree.fromstring(xml_dominio(e, "vdi-a", "/x.qcow2", None)); self.v.dominio(e, r)
        return ElementTree.tostring(r, encoding="unicode"), r

    async def test_maquina(self):
        t, r = self.xml(pantallas=2)
        self.assertEqual([g.get("type") for g in r.findall("devices/graphics")], ["vnc", "spice"])
        self.assertEqual([c.get("type") for c in r.findall("devices/sound/codec")], ["output"])        # nunca el micrófono
        self.assertEqual(r.find("devices/video/model").get("heads"), "2")
        self.assertEqual(len(r.findall("devices/redirdev")), 2)
        self.assertIn("qemu-vdagent", t); self.assertNotIn("spicevmc\" name", t); self.assertNotIn("netdev", t)
        t, r = self.xml(programa=False, rdp=True)
        self.assertEqual([g.get("type") for g in r.findall("devices/graphics")], ["vnc"])
        self.assertIn("restrict=on", t); self.assertNotIn("hostfwd", t)
        self.p.a.ajustar("visores", {"sonido": False, "usb": False})
        t, r = self.xml()
        self.assertIsNone(r.find("devices/sound")); self.assertIsNone(r.find("devices/redirdev"))

    async def test_enlace(self):
        c, uid = await self.alumno_listo("ana")
        i = await self.crear(uid, encender=False); await self.hasta(i, "apagado")
        otro = await self.crear(uid, nombre="Otro", encender=False)
        self.assertEqual((await self.ped(c, "POST", f"visores/{i}/enlace", {}))[0], 403)       # escritorio dado por su docente
        s, d = await self.ped(self.admin, "POST", f"visores/{i}/enlace", {"dias": 7})
        self.assertEqual(s, 201); f = d["ruta"].split("#")[1]
        self.assertGreaterEqual(len(f), 43)
        crudo = b"".join(p.read_bytes() for p in self.dir.iterdir() if p.is_file())
        self.assertNotIn(f.encode(), crudo)
        libre = await self.cliente()
        s, d = await self.ped(libre, "POST", "enlace/ver", {"ficha": f})
        self.assertEqual((s, set(d)), (200, {"nombre", "estado", "aviso", "mirando", "sonido", "parada", "visores"}))
        self.assertEqual((await self.ped(libre, "POST", "enlace/reiniciar", {"ficha": f}))[0], 409)
        self.assertEqual((await self.ped(libre, "POST", "enlace/encender", {"ficha": f}))[0], 200)
        await self.hasta(i, "listo"); self.assertEqual(self.fila(otro)["estado"], "apagado")
        for r in ("estado", f"visores/{i}", f"escritorios/{i}/miniatura"):
            self.assertEqual((await self.ped(libre, "GET", r))[0], 401)
        self.assertEqual((await self.ped(libre, "POST", f"escritorios/{i}/apagar", {"ficha": f}))[0], 401)
        self.assertEqual((await self.ped(libre, "POST", "enlace/ver", {"ficha": f}, origen="http://malo.example"))[0], 403)
        for malo in ("", "x" * 43, None, 5, ["a"], "x" * 9999):
            self.assertEqual((await self.ped(libre, "POST", "enlace/ver", {"ficha": malo}))[0], 404)
        # Regenerar, caducar, desactivar a la persona, apagar la función y quitarlo
        f2 = (await self.ped(self.admin, "POST", f"visores/{i}/enlace", {}))[1]["ruta"].split("#")[1]
        vale = lambda x: self.ped(libre, "POST", "enlace/ver", {"ficha": x})
        self.assertEqual([(await vale(f))[0], (await vale(f2))[0]], [404, 200])
        self.p.a.hacer("UPDATE enlaces SET caduca=?", time.time() - 1); self.assertEqual((await vale(f2))[0], 404)
        self.p.a.hacer("UPDATE enlaces SET caduca=NULL"); self.assertEqual((await vale(f2))[0], 200)
        self.p.a.hacer("UPDATE personas SET activa=0 WHERE id=?", uid); self.assertEqual((await vale(f2))[0], 404)
        self.p.a.hacer("UPDATE personas SET activa=1 WHERE id=?", uid)
        self.p.a.ajustar("visores", {"enlaces": False}); self.assertEqual((await vale(f2))[0], 404)
        self.p.a.ajustar("visores", {}); self.assertEqual((await vale(f2))[0], 200)
        self.assertEqual((await self.ped(self.admin, "DELETE", f"visores/{i}/enlace"))[0], 200); self.assertEqual((await vale(f2))[0], 404)
        for malo in (0, 366, "7", True):
            self.assertEqual((await self.ped(self.admin, "POST", f"visores/{i}/enlace", {"dias": malo}))[0], 400)

    async def test_paso(self):
        """La ficha es de quien llega primero, caduca y muere con el permiso."""
        i = await self.crear(1); await self.hasta(i, "listo")
        e, si = self.fila(i), [True]
        x = visores.Paso("programa", e, lambda: si[0]); self.v.pasos["f"] = x
        de = lambda ip: mock.Mock(get_extra_info=lambda _: (ip, 1))
        m = {1: b"f"}
        self.assertIsNone(self.v.paso(None, "programa", de("1.1.1.1")))
        self.assertIsNone(self.v.paso(m, "rdp", de("1.1.1.1")))
        self.assertIs(self.v.paso(m, "programa", de("1.1.1.1")), x)
        self.assertIsNone(self.v.paso(m, "programa", de("2.2.2.2")))
        si[0] = False; self.assertIsNone(self.v.paso(m, "programa", de("1.1.1.1"))); si[0] = True
        x.caduca = 0; self.assertIsNone(self.v.paso(m, "programa", de("1.1.1.1")))
        x.vivo = True; self.assertIs(self.v.paso(m, "programa", de("1.1.1.1")), x)

    async def test_proxy_no_es_abierto(self):
        """El puerto del programa de escritorio solo admite fichas: no sirve para llegar a otro sitio."""
        for linea in (b"CONNECT 10.77.0.5:22 HTTP/1.0", b"GET http://10.77.0.5/ HTTP/1.0", b"CONNECT pupitre-" + b"0" * 48 + b":5900 HTTP/1.0"):
            l = asyncio.StreamReader(); l.feed_data(linea + b"\r\n\r\n"); l.feed_eof()
            w = mock.Mock(drain=mock.AsyncMock(), get_extra_info=lambda *_: ("1.1.1.1", 1))
            await self.entradas[0](l, w)
            self.assertEqual([x.args[0][:12] for x in w.write.call_args_list], [b"HTTP/1.0 403"], linea)
            w.close.assert_called()


class Vida(unittest.IsolatedAsyncioTestCase):
    async def test_lo_aceptado_lo_hereda(self):
        """La conexión de un visor que deja de contestar se corta sola: la vigila el sistema."""
        visto = asyncio.Future()
        s = await asyncio.start_server(lambda l, e: visto.set_result(e), "127.0.0.1", 0)
        for x in s.sockets: visores.con_vida(x)
        _, yo = await asyncio.open_connection(*s.sockets[0].getsockname())
        e = await visto; c = e.get_extra_info("socket")
        self.assertEqual(c.getsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE), 1)
        self.assertEqual([c.getsockopt(socket.IPPROTO_TCP, x) for x in (socket.TCP_KEEPIDLE, socket.TCP_KEEPINTVL, socket.TCP_KEEPCNT, socket.TCP_USER_TIMEOUT)], [60, 15, 4, 120000])
        yo.close(); e.close(); s.close()


class Protocolos(unittest.TestCase):
    def test_portapapeles_del_escritorio(self):
        x = vnc.Rfb(None, mock.Mock()); da = vnc.DA | vnc.TEXTO
        z = lambda b, n=None: zlib.compress(struct.pack(">I", len(b) if n is None else n) + b)
        self.assertEqual(list(x._portapapeles(da, z("ñ€\0".encode()))), [("texto", "ñ€")])
        self.assertEqual(len(list(x._portapapeles(da, z(b"a" * 50_000_000)))[0][1]), vnc.MAX_TEXTO)       # bomba
        self.assertEqual(list(x._portapapeles(da, b"basura")), [])
        self.assertEqual(list(x._portapapeles(da, z(b"ab", 99)))[0][1], "ab")

    def test_entradas(self):
        """Teclado y ratón de un programa SPICE cuando el docente para la clase."""
        m = lambda t, d: struct.pack("<HI", t, len(d)) + d
        n, x = mock.Mock(), spice.Entradas(); x.me = n
        baja, sube = (lambda k: struct.pack("<I", k)), (lambda k: struct.pack("<I", spice.suelta(k)))
        self.assertEqual((spice.suelta(0x1E), spice.suelta(0x4DE0)), (0x9E, 0xCDE0))
        for t, d in ((101, baja(0x1D)), (101, baja(0x4DE0)), (101, baja(0x1E)), (102, sube(0x1E)), (113, b"\1\1\0")): self.assertEqual(x.pasar(t, d), d)
        self.assertEqual(x.mandar(False), b"")
        self.assertEqual({c.args[0] for c in n.write.call_args_list}, {m(102, sube(0x1D)), m(102, sube(0x4DE0)), m(114, b"\1\0\0")})
        for t, d in ((101, baja(0x1E)), (102, sube(0x1E)), (103, b"\2\0"), (104, b"\x1e\x9e"), (113, b"\1\1\0"), (114, b"\1\0\0")): self.assertIsNone(x.pasar(t, d), t)
        self.assertEqual(x.pasar(112, struct.pack("<IIHB", 5, 6, 1, 0)), struct.pack("<IIHB", 5, 6, 0, 0))       # se mueve, sin arrastrar
        self.assertEqual(x.pasar(111, struct.pack("<iiH", -5, 6, 1)), struct.pack("<iiH", -5, 6, 0))
        self.assertEqual(x.pasar(3, b"12345678abcd"), b"12345678abcd")          # la respuesta a los latidos
        with self.assertRaises(ConnectionError): x.pasar(101, b"\1")
        x.mandar(True); self.assertEqual(x.pasar(101, baja(0x1E)), baja(0x1E))

    def test_agente(self):
        """Mensajes partidos, enormes o rotos de un programa hostil."""
        g = spice.Agente(None); g.ce, g.x, g.vivo = mock.Mock(), mock.Mock(), True
        msj = lambda t, d: struct.pack("<IIQI", 1, t, 0, len(d)) + d
        todo = msj(spice.PORTAPAPELES, bytes(4) + struct.pack("<I", 1) + "hola ñ".encode()) + msj(spice.MONITORES, struct.pack("<II", 1, 0) + struct.pack("<IIIii", 900, 1441, 32, 0, 0))
        for b in todo: g._recibir(bytes([b]))
        g.x.dar_texto.assert_called_once_with("hola ñ"); g.x.medir.assert_called_once_with(1440, 900)
        g._recibir(struct.pack("<IIQI", 1, spice.PORTAPAPELES, 0, 2**31) + b"x" * 2000); self.assertLess(len(g.resto), 100)
        g = spice.Agente(None); g.ce, g.x = mock.Mock(), mock.Mock()
        for t in range(16): g._recibir(msj(t, b"\1"))
        g._recibir(msj(spice.MONITORES, struct.pack("<II", 2**31, 0)))
        g.x.dar_texto.assert_not_called(); self.assertEqual(len(g.resto), 0)


del Base
if __name__ == "__main__":
    unittest.main()
