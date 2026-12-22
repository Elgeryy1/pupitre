"""Quién puede qué cuando cambian los grupos, las cuentas y los dueños, con el motor simulado. Uso: python -m unittest pruebas.test_permisos"""
import asyncio, datetime, time, unittest
from unittest import mock
from vdi import despliegues, permisos, web
from vdi.almacen import Almacen, Problema
from pruebas import test_clase, test_personas, test_portal

CLAVE = test_personas.CLAVE


class Permisos(test_portal.Caso):
    P, C = test_personas.Personas, test_clase.Clase
    bien, mal, ve, cuenta, fila, comparte, sin_bajas = P.bien, P.mal, P.ve, P.cuenta, P.fila, P.comparte, P.sin_bajas
    desplegar, de, est, ok = C.desplegar, C.de, C.est, C.ok
    del P, C

    async def abrir(self):
        await super().abrir()
        self.x, self.c, self.alm, self.rec, self.acc = (self.p.por_nombre[n] for n in ("personas", "clase", "almacenaje", "recursos", "acceso"))

    async def asyncSetUp(self):
        await super().asyncSetUp()
        await self.configurar()
        self.comparte("debian13xfce", ("todos", ""))

    async def docente(self, usuario="doc", *grupos):
        c, i = await self.entra(usuario, "docente", "")
        self.lleva(i, *grupos)
        return c, i

    def lleva(self, i, *grupos):
        self.p.a.hacer("DELETE FROM docencia WHERE persona=?", i)
        for g in grupos:
            self.p.a.hacer("INSERT INTO docencia VALUES(?,?)", i, g)

    def secundario(self, i, *grupos):
        for g in grupos:
            self.p.a.hacer("INSERT INTO secundarios VALUES(?,?)", i, g)

    def plantilla(self, i, dueno):
        self.m.nuevo(f"vdi-plantilla-{i}.qcow2", dentro=b"x")
        self.p.a.hacer("INSERT INTO plantillas(id,nombre,volumen,estado,creado,dueno) VALUES(?,?,?,'lista',1,?)", i, i.title(), f"vdi-plantilla-{i}.qcow2", dueno)
        return i

    def limite(self, ambito, clave, **x):
        self.x.cuotas.guardar(ambito, clave, x, limites=True)

    def estado_de(self, i):
        return self.p.a.escritorio(i)["estado"]

    async def quietos(self, i):
        for e in self.de(i):
            await self.hasta(e["id"], "apagado")

    # Preparar una clase
    async def test_clase_a_medias_no_pierde_contrasenas(self):
        self.limite("grupo", "general/1A", personas=2)
        pide = dict(grupo="1A", nombres=["Ana Gil", "Eva Paz", "Leo Mas"], plantilla="debian13xfce", ram=1024, cpu=1, red="internet", encender=False)
        r = await self.bien(self.admin, "clase", pide)
        self.assertEqual(([(x["usuario"], bool(x["clave"])) for x in r["personas"]], len(r["fallos"])), ([("ana.gil", True), ("eva.paz", True)], 1))
        self.assertIn("Leo Mas: No caben más cuentas", r["fallos"][0])
        c = await self.cliente()
        await self.bien(c, "entrar", dict(usuario="eva.paz", clave=r["personas"][1]["clave"]))
        self.assertIn("máximo de 2", await self.mal(self.admin, "clase", 409, {**pide, "nombres": ["Leo Mas"]}))        # si no sale nada, sigue siendo un error

    async def test_clase_con_cuenta_pero_sin_escritorio(self):
        self.limite("grupo", "general/1A", escritorios=1)
        r = await self.bien(self.admin, "clase", dict(grupo="1A", nombres=["Ana Gil", "Eva Paz"], plantilla="debian13xfce", ram=1024, cpu=1, red="internet"))
        self.assertEqual(([(x["usuario"], bool(x["clave"])) for x in r["personas"]], len(r["fallos"])), ([("ana.gil", True), ("eva.paz", True)], 1))

    async def test_clase_mal_pedida_no_crea_cuentas(self):
        doc, d = await self.docente()
        pide = dict(grupo="1A", nombres=["Ana Gil"], plantilla="debian13xfce", ram=1024, cpu=1, red="internet", parar_solo="x")
        await self.mal(doc, "clase", 400, pide)
        self.assertEqual((self.p.a.todos("SELECT * FROM personas WHERE grupo='1A'"), self.p.a.todos("SELECT * FROM docencia")), ([], []))


for _n in dir(test_portal.Caso):            # las suyas ya se pasan en su archivo
    if _n.startswith("test_"):
        setattr(Permisos, _n, None)
