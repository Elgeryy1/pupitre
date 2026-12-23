"""Prepara una copia sin sesiones. Cierra el portal original antes de lanzar Rust."""
from collections import defaultdict
from contextlib import closing
from pathlib import Path
import re
import sqlite3
import sys
import tempfile
import unittest
from yarl import URL

import aiohttp
from solo_base import Falso, MARCA, rust, web
from pruebas.test_portal import Caso
from pruebas.test_base_entrada import Reinicio
from pruebas.test_cuentas import Claves, CLAVE
from pruebas.test_personas import Personas


def inventario(app):
    # Las partes se registran tras las rutas del núcleo, en el orden de p.partes.
    rutas = [(r.method, r.resource.canonical) for r in app.router.routes()
             if r.method != "HEAD" and r.resource.canonical not in ("/", "/web", "/consola")]
    partes = [type(x).__module__.split(".")[-1] for x in app[web.PORTAL].partes for _ in x.rutas()]
    return list(zip(["portal"] * (len(rutas) - len(partes)) + partes, rutas, strict=True))


async def preparar(raiz):
    app = web.montar(raiz / "original", Falso())
    a = app[web.PORTAL].a
    app.freeze()
    try:
        await app.startup()
        datos = raiz / "copia"
        datos.mkdir(mode=0o700)
        with closing(sqlite3.connect(datos / "portal.db")) as db:
            a.db.backup(db)
            db.execute(f"PRAGMA application_id={MARCA}")
        assert not a.db.execute("PRAGMA application_id").fetchone()[0]
        return datos, inventario(app)
    finally:
        await app.shutdown()
        await app.cleanup()
        a.db.close()


async def consumir(respuesta):
    # TestClient guarda las respuestas de las pruebas originales hasta el cierre.
    # Con ClientSession hay que consumirlas aunque solo se miren las cabeceras.
    await respuesta.read()


class Cliente:
    def __init__(self, sesion):
        self.session = sesion
        self.get = sesion.get
        self.request = sesion.request


