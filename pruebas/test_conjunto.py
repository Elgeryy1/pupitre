"""Lo que solo puede fallar cuando las partes están juntas. Uso: python -m unittest pruebas.test_conjunto"""
import asyncio
from pruebas.test_personas import CLAVE, PROPIO, Personas as Base


class Conjunto(Base):
    async def tirado(self, persona, c=None):
        i = await self.crear(persona, ram=1024, encender=False)
        await self.hasta(i, "apagado")
        s, r = await self.ped(c or self.admin, "DELETE", f"escritorios/{i}")
        self.assertLess(s, 300, r)
        await self.hasta(i, "papelera")
        return i

    def papelera(self, i):
        return self.p.a.uno("SELECT * FROM papelera WHERE objeto=?", i)

    async def test_eliminar_cuenta_vacia_su_papelera(self):
        a = self.cuenta("ana")
        i = await self.tirado(a)
        disco = self.p.a.escritorio(i)["volumen"]
        x = next(x for x in await self.ve(self.admin, "personas") if x["id"] == a)
        self.assertEqual((x["escritorios"], x["papelera"]), (0, 1))
        await self.bien(self.admin, f"personas/{a}/borrar")
        await self.sin_bajas()
        self.assertFalse(self.fila(a) or self.papelera(i) or self.p.a.escritorio(i))
        self.assertNotIn(disco, self.m.discos)

    async def test_eliminar_cuenta_no_deja_nada_en_la_papelera(self):
        a = self.cuenta("ana")
        i = await self.crear(a, ram=1024, encender=False)
        await self.hasta(i, "apagado")
        await self.mal(self.admin, f"personas/{a}/borrar", 409)
        await self.bien(self.admin, f"personas/{a}/borrar", dict(escritorios=True))
        await self.sin_bajas()
        self.assertFalse(self.papelera(i) or self.p.a.escritorio(i))

    async def test_papelera_sigue_a_su_dueno(self):
        a, b = self.cuenta("ana"), self.cuenta("eva")
        i = await self.tirado(a)
        await self.bien(self.admin, f"personas/{a}/borrar", dict(destino=b))
        await self.sin_bajas()
        self.assertEqual(self.papelera(i)["dueno"], b)
        pid = self.papelera(i)["id"]
        await self.bien(self.admin, f"papelera/{pid}/restaurar")
        self.assertEqual((self.p.a.escritorio(i)["dueno"], self.p.a.escritorio(i)["estado"]), (b, "apagado"))

    async def test_papelera_gasta_cuota_y_se_explica(self):
        eva, e = await self.entra("eva", "alumno")
        self.comparte("debian13xfce", ("categoria", "general"))
        await self.bien(self.admin, "cuotas", dict(ambito="persona", clave=str(e), cuota=dict(escritorios=1)))
        i = (await self.bien(eva, "escritorios", PROPIO))["id"]
        await self.hasta(i, "apagado")
        await self.ped(eva, "DELETE", f"escritorios/{i}")
        await self.hasta(i, "papelera")
        self.assertIn("papelera", await self.mal(eva, "escritorios", 409, PROPIO))
        await self.bien(eva, "papelera/vaciar", dict(ids=[self.papelera(i)["id"]]))
        for _ in range(200):
            if not self.p.a.escritorio(i): break
            await self.p.por_nombre["almacenaje"].barrer()
        await self.bien(eva, "escritorios", PROPIO)

    async def test_mudanza_con_papelera(self):
        ana, _ = await self.entra("ana", "alumno"); eva, e = await self.entra("eva", "alumno")
        self.comparte("debian13xfce", ("categoria", "general"))
        i = (await self.bien(ana, "escritorios", PROPIO))["id"]
        await self.hasta(i, "apagado")
        await self.ped(ana, "DELETE", f"escritorios/{i}")
        await self.hasta(i, "papelera")
        codigo = (await self.bien(ana, "acceso/mudanza/salida", dict(clave=CLAVE)))["codigo"]
        self.assertIn("papelera", (await self.bien(eva, "acceso/mudanza/mirar", dict(codigo=codigo)))["escritorios"][0])
        await self.bien(eva, "acceso/mudanza/entrada", dict(codigo=codigo))
        self.assertEqual((self.papelera(i)["dueno"], self.papelera(i)["quien"]), (e, e))
        await self.bien(eva, f"papelera/{self.papelera(i)['id']}/restaurar")

    async def test_categoria_borrada_no_deja_ajustes(self):
        c = (await self.bien(self.admin, "categorias", dict(nombre="Otra")))["id"]
        await self.bien(self.admin, "almacenaje/ajustes", dict(categorias={c: 0}))
        await self.bien(self.admin, f"categorias/{c}/borrar", dict(confirma="Otra"))
        await self.sin_bajas()
        self.assertNotIn(c, self.p.a.ajuste("papelera", {}).get("categorias", {}))

    async def test_copias_no_se_tocan_con_clave_de_api(self):
        k = await self.bien(self.admin, "acceso/claves", dict(nombre="k", dias=1, clave=CLAVE))
        c, cab = await self.cliente(), {"Authorization": "Bearer " + k["clave"]}
        self.assertEqual((await c.get("/api/copias", headers=cab)).status, 200)
        for ruta in ("copias/ajustes", "copias/x/recuperar"):
            self.assertEqual((await c.post("/api/" + ruta, json={}, headers=cab)).status, 403, ruta)

    async def test_ver_como_no_firma_ni_queda_fuera(self):
        eva, e = await self.entra("eva", "alumno")
        await self.bien(self.admin, f"personas/{e}/ver-como")
        self.p.a.ajustar("mantenimiento", {"global": True, "texto": "", "categorias": []})
        self.assertEqual((await self.ve(self.admin, "yo"))["persona"]["usuario"], "eva")
        await self.mal(self.admin, "acceso/condiciones", 403)
        await self.bien(self.admin, "volver")
        self.assertEqual((await self.ve(self.admin, "yo"))["persona"]["rol"], "admin")

    async def test_recursos_siguen_al_grupo_y_a_quien_hereda(self):
        doc, d = await self.entra("doc", "docente")
        self.cuenta("ana")
        self.p.a.hacer("INSERT OR IGNORE INTO docencia VALUES(?,'G1')", d)
        red = (await self.bien(doc, "redes", dict(nombre="Aula", grupo="G1")))["id"]
        await self.bien(doc, "horarios", dict(nombre="Mañanas", ambito="grupo", objeto="general/G1", dias=[0, 1, 2, 3, 4], encender="08:00", apagar="14:00"))
        await self.bien(self.admin, "grupos/editar", dict(nombre="G1", nuevo="G2"))
        self.assertEqual(self.p.a.uno("SELECT grupo FROM redes WHERE id=?", red)["grupo"], "G2")
        self.assertEqual(self.p.a.uno("SELECT objeto FROM horarios")["objeto"], "general/G2")
        await self.bien(self.admin, f"personas/{d}/borrar")
        await self.sin_bajas()
        jefa = self.p.a.uno("SELECT id FROM personas WHERE usuario='jefa'")["id"]
        self.assertEqual((self.p.a.uno("SELECT dueno FROM redes")["dueno"], self.p.a.uno("SELECT persona FROM horarios")["persona"]), (jefa, jefa))
        await self.bien(self.admin, "grupos/borrar", dict(nombre="G2"))
        self.assertEqual((self.p.a.todos("SELECT 1 FROM horarios"), self.p.a.uno("SELECT grupo FROM redes")["grupo"]), ([], ""))

    async def test_mudanza_lleva_la_red_personal(self):
        ana, a = await self.entra("ana", "alumno"); eva, e = await self.entra("eva", "alumno")
        x = self.p.por_nombre["recursos"].redes
        i, j = [await self.crear(q, ram=1024, encender=False) for q in (a, e)]
        for k, q in ((i, a), (j, e)):
            await self.hasta(k, "apagado"); x.conectar(self.p.a.escritorio(k), x.propia(q))
        codigo = (await self.bien(ana, "acceso/mudanza/salida", dict(clave=CLAVE)))["codigo"]
        await self.bien(eva, "acceso/mudanza/entrada", dict(codigo=codigo))
        self.assertEqual({t["red"] for t in self.p.a.todos("SELECT red FROM tarjetas")}, {x.propia(e)["id"]})
        self.assertEqual(len(self.p.a.todos("SELECT * FROM tarjetas")), 2)

    async def despliegue(self, c, para, **x):
        r = await self.bien(c, "despliegues", dict(nombre="Redes", para=para, piezas=[dict(nombre="PC", plantilla="debian13xfce", ram=1024, cpu=1, red="internet")], **x))
        for e in self.p.a.todos("SELECT id FROM escritorios WHERE despliegue=?", r["id"]):
            await self.hasta(e["id"], "apagado")
        return r["id"]

    def de(self, i, q):
        return self.p.a.uno("SELECT * FROM escritorios WHERE despliegue=? AND dueno=? AND estado NOT IN('papelera','desechando')", i, q)

    async def tirar(self, i):
        await self.ped(self.admin, "DELETE", f"escritorios/{i}")
        await self.hasta(i, "papelera")

    async def test_despliegue_y_papelera(self):
        a = self.cuenta("ana")
        i = await self.despliegue(self.admin, [dict(con="grupo", valor="general/G1")])
        e = self.de(i, a)["id"]
        await self.tirar(e)
        await self.bien(self.admin, f"papelera/{self.papelera(e)['id']}/restaurar")
        self.assertEqual(self.p.a.escritorio(e)["despliegue"], i)           # vuelve a su sitio
        await self.tirar(e)
        self.assertEqual((await self.bien(self.admin, f"despliegues/{i}/faltan"))["hechos"], 1)
        n = self.de(i, a)["id"]
        await self.hasta(n, "apagado")
        await self.bien(self.admin, f"papelera/{self.papelera(e)['id']}/restaurar")
        self.assertIsNone(self.p.a.escritorio(e)["despliegue"])             # su sitio ya lo tiene otro
        s, _ = await self.ped(self.admin, "DELETE", f"despliegues/{i}")
        self.assertEqual(s, 202)
        for _ in range(100):
            self.p.por_nombre["clase"].seguir_borrando()
            if not self.p.a.todos("SELECT 1 FROM despliegues"): break
            await asyncio.sleep(0.01)
        self.assertEqual((self.p.a.todos("SELECT 1 FROM despliegues"), self.p.a.escritorio(n)["estado"], self.p.a.escritorio(n)["despliegue"]), ([], "papelera", None))
        await self.bien(self.admin, f"papelera/{self.papelera(n)['id']}/restaurar")

    async def test_despliegue_sigue_a_grupo_docente_y_mudanza(self):
        doc, d = await self.entra("doc", "docente"); ana, a = await self.entra("ana", "alumno"); eva, e = await self.entra("eva", "alumno")
        self.p.a.hacer("INSERT INTO docencia SELECT ?, grupo FROM personas WHERE id=?", d, a)
        self.comparte("debian13xfce", ("todos", ""))
        g = self.fila(a)["grupo"]
        i = await self.despliegue(doc, [dict(con="grupo", valor=f"general/{g}")], restaurable=False)
        x = self.de(i, a)["id"]
        punto = await self.ped(ana, "POST", f"discos/{x}/puntos/nada/volver", {})
        self.assertEqual(punto[0], 403)                                     # sin restaurar, tampoco puntos
        await self.bien(self.admin, "grupos/editar", dict(nombre=g, nuevo="Nuevo"))
        self.assertEqual(len(self.p.por_nombre["clase"].gente(i)), 2)
        await self.bien(self.admin, f"personas/{d}/borrar")
        await self.sin_bajas()
        self.assertEqual(self.p.a.uno("SELECT p.usuario FROM despliegues x JOIN personas p ON p.id=x.dueno")["usuario"], "jefa")
        self.assertTrue(self.de(i, a))
        codigo = (await self.bien(ana, "acceso/mudanza/salida", dict(clave=CLAVE)))["codigo"]
        await self.bien(eva, "acceso/mudanza/entrada", dict(codigo=codigo))
        self.assertEqual((await self.bien(self.admin, f"despliegues/{i}/faltan"))["hechos"], 0)

    async def test_ver_como_no_hace_cosas_en_su_nombre(self):
        eva, e = await self.entra("eva", "alumno")
        i = await self.crear(e, ram=1024, encender=False)
        await self.hasta(i, "apagado")
        await self.bien(self.admin, f"personas/{e}/ver-como")
        await self.mal(self.admin, "ayuda", 403, dict(escritorio=i))
        await self.mal(self.admin, "mensajes/leidos", 403, dict(ids=[]))


for n in [n for n in dir(Base) if n.startswith("test_")]:       # las heredadas ya se prueban en su sitio
    setattr(Conjunto, n, None)
del Base

if __name__ == "__main__":
    import unittest
    unittest.main()
