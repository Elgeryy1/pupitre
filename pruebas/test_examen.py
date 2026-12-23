"""Modo examen con motor, pantalla e invitado simulados. Uso: python -m unittest pruebas.test_examen"""
import asyncio, json, struct, time, unittest
from unittest import mock
from xml.etree import ElementTree
from vdi import rdp_web, spice
from vdi.almacen import Problema
from vdi.partes import examen
from vdi.partes.entradas import Corte
from vdi.rfb import PORTAPAPELES, Filtro
from vdi.web import Conexion
from pruebas.test_clase import SALUDO, Clase as Base, codif, qemu, texto

NADA = dict(red="nada", portapapeles=False, archivos=False, sonido=False, usb=False, programa=False, rdp=False, enlace=False, otros=False)
TODO = dict.fromkeys(examen.PERMISOS, True) | dict(red="todo")
G = dict(tipo="grupo", valor="general/G")


class Cable:
    """Dominio de mentira con tres tarjetas: internet, práctica y la de escritorio remoto."""
    def __init__(self):
        self.cambios, self.falla = [], False
        self.xml = ElementTree.fromstring("<domain><devices><interface type='network'><mac address='52:54:00:00:00:01'/></interface><interface type='udp'><mac address='52:54:01:00:00:01'/>"
                                          "</interface><interface type='user'><mac address='52:54:02:00:00:01'/></interface></devices></domain>")

    def XMLDesc(self): return ElementTree.tostring(self.xml, encoding="unicode")

    def updateDeviceFlags(self, t, _):
        if self.falla: raise RuntimeError("no")
        n = ElementTree.fromstring(t); self.cambios.append((n.get("type"), n.find("link").get("state")))
        for v in self.xml.iterfind("devices/interface"):
            if v.find("mac").get("address") == n.find("mac").get("address"):
                for l in v.findall("link"): v.remove(l)
                v.append(n.find("link"))

    def cortadas(self): return [n.get("type") for n in self.xml.iterfind("devices/interface") if n.find("link") is not None and n.find("link").get("state") == "down"]


class Portapapeles(unittest.TestCase):
    def test_no_pasa_en_ningun_sentido(self):
        f = Filtro(); f.pasar(SALUDO)
        self.assertEqual(f.pasar(codif(7, PORTAPAPELES, 0)), codif(7, PORTAPAPELES, 0))
        self.assertEqual(f.compartir(False), codif(7, 0))                       # con la pantalla ya abierta: la máquina deja de ofrecerlo
        self.assertEqual((f.compartir(False), f.pasar(texto(b"chuleta") + qemu(30))), (b"", qemu(30)))
        self.assertEqual(f.pasar(codif(7, PORTAPAPELES, 0)), codif(7, 0))
        self.assertEqual((f.compartir(True), f.pasar(texto(b"hola"))), (codif(7, PORTAPAPELES, 0), texto(b"hola")))

    def test_mirar_y_luego_controlar_no_lo_devuelve(self):
        f = Filtro(False); f.compartir(False); f.pasar(SALUDO + codif(7, PORTAPAPELES))
        self.assertEqual((f.mandar(True), f.pasar(texto(b"x"))), (codif(7), b""))