class Base(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        raiz = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.dir, self.rutas = await preparar(raiz)
        self.base = await self.enterAsyncContext(rust(self.dir))
        self.srv = self
        self.admin = await self.cliente()

    def make_url(self, ruta):
        return URL(self.base + ruta)

    async def cliente(self):
        return Cliente(await self.enterAsyncContext(aiohttp.ClientSession(
            base_url=self.base, raise_for_status=consumir, cookie_jar=aiohttp.CookieJar(unsafe=True))))

    ped = Caso.ped
    configurar = Caso.configurar

class Categorias(Base):
    bien = Personas.bien
    mal = Personas.mal
    ve = Personas.ve
    test_categorias = Personas.test_categorias

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.assertEqual((await self.configurar())[0], 200)

    async def entra(self, usuario, rol):
        alta = await self.bien(self.admin, "personas", dict(nombre=usuario.title(), usuario=usuario, rol=rol))
        c = await self.cliente()
        await self.bien(c, "entrar", dict(usuario=usuario, clave=alta["clave"]))
        await self.bien(c, "clave", dict(actual=alta["clave"], nueva=CLAVE))
        return c, alta["id"]


class Autonomo(Base):
    test_primer_acceso = Caso.test_primer_acceso
    test_freno_y_claves = Caso.test_freno_y_claves
    test_cabeceras_y_estaticos = Caso.test_cabeceras_y_estaticos

    test_lo_estatico_se_comprueba_siempre = Reinicio.test_lo_estatico_se_comprueba_siempre

    alumno = Caso.alumno
    bien = Claves.bien
    mal = Claves.mal
    ver = Claves.ver
    cambia = Claves.cambia
    NORMAS = Claves.NORMAS
    normas = Claves.normas
    test_cuantos_de_cada_clase = Claves.test_cuantos_de_cada_clase

    async def alguien(self, usuario):
        # El original prepara las cuentas directamente en SQLite. Aquí se usa HTTP.
        self.assertEqual((await self.configurar())[0], 200)
        c, alta = await self.alumno(usuario)
        await self.cambia(c, alta["clave"], CLAVE)
        return c, alta["id"]

    async def test_temporal(self):
        self.assertEqual((await self.configurar())[0], 200)
        c, alta = await self.alumno("ana")
        self.assertEqual((await self.ver(c, "yo"))["persona"]["cambiar"], 1)
        await self.mal(403, c, "GET", "cuota")
        await self.cambia(c, alta["clave"], "corta", 400)
        await self.cambia(c, alta["clave"], CLAVE)
        await self.ver(c, "cuota")
        await self.normas("alumno", ultimas=3)
        await self.cambia(c, CLAVE, "Otra contraseña larga")
        await self.cambia(c, "Otra contraseña larga", CLAVE, 400)
        ruta = f"personas/{alta['id']}/clave"
        await self.mal(403, c, "POST", ruta, {})
        nueva = await self.bien(self.admin, "POST", ruta)
        await self.mal(401, c, "GET", "cuota")
        await self.bien(c, "POST", "entrar", dict(usuario="ana", clave=nueva["clave"]))
        await self.cambia(c, nueva["clave"], "Otra contraseña larga", 400)
        await self.cambia(c, nueva["clave"], "Contraseña diferente")
        await self.normas("alumno", propia=False)
        await self.cambia(c, "Contraseña diferente", CLAVE)

    async def test_rutas(self):
        pendientes = defaultdict(list)
        atendidas = defaultdict(list)
        valores = dict(que="sesion", cid="general", rol="docente", pid="1", id="abcdef123456")
        for parte, (metodo, ruta) in self.rutas:
            valores["accion"] = "editar" if ruta == "/api/medios/{id}/{accion}" else "apagar"
            valores["id"] = "1" if re.match("/api/(redes|reservas|recados|reglas|horarios|acceso/avisos)/", ruta) else "abcdef123456"
            valores["que"] = "redes" if ruta.startswith("/api/recursos/") else "sesion"
            camino = re.sub(r"{(\w+)}", lambda m: valores.get(m[1], "1"), ruta)
            async with self.admin.request(metodo, camino, json={} if metodo == "POST" else None,
                                          headers={"Origin": self.base}, allow_redirects=False) as r:
                pagina = ruta in ("/ver", "/rdp", "/enlace", "/raiz.crt", "/moodle/entrar")
                self.assertEqual(r.headers["Cache-Control"], "no-cache" if pagina else "no-store")
                if r.status == 501:
                    self.assertIn("modo solo", (await r.json())["error"])
                    pendientes[parte].append(f"{metodo} {ruta}")
                else:
                    publica = pagina or ruta in ("/api/yo", "/api/salir", "/api/acceso/entrada", "/api/manual/entrada")
                    if ruta in ("/api/acceso/registro", "/api/acceso/registro/mirar", "/raiz.crt",
                                "/api/acceso/saml/{prov}/metadatos",
                                "/api/enlace/ver", "/api/enlace/encender", "/api/enlace/reiniciar", "/api/enlace/pantalla", "/api/enlace/sonido"):
                        esperado = 404
                    elif ruta in ("/api/acceso/correo/confirmar", "/api/acceso/recuperar/poner"):
                        esperado = 410
                    elif re.match(r"/api/acceso/((ir|vuelta|saml)/{prov}|fin$|saml/{prov}/salida)", ruta) and not ruta.endswith("/metadatos"):
                        esperado = 303
                    elif ruta == "/api/acceso/recuperar":
                        esperado = 409
                    elif re.match(r"/api/(lti/(entrar|vuelta|fin|hueco/.*)|moodle/pase(/ver)?)$", ruta) or (metodo, ruta) == ("POST", "/api/lti/alta"):
                        esperado = 403
                    elif ruta == "/moodle/entrar":
                        esperado = 303
                    elif ruta in ("/api/lti/claves", "/api/lti/alta"):
                        esperado = 200
                    else:
                        esperado = 403 if ruta == "/api/configurar" else 200 if publica else 401
                    self.assertEqual(r.status, esperado, (metodo, ruta))
                    atendidas[parte].append(f"{metodo} {ruta}")
        for parte in sorted(pendientes.keys() | atendidas.keys()):
            print(parte, len(atendidas[parte]), "atendidas,", len(pendientes[parte]), "pendientes")
            if "--detalle" in sys.argv:
                print(*pendientes[parte], sep="\n")
        self.assertIn("POST /api/festivos", atendidas["recursos"])
        self.assertEqual(set(atendidas["portal"]), {"GET /api/yo", "POST /api/salir", "POST /api/configurar", "POST /api/entrar","POST /api/clave","POST /api/personas","POST /api/personas/{pid}/clave","DELETE /api/personas/{pid}","DELETE /api/escritorios/{id}","POST /api/escritorios/{id}/{accion}","POST /api/escritorios","POST /api/grupo","GET /api/escritorios/{id}/miniatura","GET /api/escritorios/{id}/pantalla","GET /api/estado","POST /api/clase","POST /api/plantillas"})
        self.assertEqual(len(atendidas["personas"]),35)
        self.assertEqual(len(atendidas["windows"]), 4)
        self.assertEqual(len(atendidas["cuidado"]), 6)
        self.assertEqual(len(atendidas["asistente"]), 8)
        self.assertEqual(len(atendidas["moodle"]), 27)
        self.assertEqual(len(atendidas["practicas"]), 30)
        self.assertEqual(sum(map(len, atendidas.values())), 343)
        self.assertEqual(pendientes["entradas"], [])


if __name__ == "__main__":
    unittest.main(argv=[sys.argv[0]], defaultTest=["Autonomo", "Categorias"])
