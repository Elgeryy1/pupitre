"""Pruebas de la parte «equipos» con motor y almacén simulados. Uso: python -m unittest pruebas.test_equipos"""
import asyncio, io, socket, ssl, subprocess, time, unittest
from unittest import mock
from xml.etree import ElementTree as ET
from aiohttp import web as aw
from vdi import descarga, hardware, web, windows
from vdi.almacen import Problema
from vdi.hardware import SIN
from vdi.motor import xml_dominio
from vdi.partes import equipos
from pruebas import test_portal as base

ISO = b"\0" * 32769 + b"CD001" + b"\1" * 60000


class Almacen:
    """Volúmenes en memoria. Lo escrito solo cuenta al cerrar, como en libvirt."""
    def __init__(self, m):
        self.m, self.v, self.tpm = m, {}, []
    def crudo(self, n, tam, lectura=False): self.v[n] = bytearray(tam); self.m.discos.add(n)
    def volcar(self, n, desde, largo):
        yo, trozos = self, bytearray()
        class V:
            def escribir(_, d): trozos.extend(d)
            def cerrar(_): yo.v[n][desde:desde + len(trozos)] = trozos
            def abortar(_): pass
        return V()
    def leer(self, n, desde, largo): return bytes(self.v[n][desde:desde + largo])
    def copiar(self, a, b): self.m.discos.add(b)
    def preparar_nvram(self, e, n, p=None): self.m.discos.add(n)
    def firmware(self, clase, ver=False): return f"/d/{clase}.fd"
    def olvidar_tpm(self, u): self.tpm.append(u)


class Motor(base.Falso):
    ultimo = None
    def disco_vacio(self, n, gb):
        if n not in self.discos: self.nuevo(n, gib=gb)
        self.vacio = (n, gb)
    def reset(self, u): pass
    def limpiar_identidad(self, u): self.limpio = u
    def encender(self, e):
        r = ET.fromstring(xml_dominio(e, "vdi-" + e["id"], "/d/" + e["volumen"], None))
        for f in self.adornos: f(e, r)
        self.ultimo = r
        super().encender(e)
    def xml(self, e): return "<domain/>"


