"""Pruebas de las entradas sin pantalla (SSH, webs, escritorio remoto en el navegador) con un motor simulado. Uso: python -m unittest pruebas.test_entradas"""
import asyncio, contextlib, os, re, socket, time, unittest
from types import SimpleNamespace
from unittest import mock
import aiohttp, asyncssh
from aiohttp import web
from multidict import CIMultiDict
from yarl import URL
from vdi import rdp_web, webs
from vdi.almacen import EXTERNA, Problema
from vdi.entrada_ssh import clave_propia, leer_clave, sencillo
from vdi.partes import entradas
from vdi.tunel import puertos
from vdi.web import CABECERAS
from pruebas.test_portal import Caso as Base


def hueco_libre(n):
    """n puertos seguidos que nadie usa ahora."""
    for p in range(20000, 60000, 37):
        abiertos = []
        with contextlib.suppress(OSError):
            for k in range(n):
                s = socket.socket()
                abiertos.append(s)
                s.bind(("127.0.0.1", p + k))
        for s in abiertos:
            s.close()
        if len(abiertos) == n:
            return p


def clave(tipo="ssh-ed25519", **x):
    k = asyncssh.generate_private_key(tipo, "ana@casa", **x)
    return k, k.export_public_key().decode().strip()


class Suelto(unittest.TestCase):
    """Lo que no necesita portal."""
    def test_nombres(self):
        self.assertEqual([sencillo(x) for x in ("Mi web (1)", "Práctica de Ñu", "---", "日本", "a" * 5)], ["mi-web-1", "practica-de-nu", "", "", "aaaaa"])

    def test_claves(self):
        _, buena = clave()
        limpia, huella, nota = leer_clave("  " + buena + "\n")
        self.assertEqual((limpia, nota), (" ".join(buena.split()[:2]), "ana@casa"))
        self.assertTrue(huella.startswith("SHA256:"))
        privada = clave()[0].export_private_key().decode()
        with self.assertRaisesRegex(Problema, "privada"):
            leer_clave(privada)
        with self.assertRaisesRegex(Problema, "demasiado corta"):
            leer_clave(clave("ssh-rsa", key_size=2048)[1])
        for mala in ("", None, 7, "hola", "ssh-ed25519 AAAA", buena + "\n" + clave()[1], 'command="rm -rf /" ' + buena + "\0", "x" * 30000):
            with self.assertRaises(Problema, msg=str(mala)[:40]):
                leer_clave(mala)

    def test_opciones_de_authorized_keys(self):
        """Lo que se guarda es la clave y nada más: ni opciones ni un comentario con código."""
        k = clave()[1].split()
        self.assertEqual(leer_clave(f"{k[0]} {k[1]} <script>alert(1)</script>")[0], " ".join(k[:2]))
        self.assertNotIn("<", leer_clave(f"{k[0]} {k[1]} <script>alert(1)</script>")[2])

    def test_puertos_de_la_maquina(self):
        """La salida viene de una máquina hostil."""
        for x in (b"", b"cualquier cosa\n" * 3, b"\xff" * 100, b"*:0\n*:99999\n*:-1\n*:8000;ls\n" + b"a" * 90 + b":80\n"):
            self.assertEqual(puertos(x), [], x[:20])
        self.assertEqual(puertos(b"0.0.0.0:22\n[::]:22\n127.0.0.1:8000\n*:10022\n127.0.0.53%lo:53\n"), [22, 53, 8000])       # el 10022 es la entrada del portal
        self.assertEqual(len(puertos(b"".join(b"*:%d\n" % n for n in range(1, 9000)))), 60)

    def test_rango(self):
        self.assertEqual((len(entradas.rango("8200-8279")), *map(len, map(entradas.rango, ("", None, "80-90", "8279-8200", "8200", "1024-65535", "8200-8279;ls")))), (80, 0, 0, 0, 0, 0, 0, 0))

    def test_destino(self):
        casa = lambda x: webs.destino(x, 8000)
        for x, y in (("/a?b=1#c", "/a?b=1#c"), ("a/b", "a/b"), ("?x", "?x"), ("http://localhost:8000/a", "/a"), ("http://127.0.0.1:8000//sitio.example/a", "/sitio.example/a"), ("http://localhost:8000", "/")):
            self.assertEqual(casa(x), (y, None), x)
        for x in ("//sitio.example", "/\\sitio.example", "\\\\sitio.example", "/\t/sitio.example", " //sitio.example", "http://localhost/", "http://localhost:22/", "https://localhost:8000/", "http://localhost:8000@sitio.example/",
                  "http://10.77.0.1/", "javascript:alert(1)", "data:text/html,x", "http:sitio.example", "http:///sitio.example"):
            self.assertIsNotNone(casa(x)[1], x)

    def test_galletas(self):
        async def f():
            v, u = webs.Visita(None, {"id": 1}, lambda: True), URL("http://localhost:8000/")
            salen = v.guardar(u, ["s=secreta; HttpOnly", "tema=claro; Domain=sitio.example; Secure; SameSite=None", "vdi_sesion=x; Path=/api", "VDI_alta=x", "pupitre_web_8200=x", "__Host-a=1", "mala", "\0=\0"])
            self.assertEqual([x.split("=")[0] for x in salen], ["tema"])
            self.assertNotRegex(salen[0], "(?i)domain|secure|none")
            vienen = [("tema", "oscuro"), ("s", "cambiada"), ("vdi_sesion", "del portal"), ("pupitre_web_8200", "billete"), ("de_otro", "programa")]
            self.assertEqual(set(v.para(u, vienen, False).split("; ")), {"s=secreta", "tema=oscuro"})
            self.assertEqual(set(v.para(u, vienen, True).split("; ")), {"s=secreta", "tema=oscuro", "de_otro=programa"})
        asyncio.run(f())

    def test_cleanpath(self):
        x224 = bytes.fromhex("030000130ee000000000000100080003000000")
        pide = lambda version=rdp_web.VERSION, x=x224: rdp_web.der(0x30, rdp_web.der(0xA0, rdp_web.entero(version)) + rdp_web.der(0xA2, rdp_web.der(12, b"10.77.0.1:22")) + rdp_web.der(0xA3, rdp_web.der(12, b"-")) + rdp_web.der(0xA6, rdp_web.der(4, x)))
        self.assertEqual(rdp_web.peticion(pide()), (x224, "-"))
        self.assertEqual(rdp_web.negocia(x224), x224[-8:])
        self.assertEqual(rdp_web.negocia(x224[:11]), b"")
        for mala in (b"", b"\x30", b"\x30\x84\xff\xff\xff\xff", b"\x30\x80\0\0", pide(1), pide(x=b"\x03\0\0\x20" + x224[4:]), pide(x=b"GET / HTTP/1.1"), pide()[:-1], pide() + b"\0", os.urandom(200)):
            with self.assertRaises(Problema, msg=mala[:20]):
                rdp_web.peticion(mala)
        self.assertEqual(rdp_web.leer(rdp_web.der(4, b"x" * 70000)), [(4, b"x" * 70000)])
        (_, dentro), = rdp_web.leer(rdp_web.respuesta(x224, [b"cert"]))
        self.assertEqual([m for m, _ in rdp_web.leer(dentro)], [0xA0, 0xA6, 0xA7, 0xA9])
        cc = lambda tipo, n: bytes([3, 0, 0, 19, 14, 0xD0, 0, 0, 0, 0, 0, tipo, 0, 8, 0, n, 0, 0, 0])
        self.assertEqual([rdp_web.elegida(x) for x in (cc(2, 1), cc(2, 2), cc(2, 0), cc(3, 5), x224[:11])], [1, 2, 0, None, 0])


