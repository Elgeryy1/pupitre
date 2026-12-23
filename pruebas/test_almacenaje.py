"""Papelera, puntos, plantillas, discos y copias con un motor simulado. Uso: python -m unittest pruebas.test_almacenaje"""
import asyncio, datetime, io, json, os, pathlib, shutil, tarfile, tempfile, time, unittest
from unittest import mock
from vdi import copias, permisos, web
from vdi.almacen import Problema
from pruebas.test_portal import Caso as Base, Falso

DIA = 86400


class Caso(Base):
    async def asyncSetUp(self):
        memoria = mock.patch.object(copias.sitios, "MEMORIA", set()); memoria.start(); self.addCleanup(memoria.stop)      # /tmp puede estar en memoria, y ahí el portal no deja guardar copias
        await super().asyncSetUp()
        await self.configurar()

    async def abrir(self):
        await super().abrir()
        self.mod = self.p.por_nombre["almacenaje"]

    async def va(self, c, metodo, ruta, cuerpo=None, espera=200):
        s, d = await self.ped(c, metodo, ruta, cuerpo if cuerpo is not None else {})
        self.assertEqual(s, espera, (ruta, d))
        return d

    async def quieto(self):
        for _ in range(300):
            if not self.p.s.ocupados and not [t for t in self.p.s.tareas if not t.done()]: return
            await asyncio.sleep(0.01)
        self.fail("sigue ocupado")

    async def escritorio(self, dueno=1, **x):
        i = await self.crear(dueno, encender=False, ram=1024, **x)
        return i, await self.hasta(i, "apagado")

    async def usado(self, dueno=1, dentro=b"apuntes", **x):
        """Escritorio que se ha encendido, tiene algo guardado y está parado."""
        i, e = await self.escritorio(dueno, **x)
        await self.va(self.admin, "POST", f"escritorios/{i}/encender"); await self.hasta(i, "listo")
        self.m.dentro[e["volumen"]] = dentro
        await self.va(self.admin, "POST", f"escritorios/{i}/apagar")
        return i, await self.hasta(i, "apagado")

    def dentro(self, i): return self.m.dentro[self.p.a.escritorio(i)["volumen"]]
    def sobra(self): return self.p.a.todos("SELECT volumen FROM sobrantes")
    def coherente(self):
        """Todo disco apuntado existe, y todo disco que existe está apuntado."""
        a = self.p.a
        de = {x["volumen"] for t in ("escritorios", "plantillas", "puntos") for x in a.todos(f"SELECT volumen FROM {t} WHERE volumen<>'ninguno'")}
        self.assertEqual(de - self.m.discos, set(), "faltan discos")
        self.assertEqual({d for d in self.m.discos if not d.startswith("base-")} - de - {x["volumen"] for x in self.sobra()}, set(), "sobran discos")
        for n, b in self.m.base.items():
            if n in self.m.discos: self.assertIn(b, self.m.discos, f"{n} se ha quedado sin base")

    async def caida(self):
        """El portal muere sin despedirse y vuelve a arrancar."""
        for t in list(self.p.s.tareas): t.cancel()
        await asyncio.gather(*self.p.s.tareas, return_exceptions=True)
        self.p.s.tareas.clear()
        await self.cerrar(); await self.abrir()
        self.admin.session.cookie_jar.update_cookies({web.GALLETA: self.p.a.abrir_sesion(1)}, self.srv.make_url("/"))

    async def docente(self, usuario="doc", grupos=("G",), categoria="general", rol="docente"):
        c, pid = await self.entra(usuario, rol, "", categoria)
        for g in grupos: self.p.a.hacer("INSERT INTO docencia VALUES(?,?)", pid, g)
        return c, pid

    async def plantilla(self, c=None, nombre="Con GIMP", dentro=b"+gimp"):
        """La guarda de verdad, desde un escritorio, y borra el escritorio."""
        c = c or self.admin
        yo = (await self.ped(c, "GET", "yo"))[1]["persona"]["id"]
        i = (await self.va(c, "POST", "escritorios", dict(nombre="M", plantilla="debian13xfce", ram=1024, cpu=1, red="internet", encender=True), 201))["id"]
        e = await self.hasta(i, "listo"); self.m.dentro[e["volumen"]] = dentro
        await self.va(c, "POST", "plantillas", dict(escritorio=i, nombre=nombre, detalle=""), 202); await self.hasta(i, "apagado")
        await self.p.s.borrar_del_todo(i)
        return self.p.a.uno("SELECT id FROM plantillas WHERE nombre=? AND dueno=?", nombre, yo)["id"]

    # Papelera
    async def test_borrar_y_recuperar(self):
        i, e = await self.usado()
        await self.va(self.admin, "DELETE", f"escritorios/{i}"); await self.hasta(i, "papelera")
        self.assertIn(e["volumen"], self.m.discos)
        est = await self.va(self.admin, "GET", "estado")
        self.assertEqual((est["escritorios"], est["papelera"]["n"], est["plantillas"][0]["usos"]), ([], 1, 0))
        for m, r in (("POST", f"escritorios/{i}/encender"), ("GET", f"escritorios/{i}/miniatura"), ("DELETE", f"escritorios/{i}"), ("GET", f"discos/{i}"), ("POST", f"discos/{i}/ampliar")):
            await self.va(self.admin, m, r, {}, 404)
        with self.assertRaises(Problema): self.p.s.encender(i)
        self.assertEqual((await self.va(self.admin, "POST", "grupo", dict(grupo="", accion="encender")))["hechos"], 0)
        x, = await self.va(self.admin, "GET", "papelera")
        self.assertAlmostEqual(x["caduca"] - x["cuando"], 7 * DIA, delta=5); self.assertGreater(x["ocupado"], 0)
        await self.va(self.admin, "POST", f"papelera/{x['id']}/restaurar")
        self.assertEqual((self.p.a.escritorio(i)["estado"], self.dentro(i)), ("apagado", b"apuntes"))
        self.assertEqual(await self.va(self.admin, "GET", "papelera"), []); self.coherente()

    async def test_borrar_encendido_lo_para_antes(self):
        i = await self.crear(1); e = await self.hasta(i, "listo")
        await self.va(self.admin, "DELETE", f"escritorios/{i}"); await self.hasta(i, "papelera")
        self.assertEqual((self.m.vivos, e["volumen"] in self.m.discos), (set(), True))

    async def test_caduca_y_se_vacia(self):
        ids = [(await self.usado())[0] for _ in range(3)]
        for i in ids: await self.va(self.admin, "DELETE", f"escritorios/{i}"); await self.hasta(i, "papelera")
        self.p.a.hacer("UPDATE papelera SET caduca=? WHERE objeto=?", time.time() - 1, ids[0])
        await self.mod.tarea()
        self.assertIsNone(self.p.a.escritorio(ids[0])); self.assertEqual(len(self.m.discos), 3)
        l = await self.va(self.admin, "GET", "papelera")
        await self.va(self.admin, "DELETE", f"papelera/{l[0]['id']}"); await self.quieto()
        self.assertEqual(len(self.m.discos), 2)
        nuevo, _ = await self.usado(); await self.va(self.admin, "DELETE", f"escritorios/{nuevo}"); await self.hasta(nuevo, "papelera")
        self.assertEqual((await self.va(self.admin, "POST", "papelera/vaciar", dict(ids=[l[1]["id"]])))["n"], 1); await self.quieto()
        self.assertEqual(self.p.a.escritorio(nuevo)["estado"], "papelera")       # no estaba a la vista: no se borra
        await self.va(self.admin, "POST", "papelera/vaciar", dict(ids="todo"), 400); self.coherente()

    async def test_quien_ve_que(self):
        self.p.a.hacer("INSERT INTO categorias VALUES('otra','Otra','')")
        ana, a = await self.alumno_listo("ana"); luis, l = await self.alumno_listo("luis")
        doc, d = await self.docente(); ges, g = await self.docente("ges", (), rol="gestor"); fuera, f = await self.docente("fuera", (), "otra", "gestor")
        permisos.compartir(self.p.a, dict(rol="admin"), "plantilla", "debian13xfce", [dict(con="rol", valor="alumno")])
        suyo = (await self.va(ana, "POST", "escritorios", dict(nombre="Mío", plantilla="debian13xfce", ram=1024, cpu=1, red="internet"), 201))["id"]
        dado, _ = await self.escritorio(a)
        await self.hasta(suyo, "apagado")
        await self.va(ana, "DELETE", f"escritorios/{suyo}"); await self.va(doc, "DELETE", f"escritorios/{dado}")
        await self.hasta(suyo, "papelera"); await self.hasta(dado, "papelera")
        async def ve(c): return {x["nombre"] for x in await self.va(c, "GET", "papelera")}
        self.assertEqual([await ve(c) for c in (ana, luis, doc, ges, fuera, self.admin)], [{"Mío"}, set(), {"Mío", "E"}, {"Mío", "E"}, set(), {"Mío", "E"}])
        n = {x["nombre"]: x["id"] for x in await self.va(self.admin, "GET", "papelera")}
        for c, x, s in ((luis, "Mío", 404), (fuera, "Mío", 404), (ana, "E", 404), (ana, "Mío", 200)):       # lo que retira su docente no lo recupera el alumnado
            await self.va(c, "POST", f"papelera/{n[x]}/restaurar", {}, s)
        await self.va(luis, "DELETE", f"papelera/{n['E']}", {}, 404)
        self.assertEqual((await self.va(fuera, "POST", "papelera/vaciar", dict(ids=[n["E"]])))["n"], 0)

    async def test_plazo_por_categoria(self):
        self.p.a.hacer("INSERT INTO categorias VALUES('otra','Otra','')")
        ges, _ = await self.docente("ges", (), "otra", "gestor"); doc, _ = await self.docente()
        await self.va(doc, "POST", "almacenaje/ajustes", dict(horas=0), 403)
        await self.va(ges, "POST", "almacenaje/ajustes", dict(horas=0, categorias=dict(otra=0)))
        await self.va(ges, "POST", "almacenaje/ajustes", dict(categorias=dict(general=0)), 404)
        for x in (dict(horas=-1), dict(horas=9000), dict(horas="1"), dict(horas=True), dict(categorias=[1]), dict(puntos=dict(maximo=99, auto="")), dict(puntos=dict(maximo=1, auto="hora")), dict(disco_maximo=1)):
            await self.va(self.admin, "POST", "almacenaje/ajustes", x, 400)
        self.assertEqual((self.mod.horas("general"), self.mod.horas("otra")), (168, 0))
        await self.va(self.admin, "POST", "almacenaje/ajustes", dict(horas=8760))
        p = self.p.a.crear_persona("zoe", "Zoe", "G", "alumno", "una clave larga", "otra")[0]
        i, _ = await self.usado(p); await self.va(ges, "DELETE", f"escritorios/{i}"); await self.quieto()
        self.assertIsNone(self.p.a.escritorio(i))           # inmediato: sin papelera
        i, _ = await self.usado(1); await self.va(self.admin, "DELETE", f"escritorios/{i}"); await self.hasta(i, "papelera")
        x, = await self.va(self.admin, "GET", "papelera"); self.assertAlmostEqual(x["caduca"] - x["cuando"], 365 * DIA, delta=5)

    async def test_cuenta_con_cosas_en_la_papelera(self):
        _, a = await self.alumno_listo("ana"); i, _ = await self.usado(a)
        d = await self.va(self.admin, "DELETE", f"personas/{a}", {}, 409); self.assertNotIn("papelera", d["error"])
        await self.va(self.admin, "DELETE", f"escritorios/{i}"); await self.hasta(i, "papelera")
        d = await self.va(self.admin, "DELETE", f"personas/{a}", {}, 409); self.assertIn("papelera", d["error"])
        x, = await self.va(self.admin, "GET", "papelera"); await self.va(self.admin, "DELETE", f"papelera/{x['id']}"); await self.quieto()
        await self.va(self.admin, "DELETE", f"personas/{a}")
        # Preparar otra vez la clase da un escritorio nuevo aunque el de antes siga en la papelera.
        base = dict(grupo="H", nombres=["Eva"], plantilla="debian13xfce", ram=1024, cpu=1, red="internet", encender=False)
        await self.va(self.admin, "POST", "clase", base); i = self.p.a.uno("SELECT id FROM escritorios")["id"]; await self.hasta(i, "apagado")
        await self.va(self.admin, "DELETE", f"escritorios/{i}"); await self.hasta(i, "papelera"); await self.va(self.admin, "POST", "clase", base)
        self.assertEqual(self.p.a.uno("SELECT COUNT(*) n FROM escritorios")["n"], 2)

    async def test_cuenta_nueva_no_hereda(self):
        doc, d = await self.docente(); t = await self.plantilla(doc)
        permisos.compartir(self.p.a, dict(rol="admin"), "plantilla", "debian13xfce", [dict(con="persona", valor=d)])
        self.p.a.borrar_persona(d)
        otro, o = await self.docente("nuevo", ())
        self.assertNotEqual(o, d)           # los números de cuenta no se repiten
        self.assertEqual((await self.va(otro, "GET", "estado"))["plantillas"], [])

    # Caídas con la papelera
    async def test_caida_tirando(self):
        i, e = await self.usado(); j, f = await self.usado()
        self.p.a.hacer("INSERT INTO papelera(tipo,objeto,nombre,dueno,cuando,caduca) VALUES('escritorio',?,'E',1,?,?)", i, time.time(), time.time() + DIA)
        self.p.a.marcar(i, "desechando")                    # cayó parándolo
        self.p.a.hacer("INSERT INTO papelera(tipo,objeto,nombre,dueno,cuando,caduca) VALUES('escritorio',?,'E',1,?,?)", j, time.time(), time.time() + DIA)     # cayó justo antes
        await self.caida(); await self.hasta(i, "papelera")
        self.assertEqual(self.p.a.escritorio(j)["estado"], "apagado")
        self.assertEqual([x["objeto"] for x in self.p.a.todos("SELECT objeto FROM papelera")], [i]); self.coherente()
        self.assertIn(e["volumen"], self.m.discos)

    async def test_caida_borrando_del_todo(self):
        i, _ = await self.usado(); await self.va(self.admin, "DELETE", f"escritorios/{i}"); await self.hasta(i, "papelera")
        self.p.a.hacer("UPDATE papelera SET caduca=0"); await self.caida()
        await self.mod.tarea(); self.assertIsNone(self.p.a.escritorio(i)); self.coherente()
        i, _ = await self.usado(); await self.va(self.admin, "DELETE", f"escritorios/{i}"); await self.hasta(i, "papelera")
        self.p.a.marcar(i, "borrando"); await self.caida(); await self.quieto()
        self.assertEqual((self.p.a.escritorio(i), await self.va(self.admin, "GET", "papelera")), (None, [])); self.coherente()

    async def test_borrado_que_falla_se_reintenta(self):
        i, _ = await self.usado(); await self.va(self.admin, "DELETE", f"escritorios/{i}"); await self.hasta(i, "papelera")
        x, = await self.va(self.admin, "GET", "papelera")
        with mock.patch.object(self.m, "borrar_disco", side_effect=RuntimeError("no")):
            await self.va(self.admin, "DELETE", f"papelera/{x['id']}"); await self.quieto()
        self.assertEqual(self.p.a.escritorio(i)["estado"], "papelera")
        await self.mod.tarea(); self.assertIsNone(self.p.a.escritorio(i)); self.coherente()

    # Puntos de recuperación
    async def test_punto_ida_y_vuelta(self):
        i, e = await self.usado()
        await self.va(self.admin, "POST", f"discos/{i}/puntos", dict(nombre="Práctica 1"), 202); await self.hasta(i, "apagado")
        self.m.dentro[e["volumen"]] = b"estropeado"
        p, = (await self.va(self.admin, "GET", f"discos/{i}"))["puntos"]
        await self.va(self.admin, "POST", f"discos/{i}/puntos/{p['id']}/volver", {}, 202); n = await self.hasta(i, "apagado")
        self.assertEqual((self.dentro(i), n["volumen"] != e["volumen"]), (b"apuntes", True))
        ps = (await self.va(self.admin, "GET", f"discos/{i}"))["puntos"]
        self.assertEqual([(x["tipo"], x["nombre"]) for x in ps], [("red", "Antes de volver a «Práctica 1»"), ("mano", "Práctica 1")])
        await self.va(self.admin, "POST", f"discos/{i}/puntos/{ps[0]['id']}/volver", {}, 202); await self.hasta(i, "apagado")
        self.assertEqual(self.dentro(i), b"estropeado"); self.coherente()
        await self.va(self.admin, "DELETE", f"discos/{i}/puntos/{p['id']}"); self.assertNotIn("Práctica 1", str(await self.va(self.admin, "GET", f"discos/{i}")).replace("«Práctica 1»", "")); self.coherente()

    async def test_restaurar_se_puede_deshacer(self):
        i, e = await self.usado()
        await self.va(self.admin, "POST", f"escritorios/{i}/restaurar"); await self.hasta(i, "apagado")
        self.assertEqual(self.dentro(i), b"")
        p, = (await self.va(self.admin, "GET", f"discos/{i}"))["puntos"]
        await self.va(self.admin, "POST", f"escritorios/{i}/restaurar"); await self.hasta(i, "apagado")      # no se ha usado: no guarda otro vacío
        self.assertEqual(len((await self.va(self.admin, "GET", f"discos/{i}"))["puntos"]), 1)
        await self.va(self.admin, "POST", f"discos/{i}/puntos/{p['id']}/volver", {}, 202); await self.hasta(i, "apagado")
        self.assertEqual(self.dentro(i), b"apuntes")
        self.p.a.hacer("UPDATE puntos SET caduca=1"); await self.mod.tarea()
        self.assertEqual(self.p.a.todos("SELECT * FROM puntos"), []); self.coherente()

    async def test_punto_encendido_y_limites(self):
        i = await self.crear(1); e = await self.hasta(i, "listo")
        await self.va(self.admin, "POST", f"discos/{i}/puntos", dict(nombre="X"), 409)
        await self.va(self.admin, "POST", f"discos/{i}/puntos", dict(nombre="X", parar=True), 202); await self.hasta(i, "listo")
        await self.va(self.admin, "POST", f"escritorios/{i}/apagar"); await self.hasta(i, "apagado")
        self.p.a.ajustar("puntos", dict(maximo=2, auto=""))
        await self.va(self.admin, "POST", f"discos/{i}/puntos", dict(nombre="Y"), 202); await self.hasta(i, "apagado")
        await self.va(self.admin, "POST", f"discos/{i}/puntos", dict(nombre="Z"), 409)
        self.p.a.ajustar("puntos", dict(maximo=5, auto="")); self.m.libre = 10**9
        d = await self.va(self.admin, "POST", f"discos/{i}/puntos", dict(nombre="Z"), 409); self.assertIn("sitio", d["error"])
        for x in ("", None, "a\0", "x" * 61): await self.va(self.admin, "POST", f"discos/{i}/puntos", dict(nombre=x), 400)

    async def test_punto_que_falla_no_estropea_nada(self):
        i, e = await self.usado(); self.m.fallar = "capa"
        await self.va(self.admin, "POST", f"discos/{i}/puntos", dict(nombre="X"), 202); x = await self.hasta(i, "apagado")
        self.assertIn("como estaba", x["aviso"]); self.assertNotIn("ruta", x["aviso"])
        self.assertEqual((self.dentro(i), self.m.discos), (b"apuntes", {web.BASE, e["volumen"]})); self.coherente()

    async def test_caida_copiando_un_punto(self):
        i, e = await self.usado()
        self.p.a.marcar(i, "copiando"); self.m.nuevo("vdi-x-pmedias.qcow2", web.BASE, b"a medias"); self.p.a.hacer("INSERT INTO sobrantes VALUES('vdi-x-pmedias.qcow2')")
        await self.caida(); x = await self.hasta(i, "apagado")
        self.assertIn("interrumpió", x["aviso"]); self.assertEqual((self.dentro(i), self.m.discos), (b"apuntes", {web.BASE, e["volumen"]})); self.coherente()

    async def test_caida_despues_de_cambiar_el_disco(self):
        i, e = await self.usado()
        self.m.nuevo(f"vdi-{i}-g2.qcow2", web.BASE, b"recuperado"); self.p.a.hacer("INSERT INTO sobrantes VALUES(?)", f"vdi-{i}-g2.qcow2"); self.p.a.marcar(i, "copiando")
        self.p.a.cambiar_disco(i, e["volumen"], f"vdi-{i}-g2.qcow2", 2, guardar=self.mod.conservar(self.p.a.escritorio(i), "Antes"))
        await self.caida(); await self.hasta(i, "apagado"); self.assertEqual(self.dentro(i), b"recuperado"); self.coherente()
        self.assertIn(e["volumen"], self.m.discos)          # el de antes quedó como punto

    async def test_puntos_automaticos(self):
        i, _ = await self.usado(); j, _ = await self.usado()
        await self.va(self.admin, "POST", f"discos/{i}/automaticos", dict(cada="dia")); await self.va(self.admin, "POST", f"discos/{i}/automaticos", dict(cada="hora"), 400)
        await self.mod.tarea(); await self.quieto(); await self.mod.tarea(); await self.quieto()
        self.assertEqual([(p["escritorio"], p["tipo"]) for p in self.p.a.todos("SELECT * FROM puntos")], [(i, "auto")])      # sin usarlo no se repite
        for n in range(5):
            self.p.a.hacer("UPDATE puntos SET creado=creado-?", DIA); self.p.a.hacer("UPDATE escritorios SET tocado=? WHERE id=?", time.time(), i)
            await self.mod.tarea(); await self.quieto()
        await self.mod.tarea(); self.assertEqual(self.p.a.uno("SELECT COUNT(*) n FROM puntos")["n"], 3); self.coherente()
        self.p.a.ajustar("puntos", dict(maximo=5, auto="semana")); await self.mod.tarea(); await self.quieto()
        self.assertEqual(self.p.a.uno("SELECT COUNT(*) n FROM puntos WHERE escritorio=?", j)["n"], 1)
        await self.va(self.admin, "DELETE", f"escritorios/{i}"); await self.hasta(i, "papelera"); await self.p.s.borrar_del_todo(i)     # borrar el escritorio se lleva sus puntos
        self.assertEqual(self.p.a.uno("SELECT COUNT(*) n FROM puntos WHERE escritorio=?", i)["n"], 0); self.coherente()

    async def test_alumno_y_los_puntos_de_su_docente(self):
        ana, a = await self.alumno_listo("ana"); luis, _ = await self.alumno_listo("luis"); i, _ = await self.usado(a)
        await self.va(self.admin, "POST", f"discos/{i}/puntos", dict(nombre="Entrega"), 202); await self.hasta(i, "apagado")
        await self.va(ana, "POST", f"discos/{i}/puntos", dict(nombre="Mío"), 202); await self.hasta(i, "apagado")
        ps = {p["nombre"]: p for p in (await self.va(ana, "GET", f"discos/{i}"))["puntos"]}
        self.assertEqual((ps["Entrega"]["mio"], ps["Mío"]["mio"]), (False, True))
        await self.va(ana, "DELETE", f"discos/{i}/puntos/{ps['Entrega']['id']}", {}, 403); await self.va(ana, "DELETE", f"discos/{i}/puntos/{ps['Mío']['id']}")
        await self.va(ana, "POST", f"discos/{i}/ampliar", dict(gib=30), 403)
        for m, r in (("GET", ""), ("POST", "/puntos"), ("POST", "/automaticos"), ("POST", "/liberar"), ("POST", f"/puntos/{ps['Entrega']['id']}/volver"), ("DELETE", f"/puntos/{ps['Entrega']['id']}")):
            await self.va(luis, m, f"discos/{i}{r}", {}, 404)

    # Tamaño
    async def test_ampliar(self):
        i, e = await self.usado()
        for x in (0, 10, 20, 201, "30", True, None): await self.va(self.admin, "POST", f"discos/{i}/ampliar", dict(gib=x), 400)
        await self.va(self.admin, "POST", f"discos/{i}/ampliar", dict(gib=40)); self.assertEqual(self.m.gib[e["volumen"]], 40)
        await self.va(self.admin, "POST", f"escritorios/{i}/restaurar"); n = await self.hasta(i, "apagado")
        self.assertEqual(self.m.gib[n["volumen"]], 40)      # restaurar no lo encoge
        await self.va(self.admin, "POST", f"escritorios/{i}/encender"); await self.hasta(i, "listo")
        await self.va(self.admin, "POST", f"discos/{i}/ampliar", dict(gib=50), 409)
        self.assertEqual((await self.va(self.admin, "POST", f"discos/{i}/liberar"))["liberado"], 0)

    # Plantillas
    async def test_compartir_ocultar_editar(self):
        doc, d = await self.docente(); otro, o = await self.docente("otro", ()); ana, a = await self.alumno_listo("ana"); t = await self.plantilla(doc)
        await self.va(otro, "POST", f"plantillas/{t}/compartir", dict(lista=[]), 404); await self.va(otro, "GET", f"plantillas/{t}/detalle", {}, 404)
        await self.va(doc, "POST", f"plantillas/{t}/compartir", dict(lista=[dict(con="todos")]), 403)
        await self.va(self.admin, "POST", f"plantillas/{t}/compartir", dict(lista=[dict(con="rol", valor="docente")]))
        # Quien comparte después no pierde, ni se le reprocha, lo que puso administración.
        await self.va(doc, "POST", f"plantillas/{t}/compartir", dict(lista=[dict(con="rol", valor="docente"), dict(con="grupo", valor="general/G")]))
        async def ve(c): return [p["id"] for p in (await self.va(c, "GET", "estado"))["plantillas"]]
        self.assertIn(t, await ve(ana)); self.assertIn(t, await ve(otro))
        nuevo = dict(nombre="E", plantilla=t, ram=1024, cpu=1, red="internet"); await self.va(ana, "POST", "escritorios", nuevo, 201)
        await self.va(doc, "POST", f"plantillas/{t}/editar", dict(nombre="Diseño", detalle="Con GIMP", activa=False)); await self.va(ana, "POST", "escritorios", nuevo, 400)
        x = next(p for p in (await self.va(doc, "GET", "estado"))["plantillas"] if p["id"] == t); self.assertEqual((x["nombre"], x["activa"], x["usos"]), ("Diseño", 0, 1))
        for m in (dict(nombre=""), dict(detalle="x" * 141), dict(activa="sí")): await self.va(doc, "POST", f"plantillas/{t}/editar", m, 400)
        await self.va(otro, "POST", f"plantillas/{t}/editar", {}, 404); await self.va(ana, "POST", f"plantillas/{t}/editar", {}, 403)

    async def test_portada(self):
        from PIL import Image
        doc, _ = await self.docente(); otro, _ = await self.docente("otro", ()); t = await self.plantilla(doc)
        async def pon(c, dato):
            r = await c.put(f"/api/plantillas/{t}/portada", data=dato, headers={"Origin": str(self.srv.make_url("")).rstrip("/")}); return r.status
        b = io.BytesIO(); Image.new("RGB", (900, 900), "red").save(b, "PNG")
        self.assertEqual([await pon(doc, x) for x in (b"<svg onload=1>", b"\x89PNG\r\n\x1a\n" + b"0" * 100, b"0" * (5 * 2**20 + 1))], [400, 400, 413])
        self.assertEqual((await pon(otro, b.getvalue()), await pon(doc, b.getvalue())), (404, 200))
        r = await doc.get(f"/api/plantillas/{t}/portada"); foto = await r.read()
        self.assertEqual((r.content_type, Image.open(io.BytesIO(foto)).size), ("image/jpeg", (640, 360)))
        self.assertEqual((await otro.get(f"/api/plantillas/{t}/portada")).status, 404)
        await self.va(doc, "DELETE", f"plantillas/{t}/portada"); self.assertEqual((await doc.get(f"/api/plantillas/{t}/portada")).status, 404)

    async def test_duplicar_comparte_disco(self):
        t = await self.plantilla(); vol = self.p.a.uno("SELECT volumen FROM plantillas WHERE id=?", t)["volumen"]
        d = (await self.va(self.admin, "POST", f"plantillas/{t}/duplicar", dict(nombre="Otra"), 201))["id"]
        self.assertEqual((await self.va(self.admin, "GET", f"plantillas/{t}/detalle"))["iguales"], ["Otra"])
        self.p.a.ajustar("papelera", dict(horas=0))
        await self.va(self.admin, "DELETE", f"plantillas/{t}"); await self.quieto()
        self.assertIsNone(self.p.a.uno("SELECT 1 FROM plantillas WHERE id=?", t)); self.assertIn(vol, self.m.discos)
        i, _ = await self.escritorio(plantilla=d); self.assertEqual(self.m.base[self.p.a.escritorio(i)["volumen"]], vol)
        await self.p.s.borrar_del_todo(i); await self.va(self.admin, "DELETE", f"plantillas/{d}"); await self.quieto(); await self.mod.tarea()
        self.assertEqual(self.m.discos, {web.BASE}); self.coherente()
        f = (await self.va(self.admin, "POST", "plantillas/debian13xfce/duplicar", dict(nombre="Copia"), 201))["id"]
        await self.va(self.admin, "DELETE", f"plantillas/{f}"); await self.quieto(); self.assertIn(web.BASE, self.m.discos)      # la de fábrica no se toca

    async def test_borrar_plantilla_con_lo_que_arrastra(self):
        doc, d = await self.docente(); _, a = await self.alumno_listo("ana"); t = await self.plantilla(doc)
        permisos.compartir(self.p.a, dict(rol="admin"), "plantilla", t, [dict(con="todos")])
        i, _ = await self.usado(a, plantilla=t); j, _ = await self.usado(1, plantilla=t)
        det = await self.va(doc, "GET", f"plantillas/{t}/detalle"); self.assertEqual((len(det["escritorios"]), det["otros"]), (1, 1))
        await self.va(doc, "POST", f"plantillas/{t}/borrar", dict(arrastrar=1), 409)          # la usa alguien a quien no alcanza
        await self.va(self.admin, "POST", f"plantillas/{t}/borrar", dict(arrastrar=1), 409)   # no son los que se enseñaron
        self.assertEqual(self.p.a.escritorio(i)["estado"], "apagado")
        await self.va(self.admin, "POST", f"plantillas/{t}/borrar", dict(arrastrar=2)); await self.hasta(i, "papelera"); await self.hasta(j, "papelera")
        self.assertNotIn(t, [p["id"] for p in (await self.va(self.admin, "GET", "estado"))["plantillas"]])
        l = {x["tipo"] + str(x["dueno_nombre"]): x for x in await self.va(self.admin, "GET", "papelera")}
        await self.va(self.admin, "POST", f"papelera/{l['escritorioAna']['id']}/restaurar", {}, 409)
        t1 = next(x for k, x in l.items() if k.startswith("plantilla")); self.assertEqual(t1["arrastra"], 2)
        self.assertEqual((await self.va(self.admin, "POST", f"papelera/{t1['id']}/restaurar"))["escritorios"], 2)
        self.assertEqual((self.p.a.escritorio(i)["estado"], self.dentro(i)), ("apagado", b"apuntes")); self.coherente()
        await self.va(self.admin, "POST", f"plantillas/{t}/borrar", dict(arrastrar=2)); await self.hasta(j, "papelera"); await self.hasta(i, "papelera")
        x = next(x for x in await self.va(self.admin, "GET", "papelera") if x["tipo"] == "plantilla")
        await self.va(doc, "DELETE", f"papelera/{x['id']}", {}, 409)
        await self.va(self.admin, "DELETE", f"papelera/{x['id']}"); await self.quieto()
        self.assertEqual((self.p.a.todos("SELECT * FROM escritorios"), self.m.discos, await self.va(self.admin, "GET", "papelera")), ([], {web.BASE}, [])); self.coherente()

    async def test_caida_borrando_plantilla(self):
        t = await self.plantilla(); i, _ = await self.usado(plantilla=t); ahora = time.time()
        orden = "INSERT INTO papelera(tipo,objeto,nombre,dueno,cuando,caduca,lote) VALUES(?,?,'X',1,?,?,?)"
        self.p.a.a_la_vez((orden, "plantilla", t, ahora, ahora + DIA, ""), ("UPDATE plantillas SET estado='papelera' WHERE id=?", t), (orden, "escritorio", i, ahora, ahora + DIA, t))
        await self.caida(); await self.hasta(i, "papelera"); self.coherente()       # se cayó con todo apuntado y sin haber parado nada
        self.p.a.hacer("UPDATE papelera SET caduca=0 WHERE tipo='plantilla'"); await self.caida(); await self.mod.tarea()
        self.assertEqual((self.p.a.escritorio(i), self.m.discos), (None, {web.BASE})); self.coherente()

    async def test_convertir(self):
        t = await self.plantilla(); await self.va(self.admin, "POST", "plantillas/debian13xfce/convertir", {}, 409)
        j, _ = await self.escritorio(plantilla=t); await self.va(self.admin, "POST", f"plantillas/{t}/convertir", {}, 409); await self.p.s.borrar_del_todo(j)
        i = (await self.va(self.admin, "POST", f"plantillas/{t}/convertir", dict(ram=1024, cpu=1), 201))["id"]; await self.hasta(i, "apagado")
        self.assertEqual([p["id"] for p in (await self.va(self.admin, "GET", "estado"))["plantillas"]], ["debian13xfce"])
        await self.caida(); await self.mod.tarea(); await self.va(self.admin, "POST", f"escritorios/{i}/restaurar"); await self.hasta(i, "apagado"); self.coherente()
        await self.p.s.borrar_del_todo(i); await self.mod.tarea(); self.assertEqual(self.m.discos, {web.BASE}); self.coherente()

    async def test_versiones(self):
        doc, d = await self.docente(); t = await self.plantilla(doc); _, a = await self.alumno_listo("ana")
        permisos.compartir(self.p.a, dict(rol="admin"), "plantilla", t, [dict(con="todos")]); i, viejo = await self.usado(a, plantilla=t)
        k = (await self.va(doc, "POST", f"plantillas/{t}/abrir", dict(ram=1024, cpu=1), 201))["id"]; e = await self.hasta(k, "listo")
        await self.va(doc, "POST", f"plantillas/{t}/abrir", {}, 409); await self.va(doc, "POST", f"discos/{i}/publicar", {}, 404)
        self.m.dentro[e["volumen"]] = b"+krita"; v1 = self.p.a.uno("SELECT volumen FROM plantillas WHERE id=?", t)["volumen"]
        self.m.fallar = "copiar"; await self.va(doc, "POST", f"discos/{k}/publicar", {}, 202); await self.hasta(k, "error")
        self.assertEqual(self.p.a.uno("SELECT volumen v, version n FROM plantillas WHERE id=?", t), dict(v=v1, n=1)); self.coherente()
        self.m.fallar = None; await self.va(doc, "POST", f"escritorios/{k}/encender"); await self.hasta(k, "listo")
        await self.va(doc, "POST", f"discos/{k}/publicar", {}, 202); await self.hasta(k, "apagado")
        est = await self.va(doc, "GET", "estado"); x = next(p for p in est["plantillas"] if p["id"] == t); self.assertEqual(x["version"], 2)
        self.assertEqual([x["sin_publicar"] for x in est["escritorios"] if x["edita"]], [False])
        self.assertEqual((self.p.a.escritorio(i)["version"], self.dentro(i)), (1, b"apuntes")); self.assertIn(v1, self.m.discos); self.coherente()       # lo existente sigue igual
        j, n = await self.escritorio(1, plantilla=t); self.assertEqual((n["version"], self.m.entero(n["volumen"])), (2, b"debian+gimp+krita"))
        await self.va(self.admin, "POST", f"escritorios/{i}/restaurar"); y = await self.hasta(i, "apagado"); self.assertEqual((y["version"], self.m.entero(y["volumen"])), (2, b"debian+gimp+krita"))
        await self.mod.tarea(); self.assertIn(v1, self.m.discos)      # todavía la usa el punto «antes de restaurar» y el escritorio de cambios
        p, = (await self.va(self.admin, "GET", f"discos/{i}"))["puntos"]; await self.va(self.admin, "POST", f"discos/{i}/puntos/{p['id']}/volver", {}, 202); y = await self.hasta(i, "apagado")
        self.assertEqual((y["version"], self.m.entero(y["volumen"])), (1, b"debian+gimpapuntes")); self.coherente()
        for q in (i, k): await self.p.s.borrar_del_todo(q)
        await self.mod.tarea(); self.assertNotIn(v1, self.m.discos); self.coherente()

    async def test_caida_publicando(self):
        t = await self.plantilla(); k = (await self.va(self.admin, "POST", f"plantillas/{t}/abrir", dict(ram=1024, cpu=1), 201))["id"]; await self.hasta(k, "listo")
        self.p.a.marcar(k, "guardando"); self.m.nuevo("vdi-plantilla-x-1.qcow2", dentro=b"a medias"); self.p.a.hacer("INSERT INTO sobrantes VALUES('vdi-plantilla-x-1.qcow2')")
        await self.caida(); await self.hasta(k, "listo"); self.assertNotIn("vdi-plantilla-x-1.qcow2", self.m.discos); self.assertEqual(self.p.a.uno("SELECT version n FROM plantillas WHERE id=?", t)["n"], 1); self.coherente()

    async def test_fabrica_con_version_nueva_arranca(self):
        k = (await self.va(self.admin, "POST", "plantillas/debian13xfce/abrir", dict(ram=1024, cpu=1), 201))["id"]; await self.hasta(k, "listo")
        await self.va(self.admin, "POST", f"discos/{k}/publicar", {}, 202); await self.hasta(k, "apagado"); await self.caida()
        t, = (await self.va(self.admin, "GET", "estado"))["plantillas"]; self.assertEqual((t["fabrica"], t["version"]), (True, 2)); await self.va(self.admin, "DELETE", "plantillas/debian13xfce", {}, 409)
        self.assertIn(web.BASE, self.m.discos)

    async def test_cambiar_de_dueno(self):
        self.p.a.hacer("INSERT INTO categorias VALUES('otra','Otra','')")
        doc, d = await self.docente(); b, o = await self.docente("berta", ()); _, z = await self.docente("zoe", (), "otra"); ges, _ = await self.docente("ges", (), rol="gestor"); _, a = await self.alumno_listo("ana")
        t = await self.plantilla(doc); permisos.compartir(self.p.a, dict(rol="admin"), "plantilla", t, [dict(con="todos")])
        await self.va(doc, "POST", f"plantillas/{t}/dueno", dict(dueno=o), 403)
        for x in (z, a, 999, "2", None): await self.va(ges, "POST", f"plantillas/{t}/dueno", dict(dueno=x), 400)
        await self.va(ges, "POST", f"plantillas/{t}/dueno", dict(dueno=o)); await self.va(b, "GET", f"plantillas/{t}/detalle"); self.assertTrue(permisos.compartido_con(self.p.a, "plantilla", t))
        await self.va(self.admin, "POST", f"plantillas/{t}/dueno", dict(dueno=z)); self.assertEqual(permisos.compartido_con(self.p.a, "plantilla", t), [])

    # Espacio
    async def test_espacio_y_huerfanos(self):
        doc, d = await self.docente(); _, a = await self.alumno_listo("ana"); i, _ = await self.usado(a); await self.usado(1)
        self.assertEqual([x["dueno_nombre"] for x in (await self.va(doc, "GET", "almacenaje"))["escritorios"]], ["Ana"])
        r = await self.va(self.admin, "GET", "almacenaje"); self.assertEqual(len(r["escritorios"]), 2); self.assertGreater(r["pupitre"], 0)
        self.m.nuevo("vdi-perdido.qcow2"); self.m.nuevo("vdi-encima.qcow2", "vdi-perdido.qcow2"); self.m.nuevo("vdi-de-otra-parte.iso"); self.m.nuevo("ajeno.qcow2"); self.m.nuevo("vdiotro-x.qcow2")
        self.p.a.db.execute("CREATE TABLE inventada(que TEXT)"); self.p.a.hacer("INSERT INTO inventada VALUES(?)", json.dumps(dict(disco="vdi-de-otra-parte.iso")))
        self.assertEqual([x["volumen"] for x in await self.va(self.admin, "GET", "almacenaje/huerfanos")], ["vdi-encima.qcow2", "vdi-perdido.qcow2"])
        await self.va(doc, "GET", "almacenaje/huerfanos", {}, 403)
        vivo = self.p.a.escritorio(i)["volumen"]
        x = await self.va(self.admin, "POST", "almacenaje/huerfanos", dict(volumenes=["vdi-perdido.qcow2", "ajeno.qcow2", vivo, web.BASE]))
        self.assertEqual((x["hechos"], x["quedan"]), (0, ["vdi-perdido.qcow2"]))           # tiene otro encima
        x = await self.va(self.admin, "POST", "almacenaje/huerfanos", dict(volumenes=["vdi-perdido.qcow2", "vdi-encima.qcow2"])); self.assertEqual(x["hechos"], 2)
        self.assertLessEqual({vivo, "ajeno.qcow2", "vdiotro-x.qcow2", "vdi-de-otra-parte.iso", web.BASE}, self.m.discos)

    # Copias de seguridad
    def carpeta(self): return self.mod.copias.por_defecto()

    async def copia(self, c=None):
        await self.va(self.admin, "POST", "copias", {}, 202); await self.mod.copias.tarea
        u = self.p.a.ajuste("copias_ultima"); self.assertTrue(u["ok"], u)
        return copias.todas(self.carpeta())[0]

    async def otra_hora(self):
        """Los nombres llevan la hora: se envejece lo hecho para no esperar un segundo."""
        for n, d in enumerate(reversed(copias.todas(self.carpeta()))): d.rename(d.with_name(f"copia-20200101-0000{n:02}"))

    async def test_copia_y_restauracion_en_vacio(self):
        t = await self.plantilla(); i, e = await self.usado(plantilla=t); j = await self.crear(1, ram=1024); v = await self.hasta(j, "listo"); self.m.dentro[v["volumen"]] = b"en vivo"
        await self.va(self.admin, "POST", f"discos/{i}/puntos", dict(nombre="P"), 202); await self.hasta(i, "apagado")
        k, _ = await self.usado(dentro=b"otros"); await self.va(self.admin, "DELETE", f"escritorios/{k}"); await self.hasta(k, "papelera")
        (self.dir / "portadas" / "x.jpg").write_bytes(b"foto")
        z = (await self.va(self.admin, "POST", f"plantillas/{t}/abrir", dict(ram=1024, cpu=1), 201))["id"]; await self.hasta(z, "listo")
        await self.va(self.admin, "POST", f"discos/{z}/publicar", {}, 202); await self.hasta(z, "apagado"); await self.p.s.borrar_del_todo(z)      # «i» se queda en la versión 1
        d = await self.copia(); m = copias.manifiesto(d)
        self.assertEqual((m["saltados"], len(m["discos"]), copias.comprobar(d)), ([], 7, []))
        self.assertEqual({x["volumen"]: x["como"] for x in m["discos"]}[v["volumen"]], "en marcha")
        self.assertFalse([x for x in self.m.discos if "-copia-" in x]); self.coherente()
        for f in d.iterdir(): self.assertEqual(f.stat().st_mode & 0o77, 0, f)
        crudo = b"".join(copias.leer(d / m["base"]["archivo"], m["base"])); self.assertNotIn(b"vdi_sesion", crudo)
        # Otro servidor, sin nada
        otro = Falso(); otro.discos.clear(); otro.dentro.clear()
        otro.con_base = {self.m.dentro[n]: b for n, b in self.m.base.items() if n in self.m.discos}
        datos = pathlib.Path(self.tmp.name) / "nuevo"
        copias.restaurar(d, datos, otro, lambda *_: None)
        with self.assertRaisesRegex(Problema, "vacía"): copias.restaurar(d, datos, otro, lambda *_: None)
        self.assertEqual((datos / "portadas" / "x.jpg").read_bytes(), b"foto")
        antes = {x["id"]: self.m.entero(x["volumen"]) for x in self.p.a.todos("SELECT id, volumen FROM escritorios")}
        await self.cerrar(); self.dir, self.m = datos, otro; await self.abrir()
        self.assertEqual({x["id"]: self.m.entero(x["volumen"]) for x in self.p.a.todos("SELECT id, volumen FROM escritorios")}, antes)
        await self.hasta(j, "apagado"); self.assertEqual(self.p.a.escritorio(k)["estado"], "papelera"); self.coherente()
        s, _ = await self.ped(self.admin, "POST", "entrar", dict(usuario="jefa", clave="una clave larga")); self.assertEqual(s, 200)
        await self.va(self.admin, "POST", f"escritorios/{i}/encender"); await self.hasta(i, "listo")

    async def test_restauracion_interrumpida_se_repite(self):
        i, _ = await self.usado(); d = await self.copia(); otro = Falso(); otro.discos.clear(); datos = pathlib.Path(self.tmp.name) / "nuevo"
        otro.con_base = {self.m.dentro[n]: b for n, b in self.m.base.items()}
        real = otro.subir
        def falla(n, *a):
            real(n, *a)
            if "-g" in n: raise RuntimeError("se fue la luz")
        with mock.patch.object(otro, "subir", falla), self.assertRaises(RuntimeError): copias.restaurar(d, datos, otro, lambda *_: None)
        self.assertFalse((datos / "portal.db").exists()); self.assertTrue(otro.discos)
        copias.restaurar(d, datos, otro, lambda *_: None); self.assertTrue((datos / "portal.db").exists()); self.assertEqual(len(otro.discos), 2)

    async def test_copia_dañada(self):
        await self.usado(); d = await self.copia(); f = next(d.glob("vdi-*.zst")); b = bytearray(f.read_bytes()); b[len(b) // 2] ^= 1; f.write_bytes(b)
        self.assertEqual(copias.comprobar(d), [f.name])
        await self.va(self.admin, "POST", f"copias/{d.name}/comprobar", {}, 202); await self.mod.copias.tarea
        c, = (await self.va(self.admin, "GET", "copias"))["copias"]; self.assertEqual(c["comprobada"]["mal"], 1)
        otro = Falso(); otro.discos.clear()
        with self.assertRaisesRegex(Problema, "dañada"): copias.restaurar(d, pathlib.Path(self.tmp.name) / "n", otro, lambda *_: None)
        self.assertEqual(otro.discos, set())
        await self.otra_hora(); n = await self.copia(); self.assertEqual(copias.comprobar(n), [])        # lo dañado no se arrastra a la siguiente
        m = json.loads((d.parent / "copia-20200101-000000" / "manifiesto.json").read_text()); m["discos"][0]["archivo"] = "../../x"
        with self.assertRaises(Problema):
            (n / "manifiesto.json").write_text(json.dumps(m)); copias.manifiesto(n)

    async def test_enlaza_lo_que_no_cambia_y_poda(self):
        i, e = await self.usado(); j, _ = await self.usado(); self.p.a.ajustar("copias", dict(conservar=2)); a = await self.copia(); await self.otra_hora()
        await self.va(self.admin, "POST", f"escritorios/{i}/encender"); await self.hasta(i, "listo"); self.m.dentro[e["volumen"]] = b"nuevo"
        await self.va(self.admin, "POST", f"escritorios/{i}/apagar"); await self.hasta(i, "apagado")
        b = await self.copia(); como = {x["volumen"]: x["como"] for x in copias.manifiesto(b)["discos"]}
        self.assertEqual((como[e["volumen"]], como[web.BASE], como[self.p.a.escritorio(j)["volumen"]]), ("parado", "igual", "igual")); self.assertEqual((b / f"{web.BASE}.zst").stat().st_nlink, 2)
        await self.otra_hora(); await self.copia(); self.assertEqual(len(copias.todas(self.carpeta())), 2)
        self.assertEqual(copias.comprobar(copias.todas(self.carpeta())[1]), [])         # borrar la vieja no rompe las que enlazaban con ella
        for d in copias.todas(self.carpeta()): self.assertEqual(copias.comprobar(d), [])

    async def test_lo_que_no_se_puede_copiar_se_dice(self):
        i, e = await self.usado(); j, f = await self.usado(); self.m.discos.discard(f["volumen"])
        v = await self.crear(1, ram=1024); g = await self.hasta(v, "listo"); d = None
        with mock.patch.object(self.m, "copia_viva", side_effect=RuntimeError("/ruta/x")), mock.patch.object(copias.asyncio, "sleep", mock.AsyncMock()):
            d = await self.copia()
        m = copias.manifiesto(d); self.assertEqual({x["volumen"] for x in m["saltados"]}, {f["volumen"], g["volumen"]}); self.assertNotIn("/ruta", str(m["saltados"]))
        self.assertEqual(len(m["discos"]), 2); c, = (await self.va(self.admin, "GET", "copias"))["copias"]; self.assertEqual(len(c["saltados"]), 2); self.assertEqual([x["id"] for x in c["escritorios"]], [i])

    async def test_encender_a_media_copia(self):
        """Quien enciende no espera a la copia, y la copia no se queda con una lectura a medias."""
        i, e = await self.usado(); self.m.lento = 0.15
        await self.va(self.admin, "POST", "copias", {}, 202)
        while "«E»" not in (self.mod.copias.trabajo or {}).get("texto", ""): await asyncio.sleep(0.005)
        await asyncio.sleep(0.05); await self.va(self.admin, "POST", f"escritorios/{i}/encender"); await self.hasta(i, "listo"); self.m.dentro[e["volumen"]] = b"cambiado"
        await self.mod.copias.tarea; m = copias.manifiesto(copias.todas(self.carpeta())[0])
        x = next(x for x in m["discos"] if x["volumen"] == e["volumen"]); self.assertEqual((x["como"], m["saltados"]), ("en marcha", []))
        self.assertEqual(b"".join(copias.leer(copias.todas(self.carpeta())[0] / x["archivo"], x)), b"debiancambiado")

    async def test_restaurar_a_media_copia(self):
        i, e = await self.usado(); self.m.lento = 0.1; await self.va(self.admin, "POST", "copias", {}, 202)
        await self.va(self.admin, "POST", f"escritorios/{i}/restaurar"); n = await self.hasta(i, "apagado"); await self.mod.copias.tarea
        d = copias.todas(self.carpeta())[0]; m = copias.manifiesto(d); self.assertEqual(m["saltados"], []); foto = self.dir / "foto.db"; self.mod.copias.sacar_base(d, m, foto)
        import sqlite3
        db = sqlite3.connect(foto); self.assertEqual(db.execute("SELECT volumen, generacion FROM escritorios").fetchone(), (n["volumen"], 2)); db.close()
        self.assertIn(n["volumen"], [x["volumen"] for x in m["discos"]])

    async def test_sin_sitio_y_caida(self):
        i, _ = await self.usado()
        with mock.patch.object(shutil, "disk_usage", return_value=mock.Mock(free=10**9)):
            await self.va(self.admin, "POST", "copias", {}, 202); await self.mod.copias.tarea
        self.assertIn("No cabe", self.p.a.ajuste("copias_ultima")["texto"]); self.assertIn("No cabe", (await self.va(self.admin, "GET", "estado"))["copias"]["aviso"])
        self.assertEqual(list(self.carpeta().iterdir()), [])
        medias = self.carpeta() / ".copia-20260101-000000.a-medias"; medias.mkdir(); (medias / "x").write_text("x")
        self.m.nuevo("vdi-copia-abc.qcow2"); self.p.a.hacer("INSERT INTO sobrantes VALUES('vdi-copia-abc.qcow2')")
        await self.caida(); self.assertFalse(medias.exists()); self.assertNotIn("vdi-copia-abc.qcow2", self.m.discos); self.coherente()

    async def test_parar_una_copia(self):
        await self.usado(); self.m.lento = 0.3; await self.va(self.admin, "POST", "copias", {}, 202); await self.va(self.admin, "POST", "copias", {}, 409)
        await asyncio.sleep(0.2); await self.va(self.admin, "POST", "copias/parar"); await self.mod.copias.tarea
        self.assertEqual(list(self.carpeta().iterdir()), []); self.coherente()

    async def test_recuperar_un_escritorio(self):
        _, a = await self.alumno_listo("ana"); t = await self.plantilla(); i, e = await self.usado(a, plantilla=t); base = self.m.base[e["volumen"]]
        self.m.con_base = {b"apuntes": base}; d = await self.copia()
        self.m.dentro[e["volumen"]] = b"borrado sin querer"
        await self.va(self.admin, "POST", f"copias/{d.name}/recuperar", dict(escritorio=i), 202); await self.mod.copias.tarea; self.assertTrue(self.p.a.ajuste("copias_aviso")["ok"])
        self.assertEqual((self.dentro(i), self.p.a.todos("SELECT nombre FROM puntos")), (b"apuntes", [dict(nombre="Antes de recuperar una copia")])); self.coherente()
        # Y si ya no existe nada de él, ni su plantilla
        self.p.a.ajustar("papelera", dict(horas=0)); await self.p.s.borrar_del_todo(i); await self.va(self.admin, "DELETE", f"plantillas/{t}"); await self.quieto(); self.assertEqual(self.m.discos, {web.BASE})
        await self.va(self.admin, "POST", f"copias/{d.name}/recuperar", dict(escritorio=i), 202); await self.mod.copias.tarea; self.assertTrue(self.p.a.ajuste("copias_aviso")["ok"], self.p.a.ajuste("copias_aviso"))
        x = self.p.a.escritorio(i); self.assertEqual((x["dueno"], x["estado"], self.m.entero(x["volumen"])), (a, "apagado", b"debian+gimpapuntes")); await self.mod.tarea(); self.coherente()
        await self.va(self.admin, "POST", f"escritorios/{i}/encender"); await self.hasta(i, "listo")
        await self.va(self.admin, "POST", f"copias/{d.name}/recuperar", dict(escritorio=i), 409); await self.va(self.admin, "POST", f"copias/{d.name}/recuperar", dict(escritorio="nada"), 404)

    async def test_ajustes_de_copias_y_permisos(self):
        ges, _ = await self.docente("ges", (), rol="gestor")
        for m, r in (("GET", "copias"), ("POST", "copias"), ("POST", "copias/ajustes"), ("DELETE", "copias/copia-20260101-000000")): await self.va(ges, m, r, {}, 403)
        bien = dict(carpeta="", activa=True, cada="dia", dia=0, hora="03:00", conservar=7)
        for x in (dict(hora="25:00"), dict(cada="mes"), dict(conservar=0), dict(dia=7), dict(activa=1), dict(carpeta="copias"), dict(carpeta="/no/existe"), dict(carpeta=str(self.dir)), dict(carpeta=str(self.dir.parent)), dict(carpeta="/")):
            await self.va(self.admin, "POST", "copias/ajustes", {**bien, **x}, 400)
        otra = pathlib.Path(self.tmp.name).parent / (pathlib.Path(self.tmp.name).name + "-usb"); otra.mkdir(); self.addCleanup(shutil.rmtree, otra, True)
        await self.va(self.admin, "POST", "copias/ajustes", {**bien, "carpeta": str(otra)}); await self.usado(); await self.va(self.admin, "POST", "copias", {}, 202); await self.mod.copias.tarea
        self.assertEqual(len(copias.todas(otra)), 1); (otra / copias.MARCA).rename(otra / "fuera")          # disco desconectado
        self.assertIn("conectado", (await self.va(self.admin, "GET", "copias"))["mal"]); await self.va(self.admin, "POST", "copias", {}, 202); await self.mod.copias.tarea; self.assertEqual(len(copias.todas(otra)), 1)
        (otra / copias.MARCA).touch(); await self.va(self.admin, "DELETE", "copias/copia-20260101-000000", {}, 409)          # una señal cualquiera no vale: tiene que ser la suya
        (otra / "fuera").replace(otra / copias.MARCA)
        for n in ("../../x", "copia-20260101-000000", ".."): await self.va(self.admin, "DELETE", "copias/" + n.replace("/", "%2F"), {}, 404)

    async def test_a_su_hora(self):
        c = self.mod.copias; hechas = []; h = lambda *x: datetime.datetime(2027, 3, *x)
        def empezar(quien): hechas.append(quien); self.p.a.ajustar("copias_intento", self.reloj.timestamp())
        async def a_las(*x):
            self.reloj = h(*x); n = len(hechas); c.a_su_hora(self.reloj); return len(hechas) - n
        with mock.patch.object(c, "empezar", empezar):
            self.assertEqual(await a_las(1, 4), 0)              # desactivadas
            aj = dict(activa=True, cada="dia", dia=0, hora="03:00", conservar=7, desde=h(1, 12).timestamp()); self.p.a.ajustar("copias", aj)
            self.assertEqual([await a_las(*x) for x in ((1, 13), (2, 2, 59), (2, 3, 0), (2, 3, 1), (2, 23), (3, 9), (3, 10))], [0, 0, 1, 0, 0, 1, 0])      # el 3 estuvo apagado a las 3: al volver
            self.p.a.ajustar("copias", {**aj, "cada": "semana", "dia": 4})      # viernes; el 5 de marzo de 2027 lo es
            self.assertEqual([await a_las(*x) for x in ((4, 4), (5, 2), (5, 3), (6, 3), (11, 3), (12, 3))], [0, 0, 1, 0, 0, 1])

    async def test_reintenta_la_copia_que_falla(self):
        c = self.mod.copias; h = lambda *x: datetime.datetime(2027, 3, *x); hechas = []
        def empezar(quien): hechas.append(quien); self.p.a.ajustar("copias_intento", self.reloj.timestamp()); self.p.a.ajustar("copias_ultima", {**self.p.a.ajuste("copias_ultima"), "cuando": self.reloj.timestamp(), "fallos": self.p.a.ajuste("copias_ultima")["fallos"] + 1})
        self.p.a.ajustar("copias", dict(activa=True, cada="semana", dia=4, hora="03:00", conservar=7, desde=h(1, 1).timestamp())); self.p.a.ajustar("copias_intento", h(5, 3).timestamp())
        self.p.a.ajustar("copias_ultima", {"cuando": h(5, 3).timestamp(), "ok": False, "texto": "x", "fallos": 1})
        with mock.patch.object(c, "empezar", empezar):
            for x, n in (((5, 3, 30), 0), ((5, 4, 1), 1), ((5, 4, 30), 1), ((5, 5, 2), 2), ((5, 6, 3), 3), ((5, 9), 3)): self.reloj = h(*x); c.a_su_hora(self.reloj); self.assertEqual(len(hechas), n, x)

    async def test_un_archivo_borrado_no_tira_la_copia(self):
        d = pathlib.Path(tempfile.mkdtemp()); (d / "t").mkdir(); (d / "t/a").write_bytes(b"1"); (d / "t/b").write_bytes(b"2"); (d / "t/z").symlink_to("/etc/passwd"); s = io.BytesIO(); de_verdad = open
        def abre(r, *x):
            if str(r).endswith("/a"): os.unlink(r)
            return de_verdad(r, *x)
        with tarfile.open(fileobj=s, mode="w|") as t, mock.patch.object(copias, "open", abre, create=True): copias.meter(t, d / "t", "t")
        self.assertEqual(tarfile.open(fileobj=io.BytesIO(s.getvalue())).getnames(), ["t", "t/b"])

    async def test_cambiar_la_base_de_un_qcow2(self):
        ruta = b"/a/vdi-plantilla-x.qcow2"; cab = bytearray(b"QFI\xfb" + (3).to_bytes(4) + (400).to_bytes(8) + len(ruta).to_bytes(4) + (16).to_bytes(4)); cab += b"\0" * (400 - len(cab)) + ruta; cab += b"\0" * (70000 - len(cab)) + b"datos"
        for nueva in ("/a/vdialmacenaje-plantilla-x.qcow2", "/a/v-p.qcow2"):
            r = b"".join(copias.cambiar_base(iter([bytes(cab), b"mas"]), nueva)); n = int.from_bytes(r[16:20])
            self.assertEqual((r[400:400 + n].decode(), r[400 + n:70000].strip(b"\0"), r[70000:], len(r)), (nueva, b"", b"datosmas", len(cab) + 3))
        for malo in (b"no es", bytes(cab[:400]) + b"x" * 100):
            with self.assertRaises(Problema): list(copias.cambiar_base(iter([malo]), "/a/" + "y" * 90))


for n in [n for n in dir(Base) if n.startswith("test_")]:       # las del portal ya se pasan en su archivo
    setattr(Caso, n, None)
del Base

if __name__ == "__main__":
    unittest.main()
