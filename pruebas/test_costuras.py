"""Fallos encontrados al revisar la unión de las partes: pérdida de trabajo, permisos que sobreviven y abusos.
Uso: python -m unittest pruebas.test_costuras"""
import asyncio, pathlib, sqlite3, struct, tempfile, threading, time, unittest
from unittest import mock
from vdi import conmutador, servicio, spice, web
from vdi.almacen import Almacen, Problema
from vdi.partes import equipos, visores
from pruebas.test_clase import SALUDO, Clase as BaseClase, qemu
from pruebas.test_equipos import Equipos as BaseEquipos
from pruebas.test_personas import CLAVE, PROPIO, Personas as Base


class Datos(Base):
    """Nada de lo que alguien ha hecho se borra sin que lo haya pedido."""
    async def listo(self, persona, **x):
        i = await self.crear(persona, ram=1024, encender=False, **x)
        await self.hasta(i, "apagado")
        return i

    async def test_lo_anterior_se_da_por_usado(self):
        a = self.cuenta("ana"); i = await self.listo(a)
        self.p.a.db.execute("DROP INDEX IF EXISTS escritorios_tocado")
        self.p.a.db.execute("ALTER TABLE escritorios DROP COLUMN tocado")          # como viene de la versión que está instalada
        x = self.p.por_nombre["almacenaje"]
        self.p.a.ampliar(x.esquema, x.columnas)
        e = self.p.a.escritorio(i)
        self.assertEqual(e["tocado"], e["creado"])
        self.assertIsNotNone(x.conservar(e, "Antes de restaurar"))
        self.p.a.hacer("UPDATE escritorios SET tocado=NULL WHERE id=?", i)
        self.p.a.ampliar(x.esquema, x.columnas)                                     # solo la primera vez
        self.assertIsNone(self.p.a.escritorio(i)["tocado"])

    async def test_a_windows_se_le_da_tiempo_a_apagarse(self):
        a = self.cuenta("ana"); i = await self.crear(a, ram=1024, encender=True); await self.hasta(i, "listo"); s, u = self.p.s, self.p.a.escritorio(i)["uuid"]
        for so, minimo in (("win11", 240), ("", 45)):
            self.p.a.hacer("UPDATE escritorios SET so=? WHERE id=?", so, i); forzados = []
            with mock.patch.object(self.m, "apagar", lambda u: None), mock.patch.object(self.m, "forzar", forzados.append):
                s.marcar(i, "apagando")
                s.desde[i] = time.monotonic() - minimo + 5; await s.conciliar(); await asyncio.sleep(.05); self.assertEqual(forzados, [])
                s.desde[i] = time.monotonic() - minimo - 1; await s.conciliar(); await asyncio.sleep(.05); self.assertEqual(forzados, [u])

    async def test_disco_lleno_en_pausa_y_sigue(self):
        a = self.cuenta("ana"); i = await self.crear(a, ram=1024, encender=True); await self.hasta(i, "listo"); s = self.p.s; e = lambda: self.p.a.escritorio(i); u = e()["uuid"]
        self.m.quietas.add(u); self.m.libre = 10**8; await s.conciliar(); self.assertEqual((e()["estado"], e()["aviso"]), ("listo", servicio.CONGELADO)); self.assertIn(u, self.m.quietas)
        with mock.patch.object(self.m, "apagar", lambda u: None):       # en pausa no se fuerza por tardar en apagarse
            s.marcar(i, "apagando"); s.desde[i] = time.monotonic() - 999; await s.conciliar(); await s.conciliar(); self.assertEqual(e()["estado"], "apagando"); self.assertIn(u, self.m.vivos)
        s.marcar(i, "listo"); self.m.libre = 10**11; await s.conciliar(); self.assertNotIn(u, self.m.quietas)
        await s.conciliar(); self.assertEqual((e()["estado"], e()["aviso"]), ("listo", ""))

    async def test_un_temporal_sobrevive_a_un_corte_de_luz(self):
        a = self.cuenta("ana")
        for caida in (True, False):
            i = await self.crear(a, ram=1024, encender=True, temporal=True); await self.hasta(i, "listo"); self.p.s.tras_caida = caida
            self.m.vivos.discard(self.p.a.escritorio(i)["uuid"]); await self.p.s.conciliar(); await asyncio.sleep(.3)
            self.assertEqual((self.p.a.escritorio(i) or {}).get("estado"), "papelera" if caida else None); self.assertFalse(self.p.s.tras_caida)

    async def test_un_temporal_que_se_cae_va_a_la_papelera(self):
        a = self.cuenta("ana"); self.p.s.tras_caida = False
        for final, queda in ((False, "papelera"), (True, None)):
            i = await self.crear(a, ram=1024, encender=True, temporal=True); await self.hasta(i, "listo"); u = self.p.a.escritorio(i)["uuid"]
            self.m.finales = {u: final}; self.m.vivos.discard(u); await self.p.s.conciliar(); await asyncio.sleep(.3)
            self.assertEqual((self.p.a.escritorio(i) or {}).get("estado"), queda)
        i = await self.crear(a, ram=1024, encender=True, temporal=True); await self.hasta(i, "listo"); u = self.p.a.escritorio(i)["uuid"]
        self.m.finales = {u: None}; self.m.vivos.discard(u); await self.p.s.conciliar(); await asyncio.sleep(.3)
        self.assertEqual(self.p.a.escritorio(i)["estado"], "apagado")          # aún no se sabe: espera al aviso
        await asyncio.sleep(2.2); self.assertEqual(self.p.a.escritorio(i)["estado"], "papelera")

    async def test_insiste_si_el_sistema_no_atiende_al_apagado(self):
        a = self.cuenta("ana"); i = await self.crear(a, ram=1024, encender=True)
        await self.hasta(i, "listo"); e, veces, reloj = self.p.a.escritorio(i), [], [100.0]

        def sordo(u):
            veces.append(reloj[0])
            if len(veces) == 3: self.m.vivos.discard(u)

        def pasa():
            reloj[0] += 1; return reloj[0]
        with mock.patch.object(self.m, "apagar", sordo), mock.patch("vdi.servicio.time", mock.Mock(monotonic=pasa, time=time.time)), mock.patch.object(self.p.s, "conciliar", mock.AsyncMock()):
            self.assertTrue(await self.p.s.parar(e, 60))
        self.assertEqual(len(veces), 3); self.assertTrue(all(10 <= y - x <= 14 for x, y in zip(veces, veces[1:])), veces)

    async def test_recoger_no_borra_lo_que_acaba_de_terminar(self):
        s, a = self.p.s, self.p.a
        self.m.nuevo("vdi-uno"); self.m.nuevo("vdi-dos")
        for v in ("vdi-uno", "vdi-dos"): a.hacer("INSERT INTO sobrantes VALUES(?)", v)
        s.en_obra.add("vdi-dos"); borra = self.m.borrar_disco

        def lento(v, ajeno=False):
            if v == "vdi-uno":                  # mientras se borra el primero termina la obra del segundo
                a.hacer("DELETE FROM sobrantes WHERE volumen='vdi-dos'"); s.en_obra.discard("vdi-dos")
            borra(v)
        with mock.patch.object(self.m, "borrar_disco", lento): await s.recoger()
        self.assertIn("vdi-dos", self.m.discos); self.assertNotIn("vdi-uno", self.m.discos)

    async def test_borrar_categoria_respeta_a_quien_se_fue(self):
        c = (await self.bien(self.admin, "categorias", dict(nombre="Otra")))["id"]
        a = self.cuenta("ana", categoria=c)
        i = (await self.bien(self.admin, "despliegues", dict(nombre="D", para=[dict(con="grupo", valor=c + "/G1")], piezas=[dict(nombre="PC", plantilla="debian13xfce", ram=1024, cpu=1, red="internet")])))["id"]
        self.assertEqual(self.p.a.uno("SELECT categoria FROM despliegues WHERE id=?", i)["categoria"], c)       # de quien lo recibe
        e = self.p.a.uno("SELECT id FROM escritorios WHERE dueno=?", a)["id"]; await self.hasta(e, "apagado")
        await self.bien(self.admin, f"personas/{a}", dict(categoria="general", grupo="G1"))
        await self.bien(self.admin, f"categorias/{c}/borrar", dict(confirma="Otra")); await self.sin_bajas()
        for _ in range(3): await self.p.por_nombre["clase"].tarea()
        x = self.p.a.escritorio(e)
        self.assertEqual((x["estado"], x["despliegue"]), ("apagado", None))

    async def test_plantilla_no_arrastra_lo_que_otro_tiro_antes(self):
        a, b = self.cuenta("ana"), self.cuenta("eva"); x = self.p.por_nombre["almacenaje"]
        self.m.nuevo("vdi-plantilla-tt.qcow2"); self.p.a.hacer("INSERT INTO plantillas(id,nombre,volumen,estado,creado) VALUES('tt','T','vdi-plantilla-tt.qcow2','lista',1)")
        i, j = [self.p.s.crear("E", q, "tt", 1024, 1, "internet")["id"] for q in (a, b)]; await self.hasta(i, "apagado"); await self.hasta(j, "apagado")
        await self.ped(self.admin, "DELETE", f"escritorios/{i}"); await self.hasta(i, "papelera")
        await self.bien(self.admin, "plantillas/tt/borrar", dict(arrastrar=1)); await self.hasta(j, "papelera")
        self.p.a.hacer("UPDATE papelera SET caduca=0 WHERE tipo='plantilla'"); await x.barrer()
        self.assertEqual((self.p.a.escritorio(i)["estado"], self.p.a.escritorio(j)), ("papelera", None))
        self.assertTrue(self.p.a.uno("SELECT 1 FROM plantillas WHERE id='tt'"))

    async def test_plantilla_que_se_esta_recuperando_no_se_barre(self):
        self.p.a.hacer("INSERT INTO plantillas(id,nombre,volumen,estado,creado) VALUES('rec','R','vdi-plantilla-rec.qcow2','convertida',1)")
        x = self.p.por_nombre["almacenaje"]; self.p.s.en_obra.add("vdi-plantilla-rec.qcow2"); await x.barrer()
        self.assertTrue(self.p.a.uno("SELECT 1 FROM plantillas WHERE id='rec'"))
        self.p.s.en_obra.clear(); await x.barrer(); self.assertFalse(self.p.a.uno("SELECT 1 FROM plantillas WHERE id='rec'"))

    async def test_la_plantilla_de_fabrica_se_renueva_sola(self):
        a = self.cuenta("ana"); vieja = web.BASES_DE_ANTES[0]; i = await self.listo(a)
        self.m.nuevo(vieja); self.p.a.hacer("UPDATE plantillas SET volumen=? WHERE id='debian13xfce'", vieja); self.m.base[self.p.a.escritorio(i)["volumen"]] = vieja
        await self.cerrar(); await self.abrir()
        t = self.p.a.uno("SELECT volumen, version FROM plantillas WHERE id='debian13xfce'")
        self.assertEqual((t["volumen"], t["version"], self.p.a.escritorio(i)["version"]), (web.BASE, 2, 1))
        await self.p.s.recoger(); self.assertIn(vieja, self.m.discos)               # alguien la usa todavía
        self.m.base.clear(); await self.p.s.recoger(); self.assertNotIn(vieja, self.m.discos)

    async def test_sin_sitio_no_se_enciende_ni_se_crea(self):
        a = self.cuenta("ana"); i = await self.listo(a); x = self.p.por_nombre["almacenaje"]
        self.m.libre = 10**9; await x.tarea()
        self.assertIn("sin sitio", await self.mal(self.admin, f"escritorios/{i}/encender", 507))
        self.m.libre = 10**12; await x.tarea(); await self.bien(self.admin, f"escritorios/{i}/encender")

    async def test_tope_y_cuota_de_disco(self):
        a = self.cuenta("ana"); i = await self.listo(a)
        self.p.a.hacer("UPDATE escritorios SET creador=dueno WHERE id=?", i)
        self.assertIn("200", await self.mal(self.admin, f"equipos/{i}", 400, dict(disco2=201)))
        await self.bien(self.admin, "cuotas", dict(ambito="persona", clave=str(a), cuota=dict(disco=100)))
        self.assertIn("100 GB", await self.mal(self.admin, f"equipos/{i}", 409, dict(disco2=101)))
        await self.bien(self.admin, f"equipos/{i}", dict(disco2=60))
        await self.mal(self.admin, f"discos/{i}/ampliar", 409, dict(gib=50))
        await self.bien(self.admin, f"discos/{i}/ampliar", dict(gib=40))