class Equipos(base.Caso):
    async def abrir(self):
        if not isinstance(self.m, Motor): self.m = Motor()
        await super().abrir()
        self.q = self.p.por_nombre["equipos"]
        self.t = self.q.t = Almacen(self.m)

    async def put(self, c, ruta, dato):
        r = await c.put("/api/" + ruta, data=dato, headers={"Origin": str(self.srv.make_url("")).rstrip("/")})
        return r.status, await r.json()

    async def medio(self, c=None, dato=ISO, tipo="iso"):
        c = c or self.admin
        s, d = await self.ped(c, "POST", "medios", dict(nombre="Debian", tipo=tipo, tam=len(dato), archivo="d.iso"))
        self.assertEqual(s, 201, d)
        s, x = await self.put(c, f"medios/{d['id']}/datos?desde=0", dato)
        self.assertEqual((s, x["listo"]), (200, True), x)
        return d["id"]

    async def nuevo(self, c=None, **x):
        s, d = await self.ped(c or self.admin, "POST", "escritorios", {**dict(nombre="W", ram=1024, cpu=1, red="internet", so="linux", encender=False), **x})
        self.assertEqual(s, 201, d)
        await self.hasta(d["id"], "listo" if x.get("encender") else "apagado")
        return d["id"]

    async def calma(self):
        for _ in range(20): await asyncio.sleep(0.01)

    def ya_preparado(self, i):
        """Como si ya se hubiera usado dentro el CD de preparación. Lo suyo se prueba en test_windows."""
        for n, f in (("listo", lambda m, u: True), ("generalizar", lambda m, u: None)): mock.patch.object(windows, n, f).start()
        self.p.a.hacer("UPDATE escritorios SET windows='preparado' WHERE id=?", i)

    async def desaparece(self, i):
        for _ in range(100):
            await self.p.s.conciliar(); await asyncio.sleep(0.01)
            if not self.p.a.escritorio(i): return
        self.fail("sigue ahí")

    # Medios
    async def test_subida_por_trozos(self):
        await self.configurar()
        s, d = await self.ped(self.admin, "POST", "medios", dict(nombre="Debian", tipo="iso", tam=len(ISO)))
        i = d["id"]
        self.assertEqual((await self.put(self.admin, f"medios/{i}/datos?desde=0", ISO[:50000]))[1], {"recibido": 50000, "listo": False})
        s, x = await self.put(self.admin, f"medios/{i}/datos?desde=0", ISO[:10])
        self.assertEqual((s, x["recibido"]), (409, 50000))          # el navegador se vuelve a situar solo
        self.assertEqual((await self.put(self.admin, f"medios/{i}/datos?desde=50000", ISO))[0], 413)
        self.assertEqual((await self.put(self.admin, f"medios/{i}/datos?desde=50000", ISO[50000:]))[1]["listo"], True)
        m = self.p.a.uno("SELECT * FROM medios WHERE id=?", i)
        self.assertEqual((m["estado"], bytes(self.t.v[m["volumen"]])), ("listo", ISO))
        self.assertEqual((await self.put(self.admin, f"medios/{i}/datos?desde={len(ISO)}", b"x"))[0], 409)

    async def test_corte_a_mitad(self):
        await self.configurar()
        _, d = await self.ped(self.admin, "POST", "medios", dict(nombre="Debian", tipo="iso", tam=len(ISO)))
        g, host = [x.value for x in self.admin.session.cookie_jar][0], f"127.0.0.1:{self.srv.port}"
        _, w = await asyncio.open_connection("127.0.0.1", self.srv.port)
        w.write(f"PUT /api/medios/{d['id']}/datos?desde=0 HTTP/1.1\r\nHost: {host}\r\nOrigin: http://{host}\r\nCookie: vdi_sesion={g}\r\nContent-Length: {len(ISO)}\r\n\r\n".encode() + ISO[:45000])
        await w.drain(); await asyncio.sleep(0.2); w.close()
        for _ in range(100):
            n = self.p.a.uno("SELECT recibido n FROM medios")["n"]
            if n: break
            await asyncio.sleep(0.02)
        self.assertEqual(n, 45000)
        self.assertTrue((await self.put(self.admin, f"medios/{d['id']}/datos?desde={n}", ISO[n:]))[1]["listo"])
        self.assertEqual(bytes(next(iter(self.t.v.values()))), ISO)

    async def test_formatos_y_limites(self):
        await self.configurar()
        for d in (dict(tam=0), dict(tam="9"), dict(tam=13 * 2**30), dict(tam=100), dict(tipo="qcow2"), dict(nombre=""), dict(tipo="disquete", tam=1000), dict(tam=True)):
            s, _ = await self.ped(self.admin, "POST", "medios", {**dict(nombre="M", tipo="iso", tam=99999), **d})
            self.assertIn(s, (400, 413), d)
        for malo in (b"QFI\xfb" + ISO[4:], b"\0" * 90000, b"MZ" * 45000):
            _, d = await self.ped(self.admin, "POST", "medios", dict(nombre="M", tipo="iso", tam=len(malo)))
            self.assertEqual((await self.put(self.admin, f"medios/{d['id']}/datos?desde=0", malo))[0], 415)
        await self.calma()
        self.assertEqual((self.p.a.todos("SELECT * FROM medios"), self.m.discos), ([], {web.BASE}))
        await self.medio(dato=b"\0" * 1474560, tipo="disquete")
        with mock.patch.object(self.m, "espacio", lambda: {"libre": 20 * 2**30 + 1000, "total": 1}):
            self.assertEqual((await self.ped(self.admin, "POST", "medios", dict(nombre="M", tipo="iso", tam=99999)))[0], 507)

    async def test_permisos_de_medios(self):
        await self.configurar()
        doc, _ = await self.entra("doc", "docente"); otro, _ = await self.entra("otro", "docente"); ana, a = await self.alumno_listo("ana")
        i = await self.medio(doc)
        async def ve(c): return [m["id"] for m in (await self.ped(c, "GET", "estado"))[1]["medios"]]
        self.assertEqual([await ve(c) for c in (self.admin, doc, otro, ana)], [[i], [i], [], []])
        self.assertEqual((await self.ped(ana, "POST", "medios", {}))[0], 403)
        for m, r in (("GET", ""), ("DELETE", ""), ("POST", "/compartir"), ("POST", "/editar")):
            self.assertEqual((await self.ped(otro, m, f"medios/{i}{r}", {}))[0], 404, r)
        self.assertEqual((await self.put(otro, f"medios/{i}/datos?desde=0", b"x"))[0], 404)
        pide = dict(nombre="W", ram=1024, cpu=1, red="internet", so="linux", medio=i)
        self.assertEqual((await self.ped(ana, "POST", "escritorios", pide))[0], 400)
        self.assertEqual(self.p.a.todos("SELECT * FROM escritorios"), [])
        self.assertEqual((await self.ped(doc, "POST", f"medios/{i}/compartir", dict(lista=[dict(con="todos")])))[0], 403)
        self.assertEqual((await self.ped(doc, "POST", f"medios/{i}/compartir", dict(lista=[dict(con="persona", valor=str(a))])))[0], 200)
        self.assertEqual((await ve(ana), await ve(otro)), ([i], []))
        self.assertEqual((await self.ped(ana, "POST", "escritorios", pide))[0], 201)

    async def test_borrar_medio(self):
        await self.configurar()
        i = await self.medio(); e = await self.nuevo(medio=i, encender=True)
        s, d = await self.ped(self.admin, "DELETE", f"medios/{i}")
        self.assertEqual(s, 409); self.assertIn("«W»", d["error"])
        self.assertEqual((await self.ped(self.admin, "GET", f"medios/{i}"))[1]["usan"][0]["nombre"], "W")
        await self.ped(self.admin, "POST", f"escritorios/{e}/apagar", {}); await self.hasta(e, "apagado")
        self.assertEqual((await self.ped(self.admin, "DELETE", f"medios/{i}"))[0], 200); await self.calma()
        self.assertFalse([x for x in self.m.discos if "medio" in x]); self.assertEqual(self.p.a.todos("SELECT * FROM escritorio_medios"), [])
        await self.ped(self.admin, "POST", f"escritorios/{e}/encender", {}); await self.hasta(e, "listo")

    async def test_medio_de_cuenta_borrada(self):
        await self.configurar()
        doc, d = await self.entra("doc", "docente"); i = await self.medio(doc)
        self.assertEqual((await self.ped(self.admin, "DELETE", f"personas/{d}"))[0], 200)
        self.assertEqual((await self.ped(self.admin, "GET", "estado"))[1]["medios"][0]["dueno_nombre"], "Jefa")            # pasa a quien ha borrado la cuenta
        self.assertEqual((await self.ped(self.admin, "DELETE", f"medios/{i}"))[0], 200)

    # Descarga por dirección
    def test_solo_direcciones_publicas(self):
        for ip in ("10.0.0.1", "127.0.0.1", "192.168.1.1", "172.17.0.1", "169.254.169.254", "100.64.0.1", "0.0.0.0", "224.0.0.1", "255.255.255.255", "::1", "::", "fe80::1%eth0", "fd00::1",
                   "::ffff:10.0.0.1", "2002:0a00:0001::1", "64:ff9b::a00:1", "2001:0:1::1", "ff02::1", "::10.0.0.1", "192.0.2.1", "198.18.0.1"):
            self.assertFalse(descarga.publica(ip), ip)
        for ip in ("151.101.2.132", "2a04:4e42::644"):
            self.assertTrue(descarga.publica(ip), ip)
        for u in ("http://deb.debian.org/a.iso", "https://deb.debian.org:8443/a", "https://a:b@deb.debian.org/a", "file:///etc/passwd", "https:///a", "", None, 7, "https://" + "a" * 3000,
                  "https://127.0.0.1/a", "https://[::1]/a", "https://10.77.0.1/a", "ftp://x/y", "https://[::ffff:192.168.1.1]/"):
            with self.assertRaises(Problema, msg=str(u)): descarga.revisar(u)

    async def test_nombres_que_llevan_dentro(self):
        for u in ("https://localhost/a", "https://127.1/a", "https://2130706433/a", "https://0x7f000001/a"):
            with self.assertRaises(Problema, msg=u):
                async with descarga.abrir(u): self.fail(u)
        # Un nombre con una dirección pública y otra privada tampoco vale.
        async def dos(*a, **k): return [(socket.AF_INET, 1, 6, "", (ip, 443)) for ip in ("151.101.2.132", "10.0.0.1")]
        with mock.patch.object(asyncio.get_running_loop(), "getaddrinfo", dos), self.assertRaises(Problema):
            await descarga.Publicas().resolve("mixto.example", 443)

    async def servidor(self, ver):
        """Servidor https de verdad en esta máquina. Para llegar a él se relaja «publica» solo con su dirección."""
        c, k = str(self.dir / "c.pem"), str(self.dir / "k.pem")
        subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1", "-subj", "/CN=medios.test", "-addext", "subjectAltName=DNS:medios.test", "-keyout", k, "-out", c], check=True, capture_output=True)
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER); ctx.load_cert_chain(c, k)
        ap = aw.Application(); ap.router.add_get("/{x:.*}", ver)
        rn = aw.AppRunner(ap, shutdown_timeout=0.1); await rn.setup(); st = aw.TCPSite(rn, "127.0.0.1", 0, ssl_context=ctx); await st.start()
        self.addAsyncCleanup(rn.cleanup)
        bucle = asyncio.get_running_loop()
        puerto, real, res = st._server.sockets[0].getsockname()[1], descarga.publica, bucle.getaddrinfo
        async def dns(h, p, **m): return await res("127.0.0.1" if h == "medios.test" else h, p, **m)
        for o, n, v in ((descarga, "PUERTO", puerto), (descarga, "TLS", ssl.create_default_context(cafile=c)), (descarga, "publica", lambda ip: ip == "127.0.0.1" or real(ip)), (bucle, "getaddrinfo", dns)):
            mock.patch.object(o, n, v).start()
        return f"https://medios.test:{puerto}"

    async def baja(self, url):
        s, d = await self.ped(self.admin, "POST", "medios", dict(nombre="R", tipo="iso", url=url)); self.assertEqual(s, 201, d)
        return await self.termina(d["id"])

    async def termina(self, i):
        for _ in range(900):
            m = self.p.a.uno("SELECT * FROM medios WHERE id=?", i)
            if m["estado"] != "bajando" and i not in self.q.bajadas: return m
            await asyncio.sleep(0.02)
        self.fail("no termina")

    async def test_descarga(self):
        await self.configurar(); cortes = [1]
        async def ver(r):
            x = r.match_info["x"]
            if x == "salta": raise aw.HTTPFound("/bueno.iso")
            if x == "dentro": raise aw.HTTPFound("https://192.168.1.1/")
            if x == "llano": raise aw.HTTPFound("http://medios.test/a.iso")
            if x == "vueltas": raise aw.HTTPFound("/vueltas")
            if x == "no.iso": return aw.Response(body=b"<html>" * 20000)
            if x == "corta.iso":
                desde = int((r.headers.get("Range") or "bytes=0-")[6:-1])
                if cortes:
                    cortes.pop(); s = aw.StreamResponse(headers={"Content-Length": str(len(ISO))}); await s.prepare(r); await s.write(ISO[:50000]); await asyncio.sleep(0.2); r.transport.abort(); return s
                self.pidio = desde
                return aw.Response(status=206, body=ISO[desde:], headers={"Content-Range": f"bytes {desde}-{len(ISO) - 1}/{len(ISO)}"})
            if x == "sinlargo.iso":
                s = aw.StreamResponse(); s.enable_chunked_encoding(); await s.prepare(r); await s.write(ISO); return s
            return aw.Response(body=ISO) if x == "bueno.iso" else aw.Response(status=404)
        u = await self.servidor(ver)
        for x in ("bueno.iso", "salta"):
            m = await self.baja(f"{u}/{x}"); self.assertEqual((m["estado"], bytes(self.t.v[m["volumen"]])), ("listo", ISO), m)
        for x, dice in (("dentro", "https://"), ("llano", "https://"), ("vueltas", "vueltas"), ("no.iso", "ISO"), ("falta", "404"), ("sinlargo.iso", "cuánto")):
            m = await self.baja(f"{u}/{x}"); self.assertEqual(m["estado"], "error", x); self.assertIn(dice, m["aviso"])
        m = await self.baja(f"{u}/corta.iso"); self.assertEqual((m["estado"], bytes(self.t.v[m["volumen"]])), ("listo", ISO), m); self.assertEqual(self.pidio, 50000)
        self.assertEqual((await self.ped(self.admin, "POST", "medios", dict(nombre="R", tipo="iso", url="https://192.168.1.1/a.iso")))[0], 400)

    async def test_redireccion_a_la_red_local(self):
        await self.configurar()
        async def ver(r): raise aw.HTTPFound(f"https://{r.match_info['x']}:{descarga.PUERTO}/")
        u = await self.servidor(ver)
        for x in ("192.168.1.1", "10.77.0.1", "169.254.169.254"):
            m = await self.baja(f"{u}/{x}"); self.assertEqual((m["estado"], m["aviso"]), ("error", descarga.FUERA))

    async def test_detener_y_reintentar(self):
        await self.configurar(); frena = [True]
        async def ver(r):
            desde = int((r.headers.get("Range") or "bytes=0-")[6:-1])
            s = aw.StreamResponse(status=206 if desde else 200, headers={"Content-Length": str(len(ISO) - desde), **({"Content-Range": f"bytes {desde}-{len(ISO) - 1}/{len(ISO)}"} if desde else {})})
            await s.prepare(r); await s.write(ISO[desde:50000])
            while frena[0]: await asyncio.sleep(0.02)
            await s.write(ISO[max(desde, 50000):]); return s
        u = await self.servidor(ver)
        _, d = await self.ped(self.admin, "POST", "medios", dict(nombre="R", tipo="iso", url=u + "/a.iso")); i = d["id"]
        for _ in range(200):
            if self.q.progreso.get(i, (0,))[0] == 50000: break
            await asyncio.sleep(0.02)
        self.assertEqual((await self.ped(self.admin, "GET", "estado"))[1]["medios"][0]["recibido"], 50000)
        await self.ped(self.admin, "POST", f"medios/{i}/detener", {}); m = await self.termina(i)
        self.assertEqual((m["estado"], m["aviso"], m["recibido"]), ("error", "Descarga detenida.", 50000))
        frena[0] = False
        self.assertEqual((await self.ped(self.admin, "POST", f"medios/{i}/reintentar", {}))[0], 200); m = await self.termina(i)
        self.assertEqual((m["estado"], bytes(self.t.v[m["volumen"]])), ("listo", ISO))

    async def test_descarga_interrumpida_por_caida(self):
        await self.configurar(); i = await self.medio()
        self.p.a.hacer("UPDATE medios SET estado='bajando', origen='https://x/' WHERE id=?", i)
        await self.cerrar(); await self.abrir()
        self.assertIn("Reintentar", self.p.a.uno("SELECT aviso FROM medios")["aviso"])

    # Crear desde cero
    async def test_desde_un_medio(self):
        await self.configurar(); self.p.a.ajustar("papelera", dict(horas=0))
        i = await self.medio(); e = await self.nuevo(medio=i, so="win11", ram=4096, cpu=2, disco_gb=80, firmware="bios", tpm=False, encender=True, detalle="Prueba")
        x, r = self.p.a.escritorio(e), self.m.ultimo
        self.assertEqual((x["plantilla"], x["firmware"], x["tpm"], x["disco_bus"], x["detalle"], self.m.vacio), (SIN, "segura", 1, "sata", "Prueba", (x["volumen"], 80)))
        self.assertEqual((r.find("os/loader").get("secure"), r.find("features/smm").get("state"), r.find("devices/tpm/backend").attrib), ("yes", "on", dict(type="emulator", version="2.0", persistent_state="yes")))
        self.assertEqual((r.find("clock").get("offset"), r.find("cpu/topology").get("cores"), r.find("devices/interface/model").get("type"), r.find("devices/video/model").get("type")), ("localtime", "2", "e1000e", "vga"))
        self.assertIsNotNone(r.find("features/hyperv/relaxed"))
        self.assertEqual([x.get("enabled") for x in r.find("pm")], ["no", "no"])
        d = r.findall("devices/disk")
        self.assertEqual([(k.get("device"), k.find("target").get("dev"), k.find("boot").get("order")) for k in d], [("disk", "sda", "1"), ("cdrom", "sdb", "2")])
        self.assertEqual((d[1].find("driver").get("type"), r.findall("os/boot")), ("raw", []))
        est = (await self.ped(self.admin, "GET", "estado"))[1]
        self.assertEqual((est["escritorios"][0]["plantilla_nombre"], [p["id"] for p in est["plantillas"]]), ("Windows 11", ["debian13xfce"]))
        self.assertEqual((await self.ped(self.admin, "POST", f"escritorios/{e}/restaurar", {}))[0], 409)
        self.assertEqual((await self.ped(self.admin, "POST", "escritorios", dict(nombre="X", ram=1024, cpu=1, red="internet", plantilla=SIN)))[0], 400)
        self.assertEqual((await self.ped(self.admin, "DELETE", "plantillas/" + SIN))[0], 404)
        self.assertEqual((await self.ped(self.admin, "DELETE", f"escritorios/{e}"))[0], 200)
        await self.desaparece(e); await self.calma()
        self.assertEqual((self.t.tpm, [v for v in self.m.discos if e in v]), ([x["uuid"]], []))

    async def test_creacion_no_valida(self):
        await self.configurar(); i = await self.medio()
        for x in (dict(so="dos"), dict(so=None), dict(so=["linux"]), dict(medio="no"), dict(medio=5), dict(disco_gb=0), dict(disco_gb=9999), dict(disco_gb="64"), dict(firmware="x"), dict(video="x"), dict(medios="x"),
                  dict(medios=["no"]), dict(apagar_tras=3), dict(ram=1)):
            s, _ = await self.ped(self.admin, "POST", "escritorios", {**dict(nombre="W", ram=1024, cpu=1, red="internet", so="linux", medio=i), **x})
            self.assertEqual(s, 400, x)
        self.assertEqual(self.p.a.todos("SELECT * FROM escritorios"), [])

    async def test_sin_agente(self):
        await self.configurar(); self.m.prestos = False         # el invitado nunca contesta
        e = await self.nuevo(medio=await self.medio(), encender=True)
        for que in ("reiniciar", "reset"):
            self.assertEqual((await self.ped(self.admin, "POST", f"escritorios/{e}/{que}", {}))[0], 200); await self.hasta(e, "listo")
        with mock.patch.object(self.m, "apagar", lambda u: None):   # tampoco atiende al botón de apagado
            await self.ped(self.admin, "POST", f"escritorios/{e}/apagar", {}); await self.calma(); await self.p.s.conciliar()
            self.assertEqual(self.p.a.escritorio(e)["estado"], "apagando")
            self.p.s.desde[e] -= 46; await self.hasta(e, "apagado")

    async def test_plantilla_de_instalacion_propia(self):
        await self.configurar(); self.p.a.ajustar("papelera", dict(horas=0)); e = await self.nuevo(medio=await self.medio(), so="win11", encender=True); self.ya_preparado(e)
        self.assertEqual((await self.ped(self.admin, "POST", "plantillas", dict(escritorio=e, nombre="Win")))[0], 202); await self.hasta(e, "apagado")
        self.assertFalse(hasattr(self.m, "limpio"))
        t = [p for p in (await self.ped(self.admin, "GET", "estado"))[1]["plantillas"] if p["nombre"] == "Win"][0]
        self.assertEqual(t["so"], "win11")
        c = self.p.a.escritorio(await self.nuevo(plantilla=t["id"], so="linux"))
        self.assertEqual((c["so"], c["firmware"], c["tpm"], c["disco_bus"]), ("win11", "segura", 1, "sata"))
        g1 = c["nvram"]
        await self.ped(self.admin, "POST", f"escritorios/{c['id']}/encender", {}); await self.hasta(c["id"], "listo")
        self.assertIn(g1, self.m.discos)
        await self.ped(self.admin, "POST", f"escritorios/{c['id']}/restaurar", {}); await self.hasta(c["id"], "listo")
        self.assertNotIn(g1, self.m.discos); self.assertIn(self.p.a.escritorio(c["id"])["nvram"], self.m.discos)
        await self.ped(self.admin, "DELETE", f"escritorios/{c['id']}"); await self.desaparece(c["id"])
        self.assertEqual((await self.ped(self.admin, "DELETE", "plantillas/" + t["id"]))[0], 200); await self.calma()
        self.assertFalse([x for x in self.m.discos if "plantilla" in x])

    # Editar
    async def test_editar(self):
        await self.configurar()
        i = await self.medio(); f = await self.medio(dato=b"\0" * 1474560, tipo="disquete"); e = await self.nuevo(plantilla="debian13xfce")
        ed = lambda **d: self.ped(self.admin, "POST", f"equipos/{e}", d)
        self.assertEqual((await ed(nombre="Nuevo", detalle="Hola", ram=2048, cpu=2, red="aislada", arranque="cd", medios=[i, f], video="vga", disco_bus="sata", tarjeta_red="e1000e", disco2=10))[0], 200)
        await self.ped(self.admin, "POST", f"escritorios/{e}/encender", {}); await self.hasta(e, "listo"); r = self.m.ultimo
        self.assertEqual([(d.get("device"), d.find("target").get("dev"), (d.find("boot").get("order") if d.find("boot") is not None else None)) for d in r.findall("devices/disk")],
                         [("disk", "sda", "3"), ("disk", "sdb", None), ("cdrom", "sdc", "1"), ("floppy", "fda", "2")])
        self.assertEqual((r.findtext("memory"), r.find("devices/interface"), self.m.vacio[1]), ("2048", None, 10))
        self.assertEqual((await ed(ram=1024))[0], 409); self.assertEqual((await ed(nombre="Otra vez", ram=2048))[0], 200)
        await self.ped(self.admin, "POST", f"escritorios/{e}/apagar", {}); await self.hasta(e, "apagado")
        for d in (dict(ram=5), dict(cpu="2"), dict(red="x"), dict(arranque="red"), dict(medios=[i] * 2), dict(medios=["a"]), dict(medios={}), dict(video=""), dict(disco2=20), dict(disco2=-1), dict(nombre=""), dict(apagar_tras=5), dict(apagar_inactivo="9")):
            self.assertEqual((await ed(**d))[0], 400, d)
        d2 = self.p.a.escritorio(e)["disco2"]; self.assertIn(d2, self.m.discos)
        self.assertEqual((await ed(disco2=0, medios=[]))[0], 200); await self.calma(); self.assertNotIn(d2, self.m.discos)

    async def test_quien_edita(self):
        await self.configurar()
        ana, a = await self.alumno_listo("ana"); luis, l = await self.alumno_listo("luis"); doc, _ = await self.entra("doc", "docente")
        e = await self.nuevo(plantilla="debian13xfce", dueno=a)
        self.assertEqual((await self.ped(ana, "POST", f"equipos/{e}", dict(ram=2048)))[0], 403)
        for c in (luis, doc):
            for m, r in (("POST", ""), ("POST", "/seguir"), ("GET", "/aviso"), ("GET", "/portada"), ("DELETE", "/portada")):
                self.assertEqual((await self.ped(c, m, f"equipos/{e}{r}", {}))[0], 404, r)
        self.assertEqual([(await self.ped(c, "GET", f"equipos/{e}/xml"))[0] for c in (doc, self.admin)], [403, 200])
        self.assertEqual((await self.ped(ana, "POST", f"equipos/{e}/dueno", dict(dueno=l)))[0], 403)
        self.assertEqual((await self.ped(self.admin, "POST", f"equipos/{e}/dueno", dict(dueno=l)))[0], 200)
        self.assertEqual([len((await self.ped(c, "GET", "estado"))[1]["escritorios"]) for c in (ana, luis)], [0, 1])
        self.assertEqual((await self.ped(luis, "DELETE", f"escritorios/{e}"))[0], 403)
        propio = await self.nuevo(doc, plantilla="debian13xfce")
        self.assertEqual([(await self.ped(doc, "POST", f"equipos/{propio}", d))[0] for d in (dict(ram=2048), dict(servidor=True))], [200, 403])
        self.assertEqual((await self.ped(self.admin, "POST", f"equipos/{propio}", dict(servidor=True, temporal=True)))[0], 400)
        self.assertEqual((await self.ped(doc, "POST", f"equipos/{propio}/dueno", dict(dueno=a)))[0], 400)

    async def test_portada(self):
        from PIL import Image
        await self.configurar(); e = await self.nuevo(plantilla="debian13xfce")
        def foto(f, tam=(900, 900)): b = io.BytesIO(); Image.new("RGB", tam, "red").save(b, f); return b.getvalue()
        self.assertEqual((await self.put(self.admin, f"equipos/{e}/portada", foto("PNG") + b"SECRETO"))[0], 200)
        r = await self.admin.get(f"/api/equipos/{e}/portada"); d = await r.read()
        self.assertEqual((r.content_type, Image.open(io.BytesIO(d)).size, b"SECRETO" in d), ("image/jpeg", (640, 360), False))
        v = self.p.a.escritorio(e)["portada"]; self.assertGreater(v, 0)
        for malo, est in ((b"<svg/>", 400), (foto("GIF"), 400), (foto("PNG", (9000, 9000)), 400), (b"x" * (5 * 2**20 + 1), 413), (b"", 400)):
            self.assertEqual((await self.put(self.admin, f"equipos/{e}/portada", malo))[0], est)
        self.assertEqual(self.p.a.escritorio(e)["portada"], v)
        self.assertEqual((await self.ped(self.admin, "DELETE", f"equipos/{e}/portada"))[0], 200)
        self.assertEqual((await self.admin.get(f"/api/equipos/{e}/portada")).status, 404)

    # Temporales, apagado automático y servidores
    async def test_temporal(self):
        await self.configurar(); e = await self.nuevo(plantilla="debian13xfce", temporal=True)
        await self.q.tarea(); self.assertTrue(self.p.a.escritorio(e))       # todavía no se ha usado
        await self.ped(self.admin, "POST", f"escritorios/{e}/encender", {}); await self.hasta(e, "listo")
        await self.ped(self.admin, "POST", f"escritorios/{e}/restaurar", {}); await self.hasta(e, "listo")
        self.m.vivos.clear(); await self.desaparece(e); await self.calma()
        self.assertEqual(self.m.discos, {web.BASE})

    async def test_apagado_automatico(self):
        self.p.a.ajustar("sesion", {"horas": 12, "inactiva": 0})       # con el reloj adelantado, si no, se cerraría por no tocar nada
        await self.configurar(); ana, a = await self.alumno_listo("ana")
        e = await self.nuevo(plantilla="debian13xfce", dueno=a, encender=True); s = await self.nuevo(plantilla="debian13xfce", encender=True)
        self.p.a.hacer("UPDATE escritorios SET servidor=1 WHERE id=?", s)
        self.assertEqual((await self.ped(ana, "POST", "apagado", {}))[0], 403)
        self.assertEqual((await self.ped(self.admin, "POST", "apagado", dict(categoria="general", tras=0, inactivo=30)))[0], 200)
        for d in (dict(tras=5, inactivo=0), dict(tras="60", inactivo=0), dict(tras=0)):
            self.assertEqual((await self.ped(self.admin, "POST", "apagado", dict(categoria="general", **d)))[0], 400)
        real, salto = time.time, [0]
        mock.patch.object(equipos.time, "time", lambda: real() + salto[0]).start()
        # Se mira la memoria de la parte y no la API: con el reloj adelantado, la sesión caduca.
        def ve(): self.q._apagados(); return self.q.avisados.get(e, (0, None))[1]
        self.assertIsNone(ve())
        salto[0] = 26 * 60; self.p.s.mirando[e] = 1; self.assertIsNone(ve())                # alguien lo mira
        self.p.s.mirando[e] = 0; salto[0] += 26 * 60; self.assertEqual(ve(), "inactividad")
        self.assertEqual((await self.ped(ana, "GET", "estado"))[1]["escritorios"][0]["apaga_por"], "inactividad")
        self.assertEqual((await self.ped(ana, "POST", f"equipos/{e}/seguir", {}))[0], 200); self.assertIsNone(ve())
        salto[0] += 3600; ve(); self.assertEqual(self.p.a.escritorio(e)["estado"], "listo")  # aunque se haya pasado, avisa antes
        parte, vistos = self.p.por_nombre["equipos"], []; cambia = parte.al_cambiar; parte.al_cambiar = lambda y, antes: (vistos.append((y["estado"], y["aviso"])), cambia(y, antes))
        salto[0] += 301; ve(); x = await self.hasta(e, "apagado"); self.assertIn("nadie", x["aviso"]); parte.al_cambiar = cambia
        self.assertEqual([(q, bool(m)) for q, m in vistos], [("apagando", False), ("apagado", True)])       # el motivo llega con el estado, no después
        self.assertEqual(self.p.a.escritorio(s)["estado"], "listo")
        await self.ped(self.admin, "POST", f"equipos/{e}", dict(apagar_tras=10)); await self.ped(self.admin, "POST", f"escritorios/{e}/encender", {}); await self.hasta(e, "listo")
        salto[0] += 301; self.assertEqual(ve(), "tiempo"); self.assertEqual((await self.ped(ana, "POST", f"equipos/{e}/seguir", {}))[0], 403)
        self.assertEqual((await self.ped(self.admin, "POST", f"equipos/{e}/seguir", {}))[0], 200); salto[0] += 600; self.assertIsNone(ve())

    async def test_clase_con_limite(self):
        await self.configurar()
        d = dict(grupo="SMX", nombres=["Ana"], plantilla="debian13xfce", ram=1024, cpu=1, red="internet", encender=False)
        for malo in ("5", "x", "²", None, 60): self.assertEqual((await self.ped(self.admin, "POST", "clase", {**d, "parar_solo": malo}))[0], 400, malo)
        self.assertEqual(self.p.a.todos("SELECT 1 FROM escritorios"), [])
        self.assertEqual((await self.ped(self.admin, "POST", "clase", {**d, "parar_solo": "60"}))[0], 200)
        self.assertEqual(self.p.a.uno("SELECT apagar_inactivo n FROM escritorios")["n"], 60)

    async def test_servidor_arranca_con_el_portal(self):
        await self.configurar(); e = await self.nuevo(plantilla="debian13xfce"); f = await self.nuevo(plantilla="debian13xfce")
        self.assertEqual((await self.ped(self.admin, "POST", f"equipos/{e}", dict(servidor=True)))[0], 200)
        await self.cerrar(); duerme = asyncio.sleep
        with mock.patch.object(equipos.asyncio, "sleep", lambda s: duerme(min(s, 0.05))):
            await self.abrir(); await duerme(0.3)
        await self.hasta(e, "listo"); self.assertEqual(self.p.a.escritorio(f)["estado"], "apagado")

    def test_xml_de_serie_intacto(self):
        e = dict(id="a", nombre="N", uuid="0" * 8 + "-0000-0000-0000-" + "0" * 12, volumen="v", ram=1024, cpu=1, red="internet", generacion=1, **hardware.DE_SERIE)
        r = ET.fromstring(xml_dominio(e, "n", "/d", "/b")); antes = ET.tostring(r)
        hardware.vestir(e, r)
        self.assertEqual(ET.tostring(r), antes)


# Las pruebas heredadas ya se ejecutan en test_portal.
for n in [n for n in dir(base.Caso) if n.startswith("test_") and n not in vars(Equipos)]:
    setattr(Equipos, n, None)

if __name__ == "__main__":
    unittest.main()