class Caso(Base):
    locals().update({n: None for n in dir(Base) if n.startswith("test_")})

    async def asyncSetUp(self):
        n = hueco_libre(5)
        self.ssh_en = n
        mock.patch.dict(os.environ, VDI_PUERTO_SSH=str(n), VDI_PUERTOS_WEB=f"{n + 1}-{n + 4}", VDI_WEB_NOMBRE="", VDI_ESCUCHA="127.0.0.1").start()
        await super().asyncSetUp()
        await self.configurar()
        self.e = self.p.por_nombre["entradas"]
        self.addAsyncCleanup(self.e.cerrar)

    async def activar(self, **quien):
        s, d = await self.ped(self.admin, "POST", "ajustes/entradas", {"ssh": True, "web": True, "quien": {q: [{"con": "rol", "valor": "alumno"}] for q in ("ssh", "web")}} | quien)
        self.assertEqual(s, 200, d)

    async def con_escritorio(self, usuario="ana", grupo="SMX 1A"):
        c, uid = await self.alumno_listo(usuario)
        self.p.a.hacer("UPDATE personas SET grupo=? WHERE id=?", grupo, uid)
        i = await self.crear(uid)
        await self.hasta(i, "listo")
        return c, uid, i

    async def servir(self):
        """Una web de mentira en el puerto 8000 «del escritorio»: el túnel va directo a ella."""
        self.llega = []

        async def f(r):
            self.llega.append((r.method, r.raw_path, CIMultiDict(r.headers)))
            if r.path == "/ws":
                ws = web.WebSocketResponse()
                await ws.prepare(r)
                async for m in ws:
                    await ws.send_str("eco:" + m.data)
                return ws
            if r.path == "/lento":
                res = web.StreamResponse()
                await res.prepare(r)
                with contextlib.suppress(ConnectionError):
                    while True:
                        await res.write(b"x")
                        await asyncio.sleep(.05)
                return res
            return web.Response(text="hola", headers={"Set-Cookie": "vdi_sesion=mala; Path=/api", "Clear-Site-Data": '"*"', "Access-Control-Allow-Origin": "*", "Strict-Transport-Security": "max-age=1", "Server": "x"})
        corre = web.ServerRunner(web.Server(f))
        await corre.setup()
        self.addAsyncCleanup(corre.cleanup)
        sitio = web.TCPSite(corre, "127.0.0.1", 0)
        await sitio.start()
        real = sitio._server.sockets[0].getsockname()[1]

        class Maquina:
            async def forward_local_path_to_port(_, ruta, servidor, puerto):
                self.assertEqual(servidor, "localhost")

                async def pasa(l, e):
                    if puerto != 8000:
                        return e.close()
                    ml, me = await asyncio.open_connection("127.0.0.1", real)

                    async def copia(de, a):
                        with contextlib.suppress(OSError):
                            while d := await de.read(65536):
                                a.write(d)
                                await a.drain()
                        a.close()
                    await asyncio.gather(copia(l, me), copia(ml, e))
                return await asyncio.start_unix_server(pasa, ruta)
        maquina = Maquina()
        mock.patch.object(self.e, "conexion", mock.AsyncMock(return_value=maquina)).start()

    async def visita(self, c, i, puerto=8000):
        s, d = await self.ped(c, "POST", f"entradas/{i}/web", {"puerto": puerto})
        self.assertEqual(s, 200, d)
        n = aiohttp.ClientSession(cookie_jar=aiohttp.CookieJar(unsafe=True))
        self.addAsyncCleanup(n.close)
        async with n.get(d["url"], allow_redirects=False) as r:
            self.assertIn(r.status, (200, 303))
        return n, d["url"].split("/.pupitre")[0], d["url"]

    # Apagado y permisos
    async def test_apagado(self):
        c, uid, i = await self.con_escritorio()
        self.assertEqual((self.e.puerta, self.e.webs), (None, None))
        self.assertEqual((await self.ped(c, "GET", "estado"))[1]["entradas"], {"ssh": False, "web": False})
        self.assertEqual((await self.ped(c, "POST", f"entradas/{i}/web", {"puerto": 8000}))[0], 403)
        for malo in ({"ssh": 1}, {"otro": True}, {"quien": []}, {"quien": {"x": []}}, {"quien": {"ssh": [{"con": "x", "valor": "y"}]}}):
            self.assertEqual((await self.ped(self.admin, "POST", "ajustes/entradas", malo))[0], 400, malo)
        self.assertEqual((await self.ped(c, "POST", "ajustes/entradas", {"ssh": True}))[0], 403)
        await self.activar()
        self.assertTrue(self.e.puerta and self.e.webs)
        self.assertEqual((await self.ped(c, "GET", "estado"))[1]["entradas"], {"ssh": True, "web": True, "companeros": 0})
        await self.ped(self.admin, "POST", "ajustes/entradas", {"ssh": False, "web": False})
        self.assertEqual((self.e.puerta, self.e.webs), (None, None))
        with self.assertRaises(OSError):
            await asyncio.open_connection("127.0.0.1", self.ssh_en)

    async def test_sin_puertos_no_se_activa(self):
        self.e.puerto_ssh, self.e.rango = 0, range(0)
        for q in ("ssh", "web"):
            self.assertEqual((await self.ped(self.admin, "POST", "ajustes/entradas", {q: True}))[0], 409)

    async def test_ajeno(self):
        await self.activar()
        c, _, i = await self.con_escritorio()
        d, _ = await self.alumno_listo("ben")
        nadie = await self.cliente()
        for m, r, x in (("GET", f"entradas/{i}", None), ("GET", f"entradas/{i}/puertos", None), ("POST", f"entradas/{i}/web", {"puerto": 8000}), ("POST", f"entradas/{i}/rdp", {}), ("GET", f"entradas/{i}/rdp", None)):
            self.assertEqual((await self.ped(d, m, r, x))[0], 404, r)
            self.assertEqual((await self.ped(nadie, m, r, x))[0], 401, r)
        for m, r, x in (("GET", "entradas/clase?tipo=grupo&valor=x", None), ("GET", "entradas/clase/8000?tipo=grupo&valor=x", None), ("POST", "entradas/compartir", {"escritorios": [i], "puerto": 8000}), ("GET", "ajustes/entradas", None)):
            self.assertEqual((await self.ped(c, m, r, x))[0], 403, r)
        for malo in (0, 65536, "8000", True, None, -1, 80.5):
            self.assertEqual((await self.ped(c, "POST", f"entradas/{i}/web", {"puerto": malo}))[0], 400, malo)

    # Claves y SSH
    async def pon(self, c, publica, contrasena="mi clave propia", **x):
        return await self.ped(c, "POST", "claves-ssh", {"clave": publica, "contrasena": contrasena, **x})

    async def test_clave_ssh_pide_contrasena(self):
        """Con la sesión abierta no basta: en un equipo de aula puede ser de otra persona."""
        await self.activar()
        c, uid = await self.alumno_listo("ana")
        _, publica = clave()
        for mala in (None, "", "no es esta", publica, 7):
            self.assertEqual((await self.ped(c, "POST", "claves-ssh", {"clave": publica, "contrasena": mala}))[0], 403, mala)
        self.assertEqual(self.p.a.todos("SELECT 1 FROM claves_ssh"), [])
        self.assertEqual((await self.pon(c, publica))[0], 201)
        # Quien entra con una cuenta externa no tiene contraseña aquí: tiene que acabar de entrar
        self.p.a.hacer("UPDATE personas SET clave=? WHERE id=?", EXTERNA, uid)
        self.p.a.hacer("UPDATE plazos SET abierta=?", time.time() - 601)
        self.assertEqual((await self.pon(c, clave()[1]))[0], 403)
        self.p.a.hacer("UPDATE plazos SET abierta=?", time.time())
        self.assertEqual((await self.pon(c, clave()[1]))[0], 201)

    async def test_cambiar_contrasena_quita_las_claves_ssh(self):
        await self.activar()
        c, uid = await self.alumno_listo("ana")
        d, _ = await self.alumno_listo("ben")
        k, publica = clave()
        k2, otra = clave()
        self.assertEqual(((await self.pon(c, publica))[0], (await self.pon(d, otra))[0]), (201, 201))
        self.assertEqual((await self.ped(c, "POST", "clave", {"actual": "mal", "nueva": "otra clave distinta"}))[0], 403)
        self.assertTrue(self.e.de_clave(k.get_fingerprint()))
        self.assertEqual((await self.ped(c, "POST", "clave", {"actual": "mi clave propia", "nueva": "otra clave distinta"}))[0], 200)
        self.assertEqual((self.e.de_clave(k.get_fingerprint()), (await self.ped(c, "GET", "claves-ssh"))[1]), (None, []))
        self.assertEqual(self.e.de_clave(k2.get_fingerprint())[1]["usuario"], "ben")           # las de los demás, no
        # También cuando la renueva otra persona
        self.assertEqual((await self.pon(c, publica, "otra clave distinta"))[0], 201)
        self.assertEqual((await self.ped(self.admin, "POST", f"personas/{uid}/clave"))[0], 200)
        self.assertEqual(self.p.a.todos("SELECT 1 FROM claves_ssh WHERE persona=?", uid), [])

    async def test_claves(self):
        await self.activar()
        c, uid = await self.alumno_listo("ana")
        d, _ = await self.alumno_listo("ben")
        k, publica = clave()
        self.assertEqual((await self.pon(c, publica, nombre="  Mi\n portátil "))[0], 201)
        l = (await self.ped(c, "GET", "claves-ssh"))[1]
        self.assertEqual((l[0]["nombre"], l[0]["huella"], l[0]["usado"]), ("Mi portátil", k.get_fingerprint(), None))
        self.assertEqual((await self.pon(d, publica))[0], 409)
        self.assertEqual((await self.ped(d, "GET", "claves-ssh"))[1], [])
        self.assertEqual((await self.ped(d, "DELETE", f"claves-ssh/{l[0]['id']}"))[0], 404)
        self.assertEqual((await self.ped(c, "DELETE", f"claves-ssh/{l[0]['id']}"))[0], 200)
        for _ in range(entradas.MAX_CLAVES):
            self.assertEqual((await self.pon(c, clave()[1]))[0], 201)
        self.assertEqual((await self.pon(c, clave()[1]))[0], 409)

    def entra(self, k, usuario="nada", **x):
        return asyncssh.connect("127.0.0.1", self.ssh_en, username=usuario, client_keys=[k] if k else [], known_hosts=None, config=None, agent_path=None, **x)

    async def test_ssh_solo_con_clave_conocida(self):
        await self.activar()
        c, uid = await self.alumno_listo("ana")
        k, publica = clave()
        for x in (None, k):
            with self.assertRaises(asyncssh.PermissionDenied):
                await self.entra(x)
        with self.assertRaises(asyncssh.PermissionDenied):
            await self.entra(None, password="Clave-de-ana-1")
        await self.pon(c, publica)
        async with self.entra(k, "no-existe") as s:
            r = await s.run("id")
            self.assertNotEqual(r.exit_status, 0)
            self.assertIn("No tienes ningún escritorio con ese nombre", r.stderr)
        self.p.a.hacer("UPDATE personas SET activa=0 WHERE id=?", uid)
        with self.assertRaises(asyncssh.PermissionDenied):
            await self.entra(k)
        self.p.a.hacer("UPDATE personas SET activa=1, cambiar=1 WHERE id=?", uid)
        with self.assertRaises(asyncssh.PermissionDenied):
            await self.entra(k)
        self.p.a.hacer("UPDATE personas SET cambiar=0 WHERE id=?", uid)
        await self.ped(self.admin, "POST", "ajustes/entradas", {"quien": {"ssh": []}})
        with self.assertRaises(asyncssh.PermissionDenied):
            await self.entra(k)

    async def test_nombres_para_entrar(self):
        await self.activar()
        c, uid, i = await self.con_escritorio()
        d, _ = await self.alumno_listo("ben")
        x = lambda p, a: self.e.escritorio_ssh(SimpleNamespace(persona=self.e.persona(p), destino=a))
        nombre = sencillo(self.p.a.escritorio(i)["nombre"])
        for a in (i, nombre, nombre.upper(), f"ana.{nombre}"):
            self.assertEqual((await x(uid, a))["id"], i, a)
        for a in (i, f"ana.{nombre}", nombre):
            with self.assertRaises(Problema) as m:
                await x(self.p.a.uno("SELECT id FROM personas WHERE usuario='ben'")["id"], a)
            self.assertEqual(m.exception.codigo, 404)
        self.assertEqual((await x(1, f"ana.{nombre}"))["id"], i)            # quien da la clase
        j = await self.crear(uid)
        with self.assertRaisesRegex(Problema, "varios"):                    # dos con el mismo nombre: por su identificador
            await x(uid, nombre)
        self.assertEqual((await self.ped(c, "GET", f"entradas/{i}"))[1]["ssh"]["nombre"], i)
        self.p.a.hacer("UPDATE escritorios SET so='win11' WHERE id=?", i)
        with self.assertRaisesRegex(Problema, "Linux"):
            await x(uid, i)

    async def test_mudanza(self):
        """Con un código, las claves se quedan: quien lo pide no puede acabar entrando como quien lo acepta."""
        await self.activar()
        c, uid = await self.alumno_listo("ana")
        d, otro = await self.alumno_listo("ben")
        k, publica = clave()
        self.p.a.hacer("INSERT INTO claves_ssh(persona,nombre,clave,huella,creado) VALUES(?,'x',?,?,0)", uid, *leer_clave(publica)[:2])
        self.p.a.hacer("UPDATE personas SET rol='docente' WHERE id=?", otro)
        s, x = await self.ped(c, "POST", "acceso/mudanza/salida", {"clave": "mi clave propia"})
        self.assertEqual(s, 201, x)
        self.assertEqual((await self.ped(d, "POST", "acceso/mudanza/entrada", x))[0], 200)
        self.assertEqual(self.e.de_clave(k.get_fingerprint())[1]["usuario"], "ana")
        # Con las dos cuentas demostradas y el mismo rol, sí van con su dueño. Con otro rol, no
        de = dict(usuario="ana", clave="mi clave propia")
        self.p.a.hacer("UPDATE personas SET mudar=1 WHERE id=?", otro)
        self.assertEqual((await self.ped(d, "POST", "acceso/mudanza/anterior", de))[0], 200)
        self.assertEqual([x["persona"] for x in self.p.a.todos("SELECT persona FROM claves_ssh")], [uid])
        self.p.a.hacer("UPDATE personas SET activa=1 WHERE id=?", uid)
        self.p.a.hacer("UPDATE personas SET rol='alumno', mudar=1 WHERE id=?", otro)
        self.assertEqual((await self.ped(d, "POST", "acceso/mudanza/anterior", de))[0], 200)
        self.assertEqual(self.e.de_clave(k.get_fingerprint())[1]["usuario"], "ben")

    async def test_clave_del_portal(self):
        ruta = self.p.datos / "clave-ssh"
        a = clave_propia(ruta)
        self.assertEqual(a.get_fingerprint(), clave_propia(ruta).get_fingerprint())
        if os.name != "nt":
            self.assertEqual(ruta.stat().st_mode & 0o777, 0o600)

    # Webs
    async def test_web(self):
        await self.activar()
        await self.servir()
        c, _, i = await self.con_escritorio()
        n, base, url = await self.visita(c, i)
        async with aiohttp.ClientSession() as otro:
            self.assertEqual((await otro.get(url, allow_redirects=False)).status, 403)          # de un solo uso
            self.assertEqual((await otro.get(base + "/")).status, 403)
            self.assertEqual(self.llega, [])
        cab = {"Authorization": "Bearer pup_x", "X-Pupitre-Sesion": "x", "X-Forwarded-For": "1.1.1.1", "Cookie": "vdi_sesion=NO; otra=NO", "Referer": base + "/a"}
        n.cookie_jar.update_cookies({"vdi_sesion": "NO", "otra": "NO"}, URL(base))
        r = await n.get(base + "/a%2Fb?c=%20", headers={k: v for k, v in cab.items() if k != "Cookie"})
        self.assertEqual((r.status, await r.text()), (200, "hola"))
        metodo, ruta, lleva = self.llega[-1]
        self.assertEqual((ruta, lleva["Host"], lleva["Referer"]), ("/a%2Fb?c=%20", "localhost:8000", "http://localhost:8000/a"))
        self.assertFalse({"cookie", "authorization", "x-pupitre-sesion", "x-forwarded-for"} & {k.lower() for k in lleva})
        for x in ("Set-Cookie", "Clear-Site-Data", "Access-Control-Allow-Origin", "Strict-Transport-Security"):
            self.assertNotIn(x, r.headers)
        self.assertIn("form-action 'self'", r.headers["Content-Security-Policy"])
        for x in ({"Origin": "http://127.0.0.1:1"}, {"Origin": "null"}, {"Sec-Fetch-Site": "same-site", "Sec-Fetch-Mode": "cors"}, {"Service-Worker": "script"}):
            self.assertEqual((await n.post(base + "/", headers=x)).status, 403, x)
        self.assertEqual((await n.get(base + "/", headers={"Host": "a; script-src *"})).status, 400)
        async with n.ws_connect(base + "/ws", origin=base) as ws:
            await ws.send_str("hola")
            self.assertEqual((await ws.receive()).data, "eco:hola")
        with self.assertRaises(aiohttp.WSServerHandshakeError):
            await n.ws_connect(base + "/ws", origin="http://127.0.0.1:1")
        with self.assertRaises(aiohttp.WSServerHandshakeError):
            await n.ws_connect(base + "/ws", headers={"Sec-Fetch-Site": "same-site"})

    async def test_web_se_corta(self):
        await self.activar()
        await self.servir()
        c, uid, i = await self.con_escritorio()
        for quitar in (lambda: self.ped(self.admin, "POST", "ajustes/entradas", {"quien": {"web": []}}), lambda: self.ped(c, "POST", "salir", {})):
            n, base, _ = await self.visita(c, i)
            r = await n.get(base + "/lento")
            await r.content.readany()
            await quitar()
            with self.assertRaises((aiohttp.ClientError, ConnectionError)):
                async with asyncio.timeout(8):
                    await r.read()
            self.assertEqual((await n.get(base + "/")).status, 403)
            await self.activar()

    async def test_puerto_de_otro(self):
        """Si un puerto pasa a otro escritorio, primero se limpia lo que la web anterior dejó en ese navegador."""
        await self.activar()
        await self.servir()
        c, uid, i = await self.con_escritorio()
        n, base, _ = await self.visita(c, i)
        url = (await self.ped(c, "POST", f"entradas/{i}/web", {"puerto": 8000}))[1]["url"]
        self.assertEqual((await n.get(url, allow_redirects=False)).status, 303)         # la misma web: directo
        j = await self.crear(uid)
        await self.hasta(j, "listo")
        for h in list(self.e.webs.huecos.values()):
            await self.e.webs.soltar(h)
        self.e.webs.rango = range(int(base.rsplit(":", 1)[1]), int(base.rsplit(":", 1)[1]) + 1)
        url = (await self.ped(c, "POST", f"entradas/{j}/web", {"puerto": 8000}))[1]["url"]
        self.assertTrue(url.startswith(base))
        r = await n.get(url, allow_redirects=False)
        self.assertEqual((r.status, "limpia.js" in await r.text()), (200, True))

    async def test_nombre_aparte(self):
        await self.activar()
        c, _, i = await self.con_escritorio()
        for nombre, sale in (("", "127.0.0.1"), ("webs.example", "webs.example"), ("*.webs.example", "web{}.webs.example")):
            self.e.webs.nombre = nombre
            u = URL((await self.ped(c, "POST", f"entradas/{i}/web", {"puerto": 8000}))[1]["url"])
            self.assertEqual(u.host, sale.format(u.port))

    async def test_cambio_de_dueno(self):
        """Lo que dejó en los navegadores la web de quien lo tenía no es para quien lo recibe."""
        await self.activar()
        c, _, i = await self.con_escritorio()
        await self.ped(c, "POST", f"entradas/{i}/web", {"puerto": 8000})
        await self.ped(self.admin, "POST", "entradas/compartir", {"escritorios": [i], "puerto": 8000})
        h, = self.e.webs.huecos.values()
        antes = h.sena
        self.e.al_cambiar_dueno(self.p.a.escritorio(i), {"id": 1})
        self.assertNotEqual(h.sena, antes)
        self.assertEqual(self.p.a.todos("SELECT * FROM web_compartida"), [])

    async def test_sin_sitio(self):
        await self.activar()
        c, _, i = await self.con_escritorio()
        for p in range(4):
            self.assertEqual((await self.ped(c, "POST", f"entradas/{i}/web", {"puerto": 8000 + p}))[0], 200)
        self.assertEqual((await self.ped(c, "POST", f"entradas/{i}/web", {"puerto": 9000}))[0], 503)

    async def test_companeros(self):
        await self.activar()
        ana, _, i = await self.con_escritorio()
        ben, _ = await self.alumno_listo("ben")
        eva, _ = await self.alumno_listo("eva")
        self.p.a.hacer("UPDATE personas SET grupo='SMX 1A' WHERE usuario='ben'")
        self.p.a.hacer("UPDATE personas SET grupo='SMX 2B' WHERE usuario='eva'")
        abre = lambda c, p=8000: self.ped(c, "POST", f"entradas/{i}/web", {"puerto": p})
        self.assertEqual((await abre(ben))[0], 404)
        for malo in ({}, {"escritorios": [], "puerto": 1}, {"escritorios": "x", "puerto": 1}, {"escritorios": [i], "puerto": "1"}, {"escritorios": [i], "puerto": 0}):
            self.assertEqual((await self.ped(self.admin, "POST", "entradas/compartir", malo))[0], 400, malo)
        self.assertEqual((await self.ped(self.admin, "POST", "entradas/compartir", {"escritorios": [i, "nada"], "puerto": 8000}))[0], 404)
        self.assertEqual((await self.ped(ben, "GET", "entradas/companeros"))[1], [])
        self.assertEqual((await self.ped(self.admin, "POST", "entradas/compartir", {"escritorios": [i], "puerto": 8000}))[0], 200)
        self.assertEqual([(await abre(c, p))[0] for c, p in ((ben, 8000), (ben, 22), (eva, 8000))], [200, 404, 404])
        self.assertEqual([len((await self.ped(c, "GET", "entradas/companeros"))[1]) for c in (ana, ben, eva)], [0, 1, 0])
        self.p.a.hacer("INSERT INTO secundarios(persona, grupo) SELECT id, 'SMX 1A' FROM personas WHERE usuario='eva'")       # un grupo secundario cuenta igual
        self.assertEqual([(await abre(eva))[0], len((await self.ped(eva, "GET", "entradas/companeros"))[1])], [200, 1])
        x = (await self.ped(ben, "GET", f"entradas/{i}"))[1]
        self.assertNotIn("ssh", x)
        self.assertEqual((await self.ped(ben, "GET", f"entradas/{i}/puertos"))[0], 404)
        await self.ped(self.admin, "POST", "entradas/compartir", {"escritorios": [i], "puerto": None})
        self.assertEqual((await abre(ben))[0], 404)

    async def test_clase(self):
        await self.activar()
        _, _, i = await self.con_escritorio()
        s, d = await self.ped(self.admin, "GET", "entradas/clase?tipo=grupo&valor=general/SMX 1A")
        self.assertEqual((s, [e["id"] for e in d["escritorios"]], d["ssh"]), (200, [i], self.ssh_en))
        self.assertEqual((await self.ped(self.admin, "GET", "entradas/clase?tipo=x&valor=1"))[0], 400)
        self.assertEqual((await self.ped(self.admin, "GET", "entradas/clase?tipo=despliegue&valor=nada"))[0], 404)
        self.e.tuneles.puertos = mock.AsyncMock(return_value=[22, 8000])
        self.assertEqual([(await self.ped(self.admin, "GET", f"entradas/clase/{p}?tipo=grupo&valor=general/SMX 1A"))[1] for p in (8000, 80)], [{i: True}, {i: False}])

    # Escritorio remoto en el navegador
    async def test_rdp_pagina(self):
        r = await self.admin.get("/rdp")
        propia, resto = r.headers["Content-Security-Policy"], (await self.admin.get("/")).headers["Content-Security-Policy"]
        self.assertIn("'wasm-unsafe-eval'", propia)
        self.assertNotRegex(propia, "unsafe-inline|'unsafe-eval'|https?:")
        self.assertEqual(resto, CABECERAS["Content-Security-Policy"])
        self.assertNotIn("wasm", resto)

    def test_rdp_billete(self):
        w, ana, ben, e, otro = rdp_web.RdpWeb(SimpleNamespace(p=None), None), {"id": 2}, {"id": 3}, {"id": "a"}, {"id": "b"}
        b = w.dar(ana, e)
        self.assertEqual([w.usar(b, ben, e), w.usar(b, ana, otro), w.usar("", ana, e), w.usar(b, ana, e), w.usar(b, ana, e)], [False, False, False, True, False])
        b = w.dar(ana, e)
        w.billetes[b] = (*w.billetes[b][:2], time.monotonic() - 1)
        self.assertFalse(w.usar(b, ana, e))
        l = [w.dar(ana, e) for _ in range(20)]
        self.assertLessEqual(len(w.billetes), 5)
        self.assertTrue(w.usar(l[-1], ana, e))

    async def test_rdp_permisos(self):
        await self.activar()
        c, _, i = await self.con_escritorio()
        with mock.patch.object(rdp_web, "WEB", self.p.datos):
            self.assertIn("instalar.sh", (await self.ped(c, "POST", f"entradas/{i}/rdp", {}))[1]["error"])
            (self.p.datos / "ironrdp").mkdir()
            self.assertEqual((await self.ped(c, "POST", f"entradas/{i}/rdp", {}))[0], 403)      # no activado en ese escritorio


if __name__ == "__main__":
    unittest.main()