class Permisos(Base):
    async def test_docente_no_se_queda_un_grupo_vacio(self):
        doc, d = await self.entra("doc", "docente", "")
        await self.bien(self.admin, "grupos", dict(nombre="2B"))
        pide = dict(grupo="2B", nombres=["Uno"], plantilla="debian13xfce", ram=1024, cpu=1, red="internet")
        await self.mal(doc, "clase", 403, pide)
        self.comparte("debian13xfce", ("todos", ""))
        await self.mal(doc, "clase", 403, {**pide, "grupo": "2b"})
        s, _ = await self.ped(doc, "POST", "clase", {**pide, "grupo": "Nuevo", "plantilla": "nada"}); self.assertGreaterEqual(s, 400)
        self.assertEqual(self.p.a.todos("SELECT * FROM docencia"), [])              # si no sale bien, tampoco se queda el grupo

    async def test_despliegue_en_otra_categoria(self):
        c = (await self.bien(self.admin, "categorias", dict(nombre="Otra")))["id"]
        ges, _ = await self.entra("ges", "gestor", ""); a = self.cuenta("ana", categoria=c); b = self.cuenta("eva")
        i = (await self.bien(self.admin, "despliegues", dict(nombre="D", para=[dict(con="persona", valor=str(a)), dict(con="persona", valor=str(b))],
                                                              piezas=[dict(nombre="PC", plantilla="debian13xfce", ram=1024, cpu=1, red="internet")])))["id"]
        s, _ = await self.ped(ges, "DELETE", f"despliegues/{i}"); self.assertEqual(s, 404)

    async def test_ver_como_acaba_con_el_cargo(self):
        a = self.cuenta("ana"); otra, o = await self.entra("jefa2", "admin", "")
        await self.bien(otra, f"personas/{a}/ver-como")
        await self.bien(self.admin, f"personas/{o}", dict(activa=False))
        await self.mal(otra, "estado", 401, metodo="GET")
        self.p.a.hacer("DELETE FROM suplencias")                                    # y sin la suplencia no se convierte en una sesión normal
        await self.mal(otra, "estado", 401, metodo="GET")

    async def test_cambiar_de_categoria_suelta_lo_que_llevaba(self):
        c = (await self.bien(self.admin, "categorias", dict(nombre="Otra")))["id"]
        doc, d = await self.entra("doc", "docente", ""); a = self.cuenta("ana")
        self.p.a.hacer("INSERT INTO docencia VALUES(?,'G1')", d)
        self.comparte("debian13xfce", ("todos", ""))
        i = (await self.bien(doc, "despliegues", dict(nombre="D", para=[dict(con="persona", valor=str(a))], piezas=[dict(nombre="PC", plantilla="debian13xfce", ram=1024, cpu=1, red="internet")])))["id"]
        await self.bien(self.admin, f"personas/{d}", dict(categoria=c))
        self.assertIsNone(self.p.a.uno("SELECT dueno FROM despliegues WHERE id=?", i)["dueno"])
        s, _ = await self.ped(doc, "DELETE", f"despliegues/{i}"); self.assertEqual(s, 404)

    async def test_directorio_caido_tambien_cuenta(self):
        c, x = await self.cliente(), self.p.por_nombre["acceso"]
        with mock.patch.object(x, "identificar", mock.AsyncMock(side_effect=Problema("El directorio no contesta.", 503))):
            s = [(await self.ped(c, "POST", "entrar", dict(usuario="nadie", clave=f"intento {n} largo")))[0] for n in range(7)]
        self.assertEqual((s[0], s[-1]), (503, 429))

    async def test_muchos_a_la_vez(self):
        c = await self.cliente()
        r = await asyncio.gather(*(self.ped(c, "POST", "entrar", dict(usuario="jefa", clave=f"intento {n} largo")) for n in range(30)))
        self.assertLess(sum(s == 401 for s, _ in r), 10); self.assertFalse(self.p.probando)

    async def test_clave_de_api_no_crea_quien_mande(self):
        ficha = (await self.bien(self.admin, "acceso/claves", dict(nombre="x", dias=30, permiso="todo", clave=CLAVE))).get("clave")
        self.assertTrue(ficha); c = await self.cliente(); cab = {"Authorization": "Bearer " + ficha}

        async def pide(ruta, d):
            r = await c.post("/api/" + ruta, json=d, headers=cab); return r.status
        self.assertEqual(await pide("personas", dict(usuario="otra", nombre="Otra", rol="admin", grupo="")), 403)
        a = self.cuenta("ana"); self.assertEqual(await pide(f"personas/{a}/clave", {}), 403)

    async def test_una_sola_captura_a_la_vez(self):
        a = self.cuenta("ana"); i = await self.crear(a, ram=1024); await self.hasta(i, "listo"); veces = []

        def lenta(u): veces.append(u); time.sleep(0.2); return b"jpg"
        self.p.fotos.clear()
        with mock.patch.object(self.m, "miniatura", lenta):
            await asyncio.gather(*(self.admin.get(f"/api/escritorios/{i}/miniatura") for _ in range(8)))
        self.assertEqual(len(veces), 1)


