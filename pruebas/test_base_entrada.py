"""Situaciones que ya han hecho fallar a otros portales de escritorios: medidas, relojes, certificados y sesiones al reiniciar. Motor simulado.
Uso: python -m unittest pruebas.test_base_entrada"""
import pathlib, ssl, tempfile, time, unittest
from unittest import mock
from vdi import servidor, tls, web
from pruebas.test_portal import Caso as Base


class Dominio:
    def __init__(self, u): self.u = u
    def UUIDString(self): return self.u
    def name(self): return "vdi-x"


class Medidas(Base):
    locals().update({n: None for n in dir(Base) if n.startswith("test_")})      # solo el andamio

    async def asyncSetUp(self):
        await super().asyncSetUp()
        await self.configurar()
        self.v = self.p.por_nombre["recursos"].servidor
        self.v.fijo, self.t, self.gasto = {"nombre": "x"}, 1000.0, 0
        self.m.c = mock.Mock()
        self.m.c.getAllDomainStats = lambda *_: [(Dominio(u), {"cpu.time": self.gasto, "balloon.rss": 2**20}) for u in self.m.vivos]

    async def test_dos_mirando_a_la_vez(self):
        """Quien pide las medidas un instante después de otra persona ve el mismo uso, no un hueco."""
        await self.hasta(await self.crear(1), "listo")
        with mock.patch.object(servidor.time, "monotonic", lambda: self.t):
            self.v.maquinas()
            self.t, self.gasto = 1005.0, int(5e9)               # un procesador entero durante 5 s
            self.assertEqual(self.v.maquinas()[0][0]["cpu"], 100)
            self.t, self.gasto = 1005.1, int(5.1e9)
            self.assertEqual(self.v.maquinas()[0][0]["cpu"], 100)
            self.t, self.gasto = 1010.0, int(5.1e9)             # y lo siguiente se mide desde la última buena
            self.assertLess(self.v.maquinas()[0][0]["cpu"], 5)

    async def test_volver_a_encender_no_da_un_uso_falso(self):
        i = await self.crear(1); await self.hasta(i, "listo")
        with mock.patch.object(servidor.time, "monotonic", lambda: self.t):
            self.gasto = int(900e9); self.v.maquinas()
            self.t, self.gasto = 1005.0, int(1e9)               # otra máquina con el mismo identificador: su cuenta empieza de cero
            self.assertEqual(self.v.maquinas()[0][0]["cpu"], 0)

    async def test_reloj_corregido(self):
        """El servidor arrancó con la hora adelantada: lo que apuntó «mañana» no sale en la gráfica ni se queda para siempre."""
        ahora = int(time.time())
        self.p.a.hacer("INSERT INTO muestras VALUES(?,99,1,2,7,NULL,1)", ahora + 40 * 86400)
        self.assertEqual([x for x in self.v.historia() if x["t"] > ahora + 300], [])
        self.v.anotar()
        self.assertEqual(self.p.a.uno("SELECT COUNT(*) n FROM muestras WHERE cuando>?", ahora + 300)["n"], 0)


class Buscar(Base):
    locals().update({n: None for n in dir(Base) if n.startswith("test_")})

    async def test_sin_mirar_tildes_ni_mayusculas(self):
        """En el registro se busca como se escribe: «angel nunez» encuentra a Ángel Núñez."""
        await self.configurar()
        _, d = await self.ped(self.admin, "POST", "personas", dict(usuario="angel", nombre="Ángel Núñez", grupo="G", rol="alumno"))
        await self.ped(await self.cliente(), "POST", "entrar", dict(usuario="angel", clave=d["clave"]))
        h = self.p.por_nombre["personas"].historial
        jefa = self.p.a.uno("SELECT * FROM personas WHERE usuario='jefa'")
        for x in ("Ángel", "ángel", "ANGEL", "nunez", "NÚÑEZ"):
            self.assertEqual([f["usuario"] for f in h.entradas(jefa, {"quien": x})], ["angel"], x)
        self.p.a.anotar("jefa", "Crea «ÁLGEBRA»", None)
        self.assertEqual(len(h.acciones(jefa, {"texto": "álgebra"})), 1)


