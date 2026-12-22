"""Lo que solo puede fallar cuando las partes están juntas. Uso: python -m unittest pruebas.test_conjunto"""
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


for n in [n for n in dir(Base) if n.startswith("test_")]:       # las heredadas ya se prueban en su sitio
    setattr(Conjunto, n, None)
del Base

if __name__ == "__main__":
    import unittest
    unittest.main()