class Equipo(BaseEquipos):
    async def test_marcar_temporal_no_lo_borra(self):
        await self.configurar()
        i = await self.nuevo(plantilla="debian13xfce", encender=True); await self.hasta(i, "listo")
        await self.ped(self.admin, "POST", f"escritorios/{i}/apagar", {}); await self.hasta(i, "apagado")
        s, r = await self.ped(self.admin, "POST", f"equipos/{i}", dict(temporal=True)); self.assertLess(s, 300, r)
        for _ in range(3): await self.q.tarea(); await asyncio.sleep(0.02)
        self.assertEqual(self.p.a.escritorio(i)["estado"], "apagado")
        await self.ped(self.admin, "POST", f"escritorios/{i}/encender", {}); await self.hasta(i, "listo")
        await self.ped(self.admin, "POST", f"escritorios/{i}/apagar", {}); await self.desaparece(i)

    def test_disquete_con_cabecera_de_disco(self):
        self.assertIn("disco virtual", equipos.reconocer("disquete", b"QFI\xfb" + bytes(100), 1474560))


class Aula(BaseClase):
    async def preparar(self):
        self.p.por_nombre["visores"].puertos.update(programa=1, rdp=1)
        await self.configurar()
        doc, d = await self.docente("doc", "G"); ana, a = await self.alum("ana")
        i = await self.desplegar(doc); e = self.de(i, a)[0]
        f = (await self.ok(doc, "POST", f"visores/{e['id']}/enlace", dict(dias=1)))["ruta"].split("#")[1]
        libre = await self.cliente()
        return doc, d, a, e, f, lambda: self.ped(libre, "POST", "enlace/ver", dict(ficha=f)), libre

    async def test_el_enlace_no_sobrevive_a_quien_lo_creo(self):
        doc, d, a, e, f, ver, _ = await self.preparar(); self.assertEqual((await ver())[0], 200)
        self.p.a.hacer("UPDATE personas SET activa=0 WHERE id=?", d); self.assertEqual((await ver())[0], 404)
        self.p.a.hacer("UPDATE personas SET activa=1 WHERE id=?", d); self.assertEqual((await ver())[0], 200)
        self.p.a.hacer("DELETE FROM docencia WHERE persona=?", d); self.p.a.hacer("DELETE FROM codocentes"); self.p.a.hacer("UPDATE despliegues SET dueno=NULL")
        self.assertEqual((await ver())[0], 404)

    async def test_borrar_la_cuenta_y_heredar_quita_el_enlace(self):
        doc, d, a, e, f, ver, _ = await self.preparar(); _, l = await self.alum("luis")
        await self.ok(self.admin, "POST", f"escritorios/{e['id']}/apagar", {}); await self.hasta(e["id"], "apagado")
        await self.ok(self.admin, "POST", f"personas/{a}/borrar", dict(destino=l))
        for _ in range(200):
            await self.p.por_nombre["personas"].tarea()
            if self.p.a.escritorio(e["id"])["dueno"] == l: break
            await asyncio.sleep(0.01)
        x = self.p.a.escritorio(e["id"])
        self.assertEqual((x["dueno"], x["despliegue"], self.p.a.todos("SELECT 1 FROM enlaces")), (l, None, [])); self.assertEqual((await ver())[0], 404)

    async def test_se_ve_que_hay_alguien_con_el_enlace(self):
        doc, d, a, e, f, ver, libre = await self.preparar()
        w = await libre.ws_connect("/api/enlace/pantalla", headers=self.ORIGEN, protocols=("binary", "ficha." + f)); await w.send_bytes(SALUDO + qemu(30)); await self.calma()
        self.assertIn("Alguien con el enlace directo", [x["nombre"] for x in self.p.por_nombre["clase"].quien_mira(e["id"], a)])
        await w.close()

    async def test_un_mensaje_enorme_no_para_el_portal(self):
        doc, d, a, e, f, ver, libre = await self.preparar()
        w = await libre.ws_connect("/api/enlace/pantalla", headers=self.ORIGEN, protocols=("binary", "ficha." + f)); await w.send_bytes(SALUDO); await self.calma()
        peor, sigue = 0, True

        async def pulso():
            nonlocal peor
            while sigue:
                t = time.monotonic(); await asyncio.sleep(0); peor = max(peor, time.monotonic() - t)
        p = asyncio.create_task(pulso()); await w.send_bytes(qemu(30) * 150000); await asyncio.sleep(0.5); sigue = False; await p
        self.assertLess(peor, 0.25); await w.close()