class Reinicio(Base):
    locals().update({n: None for n in dir(Base) if n.startswith("test_")})

    async def test_la_sesion_aguanta_un_reinicio_del_portal(self):
        """Actualizar con gente dentro: la página abierta sigue valiendo al volver."""
        await self.configurar()
        galleta = next(iter(self.admin.session.cookie_jar)).value
        await self.cerrar(); await self.abrir()
        r = await self.admin.get("/api/estado", headers={"Cookie": f"{web.GALLETA}={galleta}"})
        self.assertEqual(r.status, 200)

    async def test_lo_estatico_se_comprueba_siempre(self):
        """Tras actualizar, el navegador no se queda con el código anterior: pregunta cada vez y, si no ha cambiado, no se baja."""
        r = await self.admin.get("/web/consola.js")
        self.assertEqual(r.headers["Cache-Control"], "no-cache"); self.assertTrue(r.headers["ETag"])
        self.assertEqual((await self.admin.get("/web/consola.js", headers={"If-None-Match": r.headers["ETag"]})).status, 304)


class Certificado(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory(); self.addCleanup(t.cleanup); self.d = pathlib.Path(t.name)

    def par(self, n):
        p = tls.Propia(self.d / n, ["localhost"]); p.poner_al_dia()
        todo = p.ruta("servidor.pem").read_bytes(); corte = todo.index(b"-----BEGIN CERTIFICATE")
        return todo[corte:], todo[:corte]

    def serie(self, t):
        """Número de serie del certificado que recibe un navegador."""
        from cryptography import x509
        c = ssl.create_default_context(); c.check_hostname, c.verify_mode = False, ssl.CERT_NONE
        a, b = ssl.MemoryBIO(), ssl.MemoryBIO()
        cli, srv = c.wrap_bio(a, b), t.ctx.wrap_bio(b, a, server_side=True)
        hechos = set()
        for _ in range(10):
            for x in (cli, srv):
                try: x.do_handshake(); hechos.add(x)
                except ssl.SSLWantReadError: pass
            if len(hechos) == 2: return x509.load_der_x509_certificate(cli.getpeercert(True)).serial_number
        self.fail("no hay saludo")

    def test_cambiar_solo_el_certificado_no_tumba_el_portal(self):
        """Lo renuevan a medias o con la clave de otro: se sigue con el que había, y el bueno entra en cuanto está completo."""
        (c1, k1), (c2, k2) = self.par("uno"), self.par("dos")
        cert, clave = self.d / "c.pem", self.d / "k.pem"
        cert.write_bytes(c1); clave.write_bytes(k1); clave.chmod(0o600)
        t = tls.Tls(cert, clave); antes = self.serie(t)
        for malo in (c2, b"", b"esto no es un certificado"):
            cert.write_bytes(malo)
            with self.assertRaises((ssl.SSLError, OSError)): t.renovar()
            self.assertEqual(self.serie(t), antes)
        cert.write_bytes(c2); clave.write_bytes(k2); t.renovar()
        self.assertNotEqual(self.serie(t), antes)

    def test_solo_cambia_la_clave(self):
        """La clave llega después que el certificado: el siguiente repaso lo arregla sin reiniciar."""
        (c1, k1), (c2, k2) = self.par("uno"), self.par("dos")
        cert, clave = self.d / "c.pem", self.d / "k.pem"
        cert.write_bytes(c1); clave.write_bytes(k1); clave.chmod(0o600)
        t = tls.Tls(cert, clave); cert.write_bytes(c2)
        with self.assertRaises(ssl.SSLError): t.renovar()
        antes = self.serie(t); clave.write_bytes(k2); t.renovar()
        self.assertNotEqual(self.serie(t), antes)


del Base
if __name__ == "__main__":
    unittest.main()
