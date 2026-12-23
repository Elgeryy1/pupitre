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


class Autonomo(unittest.IsolatedAsyncioTestCase):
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
    test_primer_acceso = Caso.test_primer_acceso
    test_freno_y_claves = Caso.test_freno_y_claves
    test_cabeceras_y_estaticos = Caso.test_cabeceras_y_estaticos

    test_lo_estatico_se_comprueba_siempre = Reinicio.test_lo_estatico_se_comprueba_siempre

    async def test_rutas(self):
        pendientes = defaultdict(list)
        atendidas = defaultdict(list)
        valores = dict(que="sesion", cid="general", rol="docente", pid="1", id="abcdef123456")
        for parte, (metodo, ruta) in self.rutas:
            camino = re.sub(r"{(\w+)}", lambda m: valores.get(m[1], "1"), ruta)
            async with self.admin.request(metodo, camino, json={} if metodo == "POST" else None,
                                          headers={"Origin": self.base}, allow_redirects=False) as r:
                self.assertEqual(r.headers["Cache-Control"], "no-store")
                if r.status == 501:
                    self.assertIn("modo solo", (await r.json())["error"])
                    pendientes[parte].append(f"{metodo} {ruta}")
                else:
                    publica = ruta in ("/api/yo", "/api/salir", "/api/acceso/entrada")
                    esperado = 403 if ruta == "/api/configurar" else 200 if publica else 401
                    self.assertEqual(r.status, esperado, (metodo, ruta))
                    atendidas[parte].append(f"{metodo} {ruta}")
        for parte in sorted(pendientes.keys() | atendidas.keys()):
            print(parte, len(atendidas[parte]), "atendidas,", len(pendientes[parte]), "pendientes")
            if "--detalle" in sys.argv:
                print(*pendientes[parte], sep="\n")
        self.assertIn("POST /api/festivos", atendidas["recursos"])
        self.assertEqual(set(atendidas["portal"]), {"GET /api/yo", "POST /api/salir", "POST /api/configurar", "POST /api/entrar"})
        self.assertEqual(sum(map(len, atendidas.values())), 36)


if __name__ == "__main__":
    unittest.main(argv=[sys.argv[0]], defaultTest="Autonomo")