class Sueltas(unittest.IsolatedAsyncioTestCase):
    async def test_al_quitar_el_mando_se_corta_el_usb(self):
        f, c = spice.Entradas(), mock.Mock(); f.usb.add(c); f.mandar(False); c.close.assert_called_once()

    def test_tramas_minimas_no_ocupan_el_conmutador(self):
        c = conmutador.Conmutador(0); self.addCleanup(c.s.close)
        c.poner({"redes": [{"id": 1, "falsear": False}], "tarjetas": [{"puerto": 5, "red": 1, "mac": "52:54:00:00:00:01", "mbps": 1000}]})
        t = c.tarjetas[5]; cero = t.cuando
        reloj = mock.Mock(monotonic=mock.Mock(side_effect=(cero + n / 100000 for n in range(conmutador.TRAMAS))))       # 100 000 tramas por segundo, vaya como vaya el equipo
        with mock.patch.object(c, "pasa", return_value=False) as p, mock.patch.object(conmutador, "time", reloj):
            for _ in range(conmutador.TRAMAS): c.tratar(b"\xff" * 6 + t.mac + b"\x08\0", 5)
        self.assertLess(p.call_count, conmutador.TRAMAS * 0.75); self.assertGreater(t.tiradas, 1000)

    async def test_lo_lento_no_deja_sin_hilos_al_portal(self):
        """Seis órdenes, cuatro tareas, tres copias y seis encendidos esperando a la vez: entrar no puede ponerse a la cola."""
        suelta = threading.Event(); self.addCleanup(suelta.set); web.con_hilos()
        lentas = [asyncio.create_task(asyncio.to_thread(suelta.wait, 20)) for _ in range(40)]; await asyncio.sleep(0.1)
        await asyncio.wait_for(asyncio.to_thread(lambda: None), 5); self.assertFalse(any(t.done() for t in lentas))
        suelta.set(); await asyncio.gather(*lentas)

    def test_base_de_datos_instalada(self):
        """La migración real: el esquema que está en marcha, con un escritorio."""
        with tempfile.TemporaryDirectory() as d:
            r = pathlib.Path(d) / "vdi.db"
            with sqlite3.connect(r) as db:
                db.executescript((pathlib.Path(__file__).parent / "esquema_primero.sql").read_text(encoding="utf8"))
            db.close(); a = Almacen(r)
            from vdi.partes import almacenaje
            a.ampliar("", {"escritorios": {"tocado": almacenaje.Modulo.columnas["escritorios"]["tocado"]}})
            self.assertEqual(a.escritorio("e1")["tocado"], 7.0); a.db.close()


for mia in (Aula, Equipo, Datos, Permisos):
    base = mia.__mro__[1]
    for n in [n for n in dir(base) if n.startswith("test_")]:
        setattr(mia, n, None)
del BaseClase, BaseEquipos, Base, base, mia

if __name__ == "__main__":
    unittest.main()