class Examen(Base):
    async def abrir(self):
        await super().abrir()
        self.x = self.p.por_nombre["examen"]
        if not hasattr(self, "cables"): self.cables = {}
        self.m.dominio = lambda u: self.cables.setdefault(u, Cable()) if u in self.m.vivos else None

    def otra_plantilla(self, e):
        self.p.a.hacer("INSERT INTO plantillas(id,nombre,volumen,estado,creado) VALUES('x','X','vdi-plantilla-x.qcow2','lista',1)"); self.p.a.hacer("UPDATE escritorios SET plantilla='x' WHERE id=?", e)

    async def aula(self, visores=("navegador", "programa", "rdp")):
        await self.configurar(); self.p.por_nombre["visores"].puertos.update(programa=1, rdp=1)
        self.doc, self.d = await self.docente("doc", "G"); self.ana, self.a = await self.alum("ana"); self.luis, self.l = await self.alum("luis")
        self.ea, self.el = [await self.crear(q, ram=1024, red="internet") for q in (self.a, self.l)]
        for e in (self.ea, self.el): await self.hasta(e, "listo")
        self.p.a.hacer("UPDATE escritorios SET visores=?", json.dumps({v: v in visores for v in ("navegador", "programa", "rdp")}))

    def datos(self, **x):
        return {**dict(titulo="Redes", detalle="Sin apuntes", ambito=G, minutos=30, permite=NADA, al_acabar="bloquear", encender=False), **x}

    async def empieza(self, c=None, **x):
        return (await self.ok(c or self.doc, "POST", "examenes", self.datos(**x)))["id"]

    def puesto(self, i, e): return self.p.a.uno("SELECT * FROM examen_puestos WHERE examen=? AND escritorio=?", i, e)

    async def test_ni_ssh_ni_webs(self):
        """Las entradas sin pantalla no se saltan el examen: ni las nuevas, ni la que ya estaba abierta, ni la web de otra persona."""
        await self.aula(); en = self.p.por_nombre["entradas"]; ana, doc = en.persona(self.a), en.persona(self.d); ea, el = [self.p.a.escritorio(i) for i in (self.ea, self.el)]
        with mock.patch.object(en, "permite", return_value=True):
            for q in ("ssh", "web"): en.exigir(ana, ea, q)
            c = Conexion(ana, ea); c.anuncio, c.filtro = None, Corte(True, c.fin.set)
            with self.p.dentro(c):
                i = await self.empieza(permite={**TODO, "red": "nada", "rdp": False, "otros": False}); await self.hasta_fase(i, self.ea, "dentro")
                for _ in range(100):
                    if c.fin.is_set(): break
                    await asyncio.sleep(0.02)
                self.assertTrue(c.fin.is_set())
            for q in ("ssh", "web"):
                for e in (ea, el):
                    with self.assertRaisesRegex(Problema, "Durante el examen"): en.exigir(ana, e, q)
                en.exigir(doc, ea, q)                           # el límite es del alumnado
            self.assertEqual({x["que"] for x in self.p.a.todos("SELECT que FROM examen_intentos WHERE persona=?", self.a)}, {"ssh", "web"})
            self.assertFalse(self.p.a.todos("SELECT 1 FROM examen_intentos WHERE persona=?", self.l))
            await self.ok(self.doc, "POST", f"examenes/{i}/terminar", {}); self.p.a.hacer("DELETE FROM examenes"); self.x.cargar()
            i = await self.empieza(permite=TODO); await self.hasta_fase(i, self.ea, "dentro")
            for q in ("ssh", "web"): en.exigir(ana, ea, q)      # si se permite todo, también esto

    async def test_escritorio_remoto_en_el_navegador(self):
        """Con permiso se abre, y no cuenta como intento de cambiar nada. Sin él, no."""
        await self.aula(); visores = self.p.por_nombre["visores"]
        async def contesta(*_): return None, mock.Mock(), b"\x03\0\0\x13\x0e\xd0\0\0\0\0\0\x02\0\x08\0\x01\0\0\0"
        intentos = lambda: {x["que"] for x in self.p.a.todos("SELECT que FROM examen_intentos")}
        with mock.patch.object(rdp_web, "WEB", self.p.datos), mock.patch.object(visores, "entrar_rdp", contesta):
            (self.p.datos / "ironrdp").mkdir()
            i = await self.empieza(permite=TODO); await self.hasta_fase(i, self.ea, "dentro")
            self.assertIn("billete", await self.ok(self.ana, "POST", f"entradas/{self.ea}/rdp", {}))
            self.assertEqual(intentos(), set())
            await self.ok(self.doc, "POST", f"examenes/{i}/terminar", {}); self.p.a.hacer("DELETE FROM examenes"); self.x.cargar()
            i = await self.empieza(permite={**TODO, "rdp": False}); await self.hasta_fase(i, self.ea, "dentro")
            self.assertIn("Durante el examen", await self.no(self.ana, "POST", f"entradas/{self.ea}/rdp")); self.assertEqual(intentos(), {"rdp"})

    async def hasta_fase(self, i, e, fase):
        for _ in range(300):
            if (u := self.puesto(i, e)) and u["fase"] == fase: return u
            await self.x.tarea(); await self.p.s.conciliar(); await asyncio.sleep(0.01)
        self.fail(self.puesto(i, e))

    async def no(self, c, m, r, d=None, cod=409):
        s, x = await self.ped(c, m, r, d or {}); self.assertEqual(s, cod, (r, x)); return x["error"]

    def cable(self, e): return self.cables[self.p.a.escritorio(e)["uuid"]]

    async def test_corta_la_red_y_la_devuelve(self):
        await self.aula(); i = await self.empieza(); await self.x.cables()
        self.assertEqual((self.cable(self.ea).cortadas(), self.puesto(i, self.ea)["cortada"]), (["network", "udp"], 1))      # la del escritorio remoto no sale a ningún sitio
        n = len(self.cable(self.ea).cambios); await self.x.cables(); self.assertEqual(len(self.cable(self.ea).cambios), n)      # sin cambios no se toca
        raiz = ElementTree.fromstring(Cable().XMLDesc()); self.x.dominio(self.p.a.escritorio(self.ea), raiz)
        self.assertEqual([n.find("link") is not None for n in raiz.iterfind("devices/interface")], [True, True, False])        # si se enciende a mitad, nace sin red
        self.cable(self.ea).falla = True                                                                                      # no se puede devolver: insiste
        await self.ok(self.doc, "POST", f"examenes/{i}/anular"); await self.x.cables()
        self.assertEqual((self.puesto(i, self.ea)["cortada"], self.puesto(i, self.el)["cortada"], self.cable(self.el).cortadas()), (1, 0, []))
        self.cable(self.ea).falla = False; await self.x.cables()
        self.assertEqual((self.puesto(i, self.ea)["cortada"], self.cable(self.ea).cortadas(), self.p.a.escritorio(self.ea)["estado"]), (0, [], "listo"))

    async def test_solo_internet(self):
        await self.aula(); await self.empieza(permite={**NADA, "red": "practicas"}); await self.x.cables()
        self.assertEqual(self.cable(self.ea).cortadas(), ["network"])

    async def test_limites_en_el_servidor(self):
        await self.aula(); otro = await self.crear(self.a, ram=1024, encender=False, nombre="Otro"); await self.hasta(otro, "apagado")
        self.p.a.hacer("UPDATE escritorios SET creador=? WHERE dueno=?", self.a, self.a)
        self.p.a.hacer("INSERT INTO compartido(tipo,objeto,con,valor) VALUES('plantilla','debian13xfce','todos','')")
        i = await self.empieza(ambito=G, plantilla="")
        # el otro escritorio de Ana es del mismo grupo: también está en el examen; se saca para probar «otros»
        self.p.a.hacer("DELETE FROM examen_puestos WHERE escritorio=?", otro); self.otra_plantilla(otro)
        self.p.a.hacer("UPDATE examenes SET plantilla='debian13xfce'"); self.x.cargar()
        for m, r, d in (("POST", f"escritorios/{otro}/encender", None), ("POST", f"escritorios/{self.ea}/restaurar", None), ("DELETE", f"escritorios/{self.ea}", None), ("POST", f"equipos/{self.ea}", dict(nombre="Z")),
                        ("POST", f"visores/{self.ea}/programa", None), ("POST", f"visores/{self.ea}/rdp", None), ("POST", "escritorios", dict(nombre="N", plantilla="debian13xfce", ram=1024, cpu=1, red="internet", encender=False))):
            await self.no(self.ana, m, r, d)
        u = next(u for u in (await self.est(self.doc))["examenes"][0]["puestos"] if u["persona"] == self.a)
        self.assertEqual({x["que"] for x in u["intentos"]}, {examen.INTENTOS[k] for k in ("otro", "restaurar", "borrar", "cambiar", "programa", "rdp", "crear")})
        for m, r, d in (("POST", f"escritorios/{self.ea}/restaurar", None), ("DELETE", f"escritorios/{self.ea}", None), ("POST", f"equipos/{self.ea}", dict(nombre="Z")), ("POST", f"equipos/{self.ea}/dueno", dict(dueno=self.l))):
            await self.no(self.admin, m, r, d)                                  # tampoco desde fuera, sin querer
        self.assertEqual(self.p.s.sin(self.ea).keys(), {*examen.FUERA, "ssh", "web", "paradas", "cambios"})
        yo = await self.est(self.ana); tarjetas = {e["id"]: e for e in yo["escritorios"]}
        self.assertIn("solo puedes", tarjetas[otro]["no_abre"]); self.assertNotIn("no_abre", tarjetas[self.ea]); self.assertEqual(tarjetas[self.ea]["visores"], ["navegador"])
        self.assertIn("Sin red", yo["examen"][0]["limites"]); self.assertNotIn("examenes", yo)
        await self.ok(self.doc, "POST", f"examenes/{i}/anular"); await self.ok(self.ana, "POST", f"escritorios/{otro}/encender")

    async def test_lo_que_ya_estaba_abierto(self):
        await self.aula(); otro = await self.crear(self.a, ram=1024, nombre="Otro"); await self.hasta(otro, "listo")
        self.otra_plantilla(otro)
        self.p.a.hacer("UPDATE escritorios SET creador=dueno")
        f = (await self.ok(self.ana, "POST", f"visores/{self.ea}/enlace", dict(dias=1)))["ruta"].split("#")[1]
        libre = await self.cliente(); we = await libre.ws_connect("/api/enlace/pantalla", headers=self.ORIGEN, protocols=("binary", "ficha." + f)); await we.send_bytes(SALUDO); await self.calma()
        ws, maq = await self.pantalla(self.ana, self.p.a.escritorio(self.ea)); wo, _ = await self.pantalla(self.ana, self.p.a.escritorio(otro))
        await self.empieza(plantilla="debian13xfce")
        self.assertTrue(await self.cerrado(we)); self.assertTrue(await self.cerrado(wo)); self.assertFalse(ws.closed)
        await ws.send_bytes(texto(b"chuleta") + qemu(30)); await self.calma()
        self.assertNotIn(b"chuleta", maq.recibido); self.assertIn(qemu(30), maq.recibido); self.assertTrue((await self.est(self.doc))["examenes"][0]["puestos"][0]["conectado"])
        self.assertIn("enlace directo", await self.no(libre, "POST", "enlace/ver", dict(ficha=f)))
        self.assertIn("Entrar con un enlace directo", [x["que"] for x in (await self.est(self.doc))["examenes"][0]["puestos"][0]["intentos"]])
        await ws.close(); await self.calma()
        u = (await self.est(self.doc))["examenes"][0]["puestos"][0]; self.assertEqual((u["conectado"], u["cortes"], u["salio"] is not None), (False, 1, True))

    async def test_acaba_guarda_y_bloquea(self):
        await self.aula(); i = await self.empieza(extra=[dict(persona=self.a, minutos=10)])
        self.assertAlmostEqual(self.puesto(i, self.ea)["fin"] - self.puesto(i, self.el)["fin"], 600, 1)
        self.assertNotIn("extra", json.dumps((await self.est(self.ana))["examen"]))
        ws, _ = await self.pantalla(self.luis, self.p.a.escritorio(self.el))
        self.p.a.hacer("UPDATE examen_puestos SET fin=? WHERE escritorio=?", time.time() - 1, self.el); self.x.cargar(); await self.x.tarea()
        self.assertTrue(await self.cerrado(ws)); u = await self.hasta_fase(i, self.el, "hecho")
        self.assertEqual((u["guardado"], u["bloqueado"], self.p.a.escritorio(self.el)["estado"]), (1, 1, "apagado"))
        self.assertEqual([p["nombre"] for p in self.p.a.todos("SELECT * FROM puntos WHERE escritorio=?", self.el)], ["Examen: Redes"])
        self.assertIn("desbloquee", await self.no(self.luis, "POST", f"escritorios/{self.el}/encender"))
        self.assertEqual(self.puesto(i, self.ea)["fase"], "dentro")                         # Ana sigue con su tiempo
        await self.ok(self.doc, "POST", f"escritorios/{self.el}/encender"); await self.hasta(self.el, "listo")      # el docente entra a corregir
        await self.no(self.luis, "GET", f"escritorios/{self.el}/pantalla")
        await self.ok(self.doc, "POST", f"examenes/{i}/desbloquear", dict(persona=self.l)); await self.ok(self.luis, "POST", f"escritorios/{self.el}/apagar"); await self.hasta(self.el, "apagado")
        await self.ok(self.doc, "POST", f"examenes/{i}/tiempo", dict(persona=self.l, minutos=5)); self.assertEqual(self.puesto(i, self.el)["fase"], "dentro")     # se le deja volver
        await self.ok(self.doc, "POST", f"examenes/{i}/terminar")
        for e in (self.ea, self.el): await self.hasta_fase(i, e, "hecho")
        await self.x.tarea(); self.assertEqual(self.p.a.uno("SELECT estado FROM examenes")["estado"], "acabado"); self.assertEqual(len(self.p.a.todos("SELECT 1 FROM puntos WHERE escritorio=?", self.el)), 2)

    async def test_sin_punto_se_dice(self):
        await self.aula(); i = await self.empieza(al_acabar="parar"); self.m.fallar = "capa"
        with mock.patch.object(examen, "VECES", 1): await self.ok(self.doc, "POST", f"examenes/{i}/terminar"); u = await self.hasta_fase(i, self.ea, "hecho")
        self.assertEqual((u["guardado"], u["bloqueado"]), (0, 0)); self.assertIn("Sin punto guardado", u["aviso"])

    async def test_reinicio_a_mitad(self):
        await self.aula(); i = await self.empieza(); fin = self.puesto(i, self.ea)["fin"]; await self.x.cables(); galletas = [(c.session.cookie_jar, c) for c in (self.ana, self.doc)]
        await self.cerrar(); await self.abrir()
        self.assertEqual((self.puesto(i, self.ea)["fin"], "portapapeles" in self.p.s.sin(self.ea), self.cable(self.ea).cortadas()), (fin, True, ["network", "udp"]))
        self.p.a.hacer("UPDATE examen_puestos SET fase='cerrando', cerrado=?", time.time()); await self.cerrar(); await self.abrir()      # cae mientras se guarda
        for e in (self.ea, self.el): u = await self.hasta_fase(i, e, "hecho"); self.assertEqual(u["guardado"], 1)
        self.assertEqual(len(self.p.a.todos("SELECT 1 FROM puntos WHERE tipo='examen'")), 2)

    async def test_programado(self):
        await self.aula(); i = await self.empieza(empieza=time.time() + 3600, extra=[dict(persona=self.a, minutos=5)])
        self.assertEqual((self.p.s.sin(self.ea), (await self.est(self.ana))["proximos"][0]["minutos"], (await self.est(self.luis))["proximos"][0]["minutos"]), ({}, 35, 30))
        await self.ok(self.doc, "POST", f"examenes/{i}", self.datos(titulo="Otro", minutos=20)); x = (await self.est(self.doc))["examenes"][0]; self.assertEqual((x["titulo"], x["minutos"], x["extra"], x["total"]), ("Otro", 20, [], 2))
        self.p.a.hacer("UPDATE examenes SET empieza=?", time.time() - 60); await self.x.tarea()
        self.assertAlmostEqual(self.puesto(i, self.ea)["fin"], time.time() + 1200, delta=5)            # tarde, pero con todo su tiempo
        await self.no(self.doc, "POST", f"examenes/{i}", self.datos()); await self.no(self.doc, "DELETE", f"examenes/{i}")
        await self.ok(self.doc, "POST", f"examenes/{i}/anular")
        async with self.x.enchufando:                                                                 # anular devuelve la red en segundo plano: que no lo haga mientras se mira
            self.p.a.hacer("UPDATE examen_puestos SET cortada=1 WHERE examen=?", i); self.assertIn("devolviendo la red", await self.no(self.doc, "DELETE", f"examenes/{i}"))
        await self.x.cables(); await self.ok(self.doc, "DELETE", f"examenes/{i}")
        j = await self.empieza(empieza=time.time() + 60); self.p.a.hacer("UPDATE examenes SET empieza=? WHERE id=?", time.time() - 7200, j); await self.x.tarea()
        x = (await self.est(self.doc))["examenes"][0]; self.assertEqual((x["estado"], x["puestos"]), ("acabado", [])); self.assertIn("No llegó a empezar", x["aviso"])

    async def test_dos_docentes(self):
        await self.aula(); eva, _ = await self.docente("eva", "G"); fuera, _ = await self.docente("fuera", "H"); i = await self.empieza()
        await self.no(fuera, "POST", f"examenes/{i}/terminar", cod=404); self.assertEqual((await self.est(fuera))["examenes"], []); await self.no(self.ana, "GET", "examenes", cod=403)
        await self.ok(eva, "POST", f"examenes/{i}/tiempo", dict(minutos=5, tenia=30)); self.assertIn("Otra persona", await self.no(self.doc, "POST", f"examenes/{i}/tiempo", dict(minutos=5, tenia=30)))
        x = (await self.est(self.doc))["examenes"][0]; self.assertEqual(x["minutos"], 35); self.assertIn("5 min más para todos", x["nota"])
        self.assertAlmostEqual(self.puesto(i, self.ea)["fin"], time.time() + 2100, delta=5)
        t = await self.no(eva, "POST", "examenes", self.datos(titulo="Encima", empieza=time.time() + 600)); self.assertIn("ya tienen «Redes»", t)
        await self.ok(eva, "POST", "examenes", self.datos(titulo="Después", empieza=time.time() + 2400))
        await self.no(self.doc, "POST", f"examenes/{i}/empezar"); await self.ok(eva, "POST", f"examenes/{i}/terminar"); await self.ok(self.doc, "POST", f"examenes/{i}/terminar")

    async def test_se_juntan_por_dar_mas_tiempo(self):
        await self.aula(); i = await self.empieza(); j = await self.empieza(titulo="Dos", empieza=time.time() + 1900, minutos=10, permite={**NADA, "red": "todo"})
        await self.ok(self.doc, "POST", f"examenes/{i}/tiempo", dict(persona=self.a, minutos=60)); self.p.a.hacer("UPDATE examenes SET empieza=? WHERE id=?", time.time() - 1, j)
        self.p.a.hacer("UPDATE examen_puestos SET fin=? WHERE escritorio=?", time.time() - 1, self.el); self.x.cargar(); await self.hasta_fase(i, self.el, "hecho"); await self.x.tarea()
        self.assertEqual((self.puesto(j, self.ea), self.puesto(j, self.el)["fase"], self.puesto(i, self.el)["bloqueado"]), (None, "dentro", 0))
        self.assertIn("Falta ana", self.p.a.uno("SELECT aviso FROM examenes WHERE id=?", j)["aviso"])
        self.p.a.hacer("UPDATE examenes SET empieza=? WHERE id=?", time.time() - 900, j); await self.ok(self.doc, "POST", f"examenes/{i}/terminar", dict(persona=self.a)); await self.hasta_fase(i, self.ea, "hecho"); await self.x.tarea()
        self.assertAlmostEqual(self.puesto(j, self.ea)["fin"], time.time() + 600, delta=5); await self.x.cables()
        self.assertEqual(self.x.dentro[self.ea]["examen"], j)
        raiz = ElementTree.fromstring(Cable().XMLDesc()); self.x.dominio(self.p.a.escritorio(self.ea), raiz); self.assertIsNone(raiz.find("devices/interface/link"))       # manda la red del examen nuevo

    async def test_nada_lo_para(self):
        await self.aula(); eq, re = self.p.por_nombre["equipos"], self.p.por_nombre["recursos"]; i = await self.empieza()
        self.p.a.hacer("UPDATE escritorios SET apagar_tras=1, apagar_inactivo=1, encendido=1 WHERE id=?", self.ea)
        eq.mirado[self.ea] = 1; eq._apagados(); self.assertNotIn(self.ea, eq.avisados)
        re.parar(self.ea, "prueba"); await self.p.s.conciliar(); self.assertEqual(self.p.a.escritorio(self.ea)["estado"], "listo")
        await self.ok(self.doc, "POST", f"examenes/{i}/anular"); eq._apagados(); self.assertIn(self.ea, eq.avisados)

    async def test_reserva_obligatoria(self):
        await self.aula(); re = self.p.por_nombre["recursos"].reservas
        self.p.a.hacer("UPDATE recursos SET activo=1, obligatoria=1 WHERE id='memoria'"); e = self.p.a.escritorio(self.ea)
        with self.assertRaises(Exception): re.permitir(e)
        await self.empieza(); re.permitir(e)                                    # se puede volver a encender a mitad de examen
        self.p.s.ram_max = 1024
        with self.assertRaises(Exception): re.permitir({**e, "ram": 4096})      # pero solo si cabe

    async def test_no_se_borra_al_ser_de_usar_y_tirar(self):
        await self.aula(); self.p.a.hacer("UPDATE escritorios SET temporal=1 WHERE id=?", self.ea); i = await self.empieza(); await self.ok(self.doc, "POST", f"examenes/{i}/terminar")
        await self.hasta_fase(i, self.ea, "hecho"); await self.p.por_nombre["equipos"].tarea(); self.assertEqual(self.p.a.escritorio(self.ea)["estado"], "apagado")

    async def test_quien_llega_tarde_y_quien_se_va(self):
        await self.aula(); i = await self.empieza(); eva, v = await self.alum("eva"); e = await self.crear(v, ram=1024); await self.x.tarea()
        self.assertAlmostEqual(self.puesto(i, e)["fin"], self.puesto(i, self.ea)["fin"], delta=1)
        await self.ok(self.admin, "POST", f"personas/{self.a}", dict(categoria="general", grupo="H")); await self.x.tarea(); self.assertEqual(self.puesto(i, self.ea)["fase"], "dentro")
        self.assertIn("portapapeles", self.p.s.sin(self.ea))

    async def test_despliegue_borrado(self):
        await self.aula(); d = await self.desplegar(self.doc); i = await self.empieza(ambito=dict(tipo="despliegue", valor=d))
        await self.ped(self.doc, "POST", f"despliegues/{d}/restaurar"); await self.ped(self.doc, "DELETE", f"despliegues/{d}")
        for e in self.de(d): self.assertEqual(self.puesto(i, e["id"])["fase"], "dentro"); self.assertIn("examen", (await self.ped(self.doc, "POST", f"escritorios/{e['id']}/restaurar"))[1]["error"])

    async def test_datos_malos(self):
        await self.aula()
        for x in (dict(titulo=""), dict(titulo=3), dict(minutos=0), dict(minutos=True), dict(minutos=99999), dict(permite={}), dict(permite={**NADA, "red": "x"}), dict(permite={**NADA, "red": []}), dict(permite={**NADA, "usb": 1}), dict(permite={**NADA, "rdp": True}),
                  dict(al_acabar="x"), dict(al_acabar=[]), dict(plantilla=[]), dict(plantilla="nada"), dict(empieza="ya"), dict(empieza=float(10)), dict(extra=[dict(persona=self.d, minutos=3)]), dict(extra=[dict(persona=self.a, minutos=-3)]), dict(extra={}), dict(extra=[1]),
                  dict(ambito=dict(tipo="grupo", valor="general/H")), dict(ambito=None), dict(detalle="x" * 1001)):
            s, r = await self.ped(self.doc, "POST", "examenes", self.datos(**x)); self.assertEqual(s, 400 if x != dict(extra={}) else 201, (x, r))
            if s == 201: await self.ok(self.doc, "POST", f"examenes/{r['id']}/anular")
        i = await self.empieza(permite=TODO); self.assertEqual(self.p.s.sin(self.ea).keys(), {"paradas", "cambios"})
        for a, d in (("tiempo", {}), ("tiempo", dict(minutos="5")), ("tiempo", dict(minutos=-5)), ("tiempo", dict(minutos=5, persona=self.d)), ("terminar", dict(persona="x")), ("otra", {})):
            self.assertIn((await self.ped(self.doc, "POST", f"examenes/{i}/{a}", d))[0], (400, 404), (a, d))

    async def test_solo_programa_y_no_permitido(self):
        await self.aula(("programa",)); self.assertIn("no se abre en el navegador", await self.no(self.doc, "POST", "examenes", self.datos())); await self.empieza(permite={**NADA, "programa": True})

    async def test_cuentas(self):
        await self.aula(); i = await self.empieza(empieza=time.time() + 3600)
        self.x.al_cambiar_grupo("general", "G", "Nuevo"); self.assertEqual(self.p.a.uno("SELECT valor FROM examenes")["valor"], "general/Nuevo")
        self.x.al_cambiar_grupo("general", "Nuevo", ""); self.assertEqual(self.p.a.todos("SELECT 1 FROM examenes"), [])
        await self.empieza(); await self.ok(self.ana, "GET", f"examenes/escritorio/{self.ea}"); await self.no(self.luis, "GET", f"examenes/escritorio/{self.ea}", cod=404)


for n in [n for n in dir(Base) if n.startswith("test_") and n not in vars(Examen)]:        # las de clase ya se pasan en su archivo
    setattr(Examen, n, None)
del Base

if __name__ == "__main__":
    unittest.main()
