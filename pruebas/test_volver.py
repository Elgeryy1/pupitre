"""Volver a la versión anterior con su base antigua: los discos son los de hoy y ninguno se puede perder. Portal entero con un motor simulado."""
import os, sqlite3, time
from contextlib import closing
from unittest import mock
from vdi import actualizar, web
from vdi.actualizar import Alto
from vdi.version import ESQUEMA
from pruebas.test_actualizar import Simulado as Mentira, poner
from pruebas.test_almacenaje import Caso as Base


class Simulado(Mentira):
    def comprobar(self, version, estaba, antes): self.puesta = version


class Caso(Base):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        r = self.raiz = self.dir.parent; self.dicho = []
        for d in ("venv/bin", "versiones", "unidades"): (r / d).mkdir(parents=True)
        (r / "venv/bin/python").write_text(""); poner(r / "portal", "1.0.0", ESQUEMA)
        for p in (mock.patch.dict(os.environ, {"UNIDADES": str(r / "unidades")}), mock.patch("signal.signal"), mock.patch.object(actualizar, "di", self.dicho.append)): p.start()

    @property
    def guardada(self): return self.raiz / "versiones/20260101-000000-0.9.0/portal.db"

    def guardar(self, *ordenes):
        """Lo que deja una actualización: la versión de antes con la base de ese momento. «ordenes»: los días que pasan, o lo que esa versión no tenía."""
        d = self.guardada.parent; poner(d / "portal", "0.9.0", ESQUEMA - 1); actualizar.copiar_base(self.dir / "portal.db", self.guardada)
        actualizar.escribir(d / "ficha.json", {"version": "0.9.0", "esquema": ESQUEMA - 1, "hasta": time.time()}); self.en(self.guardada, f"PRAGMA user_version={ESQUEMA - 1}", *ordenes)

    def en(self, base, *ordenes):
        with closing(sqlite3.connect(base)) as db:
            for o in ordenes: db.execute(o)
            db.commit()

    async def volver(self, **x):
        """Con el portal cerrado, como hace systemd. Después arranca otra vez."""
        await self.cerrar(); self.c = Simulado(self.raiz, "s", si=True, perder=True, **x); self.c.vivos = self.m.vivos
        try: self.assertTrue(self.c.volver())
        finally:
            await self.abrir(); self.admin.session.cookie_jar.update_cookies({web.GALLETA: self.p.a.abrir_sesion(1)}, self.srv.make_url("/")); await self.quieto()

    def filas(self, sql, *a): return self.p.a.todos(sql, *a)
    def texto(self): return "\n".join(self.dicho)

    async def test_recuperado_de_la_papelera(self):
        """Estaba en la papelera al actualizar, se recuperó y se está usando. Una semana después se vuelve."""
        i, e = await self.usado(); await self.va(self.admin, "DELETE", f"escritorios/{i}"); await self.hasta(i, "papelera")
        self.guardar("UPDATE papelera SET caduca=1"); x, = await self.va(self.admin, "GET", "papelera")
        await self.va(self.admin, "POST", f"papelera/{x['id']}/restaurar"); await self.va(self.admin, "POST", f"escritorios/{i}/encender"); await self.hasta(i, "listo"); self.m.dentro[e["volumen"]] = b"lo de esta semana"
        await self.volver(); await self.mod.barrer(); await self.quieto()
        self.assertIn(e["volumen"], self.m.discos); self.assertEqual(self.dentro(i), b"lo de esta semana"); self.assertIn(e["uuid"], self.m.vivos); self.assertEqual((self.p.a.escritorio(i)["estado"], self.filas("SELECT * FROM papelera")), ("listo", [])); self.coherente()

    async def test_tirado_despues_sigue_en_la_papelera(self):
        i, e = await self.usado(); self.guardar(); await self.va(self.admin, "DELETE", f"escritorios/{i}"); await self.hasta(i, "papelera"); cuando = self.filas("SELECT caduca FROM papelera")
        await self.volver(); await self.mod.barrer(); self.assertEqual((self.p.a.escritorio(i)["estado"], self.filas("SELECT caduca FROM papelera")), ("papelera", cuando)); self.assertIn(e["volumen"], self.m.discos)
        self.p.a.hacer("UPDATE papelera SET caduca=1"); await self.mod.barrer(); await self.quieto(); self.assertNotIn(e["volumen"], self.m.discos, "lo que de verdad ha caducado se sigue borrando"); self.assertIsNone(self.p.a.escritorio(i))

    async def test_restaurado_despues(self):
        """Pasa del disco g1 al g2 después de actualizar. Al volver manda g2, y un punto nuevo no lo pisa."""
        i, e = await self.usado(); await self.va(self.admin, "POST", f"discos/{i}/puntos", dict(nombre="Antes"), 202); await self.quieto(); self.guardar()
        await self.va(self.admin, "POST", f"escritorios/{i}/restaurar"); await self.hasta(i, "apagado"); await self.quieto(); g2 = self.p.a.escritorio(i)["volumen"]; self.assertNotEqual(g2, e["volumen"])
        await self.va(self.admin, "POST", f"escritorios/{i}/encender"); await self.hasta(i, "listo"); self.m.dentro[g2] = b"trabajo nuevo"; await self.va(self.admin, "POST", f"escritorios/{i}/apagar"); await self.hasta(i, "apagado")
        await self.volver(); self.assertEqual((self.p.a.escritorio(i)["volumen"], self.dentro(i)), (g2, b"trabajo nuevo")); self.assertEqual(len(self.filas("SELECT * FROM puntos")), 2); self.coherente()
        p, = self.filas("SELECT id FROM puntos WHERE nombre='Antes'"); await self.va(self.admin, "POST", f"discos/{i}/puntos/{p['id']}/volver", {}, 202); await self.quieto()
        self.assertEqual(self.p.a.escritorio(i)["aviso"], ""); self.assertEqual(self.dentro(i), b"apuntes"); self.assertEqual(self.m.dentro[g2], b"trabajo nuevo"); self.assertIn(g2, self.m.discos); self.coherente()

    async def test_no_se_pisa_un_disco_que_ya_existe(self):
        """Aunque la base no lo conozca: ni al volver a un punto ni al restaurar. Un resto apuntado como tal sí se quita."""
        i, _ = await self.usado(); await self.va(self.admin, "POST", f"discos/{i}/puntos", dict(nombre="Antes"), 202); await self.quieto(); p, = self.filas("SELECT id FROM puntos")
        g = [f"vdi-{i}-g{n}.qcow2" for n in range(6)]; self.m.nuevo(g[2], dentro=b"de nadie")
        await self.va(self.admin, "POST", f"discos/{i}/puntos/{p['id']}/volver", {}, 202); await self.quieto(); e = self.p.a.escritorio(i)
        self.assertEqual((e["volumen"], e["generacion"], e["aviso"], self.m.dentro[g[2]]), (g[3], 3, "", b"de nadie")); self.assertIn(g[2], self.m.discos)
        self.m.nuevo(g[4], dentro=b"tampoco"); await self.va(self.admin, "POST", f"escritorios/{i}/restaurar"); await self.hasta(i, "apagado"); await self.quieto(); e = self.p.a.escritorio(i)
        self.assertEqual((e["volumen"], e["generacion"], self.dentro(i), self.m.dentro[g[4]]), (g[5], 5, b"", b"tampoco")); self.assertIn(g[4], self.m.discos)
        r = f"vdi-{i}-g6.qcow2"; self.m.nuevo(r, dentro=b"a medias"); self.p.a.hacer("INSERT INTO sobrantes VALUES(?)", r); await self.va(self.admin, "POST", f"escritorios/{i}/restaurar"); await self.hasta(i, "apagado"); await self.quieto()
        self.assertEqual((self.p.a.escritorio(i)["volumen"], self.dentro(i), self.sobra()), (r, b"", []))

    async def test_sobrantes_y_plantillas_de_entonces(self):
        """Un disco que entonces sobraba hoy puede estar en uso, y la plantilla de entonces puede tener ya otra versión."""
        t = await self.plantilla(); i, e = await self.usado(plantilla=t); self.guardar(f"INSERT INTO sobrantes VALUES('vdi-{i}-g2.qcow2')")
        await self.va(self.admin, "POST", f"escritorios/{i}/restaurar"); await self.hasta(i, "apagado"); w = (await self.va(self.admin, "POST", f"plantillas/{t}/abrir", dict(ram=1024, cpu=1), 201))["id"]; await self.hasta(w, "listo")
        await self.va(self.admin, "POST", f"discos/{w}/publicar", {}, 202); await self.hasta(w, "apagado"); await self.quieto(); v2 = self.filas("SELECT volumen, version FROM plantillas WHERE id=?", t)
        await self.volver(); await self.mod.barrer(); self.assertEqual(self.filas("SELECT volumen, version FROM plantillas WHERE id=?", t), v2); self.assertIn(self.p.a.escritorio(i)["volumen"], self.m.discos)
        self.assertIsNone(self.p.a.escritorio(w)); self.assertIn(f"vdi-{w}-g1.qcow2", self.m.discos, "el creado después no se borra"); self.assertIn("«Cambios: Con GIMP»", self.texto())

    async def test_borrado_despues(self):
        """Su disco ya no existe: vuelve a la lista diciéndolo. Nadie borra nada por su cuenta."""
        i, e = await self.usado(); otro, o = await self.usado(); self.guardar(); await self.p.s.borrar_del_todo(i); await self.quieto(); self.assertNotIn(e["volumen"], self.m.discos)
        await self.volver(); x = self.p.a.escritorio(i); self.assertEqual(x["estado"], "error"); self.assertIn("ya no existe", x["aviso"]); self.assertIn("ya no tienen disco", self.texto()); self.assertEqual(self.p.a.escritorio(otro)["volumen"], o["volumen"])

    async def test_cuentas_de_despues(self):
        """El escritorio pasó a alguien que en la base antigua no existe: sigue con su dueño de entonces, y ese número no se da a otra persona."""
        ana = (await self.alumno("ana"))[1]["id"]; i, _ = await self.usado(ana); self.guardar(); eva = (await self.alumno("eva"))[1]["id"]; self.p.a.hacer("UPDATE escritorios SET dueno=? WHERE id=?", eva, i)
        await self.volver(); self.assertEqual(self.p.a.escritorio(i)["dueno"], ana); self.assertGreater((await self.alumno("nueva"))[1]["id"], eva); self.assertFalse(self.filas("PRAGMA foreign_key_check"))

    async def test_se_niega_si_no_cuadra(self):
        i, e = await self.usado(); self.guardar("DROP TABLE papelera"); await self.va(self.admin, "DELETE", f"escritorios/{i}"); await self.hasta(i, "papelera"); antes = self.filas("SELECT * FROM escritorios")
        with self.assertRaisesRegex(Alto, f"papelera.*«{e['nombre']}».*No se ha cambiado nada"): await self.volver()
        self.assertNotIn("stop", self.c.ordenes); self.assertEqual(self.filas("SELECT * FROM escritorios"), antes); self.assertTrue(self.guardada.exists()); self.assertEqual((self.raiz / "portal/marca").read_text(), "1.0.0")
        x, = await self.va(self.admin, "GET", "papelera"); await self.va(self.admin, "POST", f"papelera/{x['id']}/restaurar"); await self.volver(); self.assertEqual(self.p.a.escritorio(i)["estado"], "apagado")

    async def test_se_niega_ya_parado(self):
        """Entre la pregunta y la parada se tira algo: vuelve a arrancar la que había, con sus datos."""
        i, _ = await self.usado(); self.guardar(); real, veces = actualizar.casar, []
        def casar(*a):
            veces.append(1)
            if len(veces) == 2: raise Alto("no cuadra")
            return real(*a)
        antes = self.filas("SELECT * FROM escritorios")
        with mock.patch.object(actualizar, "casar", casar), self.assertRaisesRegex(Alto, "no cuadra"): await self.volver()
        self.assertTrue(self.c.pid); self.assertEqual(self.filas("SELECT * FROM escritorios"), antes); self.assertEqual((self.raiz / "portal/marca").read_text(), "1.0.0"); self.assertFalse((self.raiz / "versiones/.en-curso.json").exists())

    async def test_corte_de_luz_y_dias_de_trabajo(self):
        """La actualización se cortó, el portal siguió días con la nueva y ahora hay que deshacerla."""
        i, _ = await self.usado(); self.guardar(); await self.va(self.admin, "POST", f"escritorios/{i}/restaurar"); await self.hasta(i, "apagado"); await self.quieto(); g2 = self.p.a.escritorio(i)["volumen"]
        actualizar.escribir(self.raiz / "versiones/.en-curso.json", {"de": "0.9.0", "a": "1.0.0", "guarda": self.guardada.parent.name, "cuando": time.time() - 9000, "portal": (self.guardada.parent / "portal").lstat().st_ino, "venv": None})
        await self.cerrar(); c = Simulado(self.raiz, "s", si=True, perder=True); c.terminar_lo_de_antes(); await self.abrir()
        self.assertEqual((self.raiz / "portal/marca").read_text(), "0.9.0"); self.assertEqual(self.p.a.escritorio(i)["volumen"], g2)


for n in [n for n in dir(Base) if n.startswith("test_") and n not in Caso.__dict__]: setattr(Caso, n, None)
del Base

if __name__ == "__main__":
    __import__("unittest").main()
