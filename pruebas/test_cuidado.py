"""Avisos, comprobación diaria, copias en otro equipo, versión y servidores que se levantan solos. Motor simulado. Uso: python -m unittest pruebas.test_cuidado"""
import asyncio, datetime, hashlib, io, json, pathlib, shutil, socket, sqlite3, tempfile, time, unittest
from unittest import mock
from PIL import Image
from vdi import autocomprobacion, copias, plazos, sitios, version, web
from vdi.almacen import Almacen, NoArranca, Problema
from vdi.partes import cuidado
from pruebas import servicios
from pruebas.test_portal import Caso as Base

GIB, HUELLA = 2**30, (3, "8ee5d89e861fab51")        # (ESQUEMA, huella de tablas y columnas)


def pantallazo(liso=False):
    i, b = Image.new("RGB", (64, 48), (20, 20, 20)), io.BytesIO()
    if not liso: i.paste((220, 220, 220), (10, 10, 40, 30))
    i.save(b, "JPEG"); return b.getvalue()


class Caso(Base):
    async def asyncSetUp(self):
        memoria = mock.patch.object(sitios, "MEMORIA", set()); memoria.start(); self.addCleanup(memoria.stop)       # /tmp puede estar en memoria
        await super().asyncSetUp(); await self.configurar()

    async def abrir(self):
        await super().abrir()
        self.c = self.p.por_nombre["cuidado"]; self.v, self.a = self.c.vigia, self.p.a
        self.copias = self.p.por_nombre["almacenaje"].copias
        self.c.prueba.PASO = 0.01
        # Lo que dependa del equipo donde se prueba no cuenta aquí.
        self.p.por_nombre["recursos"].servidor.problemas = lambda x, disco, ya=False: {}
        self.discos = mock.patch("vdi.vigia.shutil.disk_usage", lambda p: shutil._ntuple_diskusage(10**12, 0, 10**11)); self.discos.start(); self.addCleanup(self.discos.stop)
        self.a.ajustar("copias", {"activa": True, "desde": time.time()}); self.v.copias_sitio = mock.patch.object(self.copias, "sitio", lambda: {"donde": "red"}); self.v.copias_sitio.start()

    async def bien(self, c, metodo, ruta, cuerpo=None, estado=200):
        s, d = await self.ped(c, metodo, ruta, cuerpo if cuerpo is not None else {}); self.assertEqual(s, estado, (ruta, d)); return d

    async def correo(self, **x):
        self.smtp = await servicios.Smtp(**x).abrir(); self.addAsyncCleanup(self.smtp.cerrar)
        self.a.ajustar("correo", {"servidor": "127.0.0.1", "puerto": self.smtp.puerto, "cifrado": "no", "usuario": "", "remitente": "portal@centro.test", "ca": ""})
        self.a.hacer("UPDATE personas SET correo='jefa@centro.test' WHERE id=1")

    def claves(self, ahora=None): return [x["clave"] for x in self.v.vigentes(ahora)]


class Avisos(Caso):
    async def test_uno_al_empezar_y_uno_al_arreglarse(self):
        await self.correo(); t = 1_800_000_000 - 1_800_000_000 % 86400 + 11 * 3600
        await self.v.pasar(t); self.assertEqual((self.claves(t), self.smtp.cartas), ([], []))
        self.m.libre = 3 * GIB
        for n in range(4): await self.v.pasar(t + 60 * n)
        self.assertEqual(self.claves(t + 200), ["disco_lleno"]); self.assertEqual(len(self.smtp.cartas), 1); x = self.smtp.cartas[0]
        self.assertEqual(x["para"], ["jefa@centro.test"]); self.assertIn("quedan 3 GB", x["texto"]); self.assertIn("casi lleno", x["asunto"])
        self.m.libre = 7 * GIB; await self.v.pasar(t + 300); self.assertEqual(self.claves(t + 300), ["disco_lleno"], "justo en el límite no se da por arreglado")
        self.m.libre = 10**11
        await self.v.pasar(t + 360); self.assertEqual(self.claves(t + 360), []); await self.v.pasar(t + 420); self.assertEqual(len(self.smtp.cartas), 1)
        self.m.libre = 3 * GIB; await self.v.pasar(t + 480); self.m.libre = 10**11; await self.v.pasar(t + 540)        # va y viene: ni un correo
        await self.v.pasar(t + 1000); self.assertEqual(len(self.smtp.cartas), 1)
        await self.v.pasar(t + 1200); self.assertEqual(len(self.smtp.cartas), 2); self.assertIn("Resuelto", self.smtp.cartas[1]["asunto"])
        self.m.libre = 3 * GIB; await self.v.pasar(t + 2000); await self.v.pasar(t + 9000); self.assertEqual(len(self.smtp.cartas), 2, "el mismo problema, una vez al día")
        self.assertEqual(self.claves(t + 9000), ["disco_lleno"])

    async def test_resumen_diario(self):
        await self.correo(); self.a.hacer("INSERT INTO problemas VALUES('disco_lleno','mal','El disco está casi lleno.','Libera.',0,1,?,NULL,?)", 1000.0, 1000.0)
        self.m.libre = 3 * GIB; hoy = datetime.datetime(2026, 10, 19, 7, 30).timestamp()
        await self.v.pasar(hoy); self.assertEqual(self.smtp.cartas, [], "antes de las ocho, no")
        for n in range(1, 20): await self.v.pasar(hoy + n * 1800)
        self.assertEqual(len(self.smtp.cartas), 1); self.assertIn("Sigue sin arreglar", self.smtp.cartas[0]["texto"])
        await self.v.pasar(hoy + 86400 + 3600); self.assertEqual(len(self.smtp.cartas), 2)

    async def test_correo_caido(self):
        await self.correo(); await self.smtp.cerrar(); self.m.libre = 3 * GIB; t = time.time()
        with mock.patch.object(self.p.por_nombre["acceso"], "enviar", mock.AsyncMock(side_effect=Problema("El servidor de correo no responde.", 502))) as e:
            for n in range(30): await self.v.pasar(t + 60 * n)
            self.assertEqual(e.await_count, 2, "reintenta cada vez más despacio")
        self.assertIn("no responde", (await self.bien(self.admin, "GET", "cuidado"))["correo"]["fallo"])
        with mock.patch.object(self.p.por_nombre["acceso"], "enviar", mock.AsyncMock()) as e:
            await self.v.pasar(t + 20000); e.assert_awaited_once()
        self.assertIsNone((await self.bien(self.admin, "GET", "cuidado"))["correo"]["fallo"])

    async def test_sin_datos_de_nadie(self):
        await self.correo(); _, ana = await self.alumno_listo("anabel"); i = await self.crear(ana, nombre="Practica secreta", encender=False); await self.hasta(i, "apagado")
        self.a.ajustar("direccion", "https://portal.centro.test")
        self.a.marcar(i, "error", "Fallo de Anabel"); self.a.ajustar("copias_ultima", {"cuando": time.time(), "ok": False, "texto": "No se ha leído el disco de Anabel"}); t = time.time()
        await self.v.pasar(t); self.assertEqual(self.claves(t), ["copia_fallo"]); await self.v.pasar(t + 301); self.assertEqual(self.claves(t + 301), ["copia_fallo", "error"])
        todo = json.dumps(self.smtp.cartas, ensure_ascii=False).lower(); self.assertEqual(len(self.smtp.cartas), 2)
        for x in ("anabel", "secreta", i): self.assertNotIn(x, todo)
        self.assertIn("1 escritorio con un error", todo); self.assertIn("https://portal.centro.test/#servidor", todo)

    async def test_todos_los_motivos(self):
        i = await self.crear(1, encender=False); await self.hasta(i, "apagado")
        self.a.marcar(i, "listo", web.Servicio.__init__.__globals__["CONGELADO"]); self.p.tls = mock.Mock(hsts=False); self.p.tls.ficha.return_value = {"caduca": time.time() + 5.5 * 86400}
        self.a.ajustar("copias", {"activa": True, "desde": 1}); self.c.prueba.apuntar("mal", "Un escritorio no da imagen.", 3, "El portal")
        with mock.patch.object(self.m, "en_marcha", side_effect=RuntimeError("x")), mock.patch.object(self.copias, "carpeta", side_effect=Problema("no", 409)), mock.patch("vdi.vigia.shutil.disk_usage", lambda p: shutil._ntuple_diskusage(10**12, 0, GIB)):
            self.a.ajustar("copias", {"activa": True, "desde": 1, "carpeta": "/mnt/nas"}); x = self.v.mirar()
        self.assertEqual(set(x), {"pausa", "certificado", "copia_falta", "copia_carpeta", "comprobacion", "libvirt", "datos"}); self.assertIn("5 días", x["certificado"][1])
        self.assertTrue(all(v[4] for v in x.values()), "todos van por correo"); self.p.tls = None
        self.a.ajustar("copias", {}); self.assertEqual(self.v.mirar()["copia_nunca"][0], "ojo"); self.a.ajustar("copias", {"activa": True, "desde": time.time()})
        self.v.hora_lentas = 0
        with mock.patch.object(self.copias, "sitio", lambda: {"donde": "mismo"}): x = self.v.mirar()["copia_sitio"]; self.assertEqual((x[0], x[4]), ("ojo", False))

    async def test_en_segundo_plano(self):
        self.m.libre = 3 * GIB; await self.c.tarea(); self.assertEqual(self.claves(), ["disco_lleno"])      # sin que nadie abra «Servidor»
        self.assertEqual([x["clave"] for x in (await self.bien(self.admin, "GET", "estado"))["cuidado"]["problemas"]], ["disco_lleno"])

    async def test_quien_los_recibe(self):
        doc, _ = await self.alumno_listo("anabel")
        for m, r in (("GET", "cuidado"), ("GET", "version"), ("POST", "cuidado/avisos"), ("POST", "cuidado/avisos/probar"), ("POST", "cuidado/comprobar"), ("POST", "cuidado/comprobacion"), ("POST", "copias/mirar"), ("POST", "copias/orden"), ("GET", "copias/discos")):
            self.assertEqual((await self.ped(doc, m, r, {}))[0], 403, r)
        self.assertNotIn("cuidado", (await self.ped(doc, "GET", "estado"))[1])
        self.assertEqual((await self.ped(self.admin, "GET", "estado"))[1]["cuidado"]["sin_correo"], "servidor"); await self.bien(self.admin, "POST", "cuidado/avisos/probar", estado=409)
        await self.correo(); self.assertEqual(self.c.sin_correo(), ""); self.assertEqual(await self.bien(self.admin, "POST", "cuidado/avisos/probar"), {"enviados": 1, "de": 1}); self.assertEqual(len(self.smtp.cartas), 1)
        await self.bien(self.admin, "POST", "cuidado/avisos", {"persona": 1, "recibe": False}); self.assertEqual(self.c.sin_correo(), "nadie"); await self.bien(self.admin, "POST", "cuidado/avisos/probar", estado=409)
        for malo in ({}, {"persona": 2, "recibe": True}, {"persona": "1", "recibe": True}, {"persona": 1, "recibe": 1}): await self.bien(self.admin, "POST", "cuidado/avisos", malo, 400)
        await self.bien(self.admin, "POST", "cuidado/avisos", {"callado": True}); self.assertEqual(self.c.sin_correo(), "")


class Diaria(Caso):
    async def abrir(self):
        await super().abrir()
        def pantalla(u):
            a, b = socket.socketpair(); b.sendall(b"RFB 003.008\n"); b.close(); return a.detach()
        self.m.pantalla, self.m.miniatura = pantalla, lambda u, ancho=560: pantallazo()

    async def hacer(self):
        await self.bien(self.admin, "POST", "cuidado/comprobar", estado=202); await asyncio.wait_for(self.c.prueba.tarea, 10)
        return self.c.prueba.historial()[0]

    def limpio(self):
        self.assertEqual([d for d in self.m.discos if "prueba" in d], []); self.assertEqual(self.m.vivos, set()); self.assertEqual(self.a.todos("SELECT * FROM sobrantes"), [])
        self.assertIsNone(self.a.ajuste("comprobacion_marcha")); self.assertEqual((self.p.s.en_obra, self.p.s.prestada), (set(), 0))

    async def test_todo_bien(self):
        x = await self.hacer(); self.assertEqual((x["resultado"], x["quien"]), ("bien", "jefa")); self.limpio()
        self.assertEqual(self.a.todos("SELECT * FROM escritorios"), []); self.assertEqual((await self.bien(self.admin, "GET", "cuidado"))["historial"][0]["resultado"], "bien")

    async def test_cada_fallo(self):
        for que, cambio, dice in (("disco_desde", mock.Mock(side_effect=RuntimeError), "disco"), ("encender", mock.Mock(side_effect=RuntimeError), "no ha podido arrancar"), ("listo", lambda u: False, "no contesta"),
                                  ("miniatura", lambda u, ancho=560: pantallazo(True), "no da imagen"), ("miniatura", lambda u, ancho=560: None, "no da imagen")):
            self.c.prueba.PLAZO = 0.05
            with self.subTest(que), mock.patch.object(self.m, que, cambio), mock.patch.object(self.c.prueba, "hasta", self.pronto):
                x = await self.hacer(); self.assertEqual(x["resultado"], "mal"); self.assertIn(dice, x["texto"]); self.limpio()
        self.assertIn("comprobacion", self.v.mirar()); await self.hacer(); self.assertNotIn("comprobacion", self.v.mirar())

    async def pronto(self, f, u, plazo): return await autocomprobacion.Prueba.hasta(self.c.prueba, f, u, 0.05)

    async def test_un_tropiezo_no_cuenta(self):
        with mock.patch.object(self.m, "encender", mock.Mock(side_effect=[RuntimeError(), None])), mock.patch.object(self.m, "listo", lambda u: True): self.assertEqual((await self.hacer())["resultado"], "bien")

    async def test_no_se_borra(self):
        with mock.patch.object(self.m, "borrar_disco", mock.Mock(side_effect=RuntimeError)): x = await self.hacer()
        self.assertEqual(x["resultado"], "mal"); self.assertIn("borrar", x["texto"]); self.assertEqual(len(self.a.todos("SELECT * FROM sobrantes")), 1); await self.p.s.recoger()
        self.assertEqual([d for d in self.m.discos if "prueba" in d], [], "se recoge después")

    async def test_no_quita_sitio(self):
        with mock.patch("vdi.servicio.memoria_libre", lambda: 3072 + 3000): await self.bien(self.admin, "POST", "cuidado/comprobar", estado=409)
        self.p.s.ram_max = 1000; await self.bien(self.admin, "POST", "cuidado/comprobar", estado=409); self.p.s.ram_max = 6144
        self.m.prestos = False; await self.bien(self.admin, "POST", "cuidado/comprobar", estado=202)
        for _ in range(200):
            if self.m.vivos: break
            await asyncio.sleep(0.01)
        self.assertEqual(self.p.s.prestada, 1024); await self.bien(self.admin, "POST", "cuidado/comprobar", estado=409)
        # Justo lo que cabe sin la prueba: se enciende, y la prueba se retira.
        with mock.patch("vdi.servicio.memoria_libre", lambda: 3072 + 2048 - 1024): i = await self.crear(1, ram=2048); await asyncio.wait_for(self.c.prueba.tarea, 10); self.assertNotEqual(self.a.escritorio(i)["aviso"][:12], "No queda mem")
        x = self.c.prueba.historial()[0]; self.assertEqual(x["resultado"], "luego"); self.assertIn("hacía falta la memoria", x["texto"]); self.assertEqual(len(self.m.vivos), 1); self.assertEqual(self.p.s.prestada, 0)
        self.assertNotIn("comprobacion", self.v.mirar(), "aplazarla no es un fallo")

    async def test_a_su_hora(self):
        p, dia = self.c.prueba, datetime.datetime(2026, 10, 19); hechas = []
        with mock.patch.object(p, "empezar", hechas.append):
            self.assertFalse(p.a_su_hora(dia.replace(hour=12))); self.assertFalse(p.a_su_hora(dia.replace(hour=20)))        # recién instalado
            man = dia + datetime.timedelta(days=1); self.assertFalse(p.a_su_hora(man.replace(hour=6, minute=29)))
            self.p.s.mirando[1] = 1; self.assertFalse(p.a_su_hora(man.replace(hour=6, minute=30))); self.assertEqual(p.historial()[0]["resultado"], "luego"); self.p.s.mirando.clear()
            self.a.hacer("UPDATE comprobaciones SET cuando=?", man.replace(hour=6, minute=30).timestamp())
            self.assertFalse(p.a_su_hora(man.replace(hour=6, minute=35))); self.assertTrue(p.a_su_hora(man.replace(hour=6, minute=41))); self.assertEqual(hechas, ["El portal"])
            self.a.ajustar("comprobacion", {**p.ajustes(), "activa": False}); self.assertFalse(p.a_su_hora(man.replace(hour=8)))
        for malo in ({}, {"activa": 1, "hora": "06:30"}, {"activa": True, "hora": "25:00"}): await self.bien(self.admin, "POST", "cuidado/comprobacion", malo, 400)
        await self.bien(self.admin, "POST", "cuidado/comprobacion", {"activa": True, "hora": "05:15"}); self.assertEqual(p.ajustes()["hora"], "05:15")

    async def con_copia(self, *nombres):
        ids = [await self.crear(1, nombre=n) for n in nombres]
        for n, i in enumerate(ids): await self.hasta(i, "listo"); self.m.dentro[self.a.escritorio(i)["volumen"]] = b"apuntes" * (n + 1)
        for i in ids: await self.bien(self.admin, "POST", f"escritorios/{i}/apagar"); await self.hasta(i, "apagado")
        for u in list(self.m.uso): self.m.uso.pop(u)
        await self.bien(self.admin, "POST", "copias", estado=202); await self.copias.tarea; self.assertTrue(self.a.ajuste("copias_ultima")["ok"], self.a.ajuste("copias_ultima"))
        cambio = mock.patch.object(copias, "cambiar_base", lambda trozos, base: trozos); cambio.start(); self.addCleanup(cambio.stop); self.antes = set(self.m.discos)
        return ids

    async def probar_copia(self):
        await self.bien(self.admin, "POST", "cuidado/comprobar", {"copia": True}, 202); await asyncio.wait_for(self.c.prueba.tarea, 10)
        self.assertEqual(set(self.m.discos), self.antes); self.limpio(); self.assertEqual(list(self.p.datos.glob(".prueba-*")), []); return self.c.prueba.historial()[0]

    async def test_la_copia_sirve(self):
        a, b = await self.con_copia("Primero", "Segundo"); puestos, encender = [], self.m.encender
        def mirar(e): puestos.append((e["red"], self.m.dentro[e["volumen"]], e["ram"], any("-g0" in d for d in self.m.discos))); encender(e)
        with mock.patch.object(self.m, "encender", mirar):
            x = await self.probar_copia(); self.assertEqual((x["resultado"], x["que"]), ("bien", "copia"), x); self.assertNotIn("Primero", x["texto"]); await self.probar_copia(); await self.probar_copia()
        self.assertEqual(puestos, [("aislada", b"apuntes", 1024, True), ("aislada", b"apuntes" * 2, 1024, True), ("aislada", b"apuntes", 1024, True)], "cada vez uno, sin red y con su base sacada de la copia")
        self.assertEqual([self.a.escritorio(i)["estado"] for i in (a, b)], ["apagado"] * 2); self.assertNotIn("copia_prueba", self.v.mirar())

    async def test_la_copia_no_sirve(self):
        await self.con_copia("Primero", "Segundo"); n = mock.Mock(side_effect=[RuntimeError(), None])
        with mock.patch.object(self.m, "encender", n), mock.patch.object(self.m, "listo", lambda u: True): self.assertEqual((await self.probar_copia())["resultado"], "bien", "con el segundo se sale de dudas")
        with mock.patch.object(self.m, "listo", lambda u: False), mock.patch.object(self.c.prueba, "hasta", self.pronto): x = await self.probar_copia()
        self.assertEqual(x["resultado"], "mal"); self.assertIn("no contesta", x["texto"]); self.assertIn("copia_prueba", self.v.mirar()); self.assertNotIn("comprobacion", self.v.mirar())
        d = copias.todas(self.copias.carpeta())[0]
        for f in copias.manifiesto(d)["discos"]: (d / f["archivo"]).write_bytes((d / f["archivo"]).read_bytes()[:-9])
        self.assertIn("no se ha podido recuperar", (await self.probar_copia())["texto"]); (d / copias.manifiesto(d)["base"]["archivo"]).write_bytes(b"nada")
        x = await self.probar_copia(); self.assertEqual(x["resultado"], "mal"); self.assertIn("dañada", x["texto"]); (d / "manifiesto.json").write_text("{}"); self.assertEqual((await self.probar_copia())["resultado"], "mal")
        shutil.rmtree(d); x = await self.probar_copia(); self.assertEqual(x["resultado"], "luego"); self.assertIn("ninguna copia", x["texto"])

    async def test_la_copia_cuando_toca(self):
        p = self.c.prueba; self.assertFalse(p.toca_copia()); await self.con_copia("Primero"); self.assertTrue(p.toca_copia())
        p.empezar("El portal"); await asyncio.wait_for(p.tarea, 10); self.assertEqual({(x["que"], x["resultado"]) for x in p.historial()}, {("escritorio", "bien"), ("copia", "bien")}); self.assertFalse(p.toca_copia())
        p.empezar("El portal"); await asyncio.wait_for(p.tarea, 10); self.assertEqual([x["que"] for x in p.historial()].count("copia"), 1)
        for dias, como, toca in ((6, "bien", False), (7, "bien", True), (1, "mal", True)):
            self.a.hacer("UPDATE comprobaciones SET cuando=?, resultado=? WHERE que='copia'", time.time() - dias * 86400, como); self.assertEqual(p.toca_copia(), toca)
        await self.bien(self.admin, "POST", "cuidado/comprobacion", {"activa": True, "hora": "05:15", "copia": 1}, 400); await self.bien(self.admin, "POST", "cuidado/comprobacion", {"activa": True, "hora": "05:15", "copia": False})
        self.assertFalse(p.toca_copia()); await self.bien(self.admin, "POST", "cuidado/comprobacion", {"activa": True, "hora": "05:16"}); self.assertFalse(p.ajustes()["copia"])

    async def test_la_copia_cede_el_sitio(self):
        await self.con_copia("Primero"); subir = self.m.subir
        def lenta(*a): self.c.prueba.ceder = True; return subir(*a)
        with mock.patch.object(self.m, "subir", lenta): self.assertEqual((await self.probar_copia())["resultado"], "luego")

    async def test_caida_a_medias(self):
        self.m.prestos = False; await self.bien(self.admin, "POST", "cuidado/comprobar", estado=202)
        while not self.m.vivos: await asyncio.sleep(0.01)
        self.c.prueba.tarea.cancel = lambda: None; vivos = set(self.m.vivos)
        with mock.patch.object(autocomprobacion.Prueba, "quitar", mock.AsyncMock(return_value=False)), mock.patch.object(autocomprobacion.Prueba, "cerrar", mock.AsyncMock()):
            t = self.c.prueba.tarea; asyncio.Task.cancel(t); await asyncio.wait([t]); await self.cerrar()
        self.assertEqual(self.m.vivos, vivos); await self.abrir(); self.limpio()


class Servidores(Caso):
    async def test_se_levanta(self):
        i = await self.crear(1); e = await self.hasta(i, "listo"); self.a.hacer("UPDATE escritorios SET servidor=1 WHERE id=?", i)
        self.m.vivos.clear(); await self.hasta(i, "apagado"); await self.c.levantar(); self.assertEqual(self.a.escritorio(i)["estado"], "apagado", "aún no")
        with mock.patch.object(cuidado, "CAIDO", 0):
            await self.c.levantar(); await self.hasta(i, "listo"); self.assertIn("Vuelve a iniciar", self.a.uno("SELECT que FROM registro ORDER BY id DESC LIMIT 1")["que"])
            await self.bien(self.admin, "POST", f"escritorios/{i}/apagar"); await self.hasta(i, "apagado"); await self.c.levantar(); self.assertEqual(self.a.escritorio(i)["estado"], "apagado", "si se para a mano, se queda parado")
            await self.bien(self.admin, "POST", f"escritorios/{i}/encender"); await self.hasta(i, "listo")
            for _ in range(4): self.m.vivos.clear(); await self.hasta(i, "apagado"); await self.c.levantar(); await self.hasta(i, "listo")
            self.m.vivos.clear(); await self.hasta(i, "apagado"); await self.c.levantar(); self.assertIn("5 veces", self.a.escritorio(i)["aviso"]); self.assertEqual(self.c.caidos, {})

    async def test_los_demas_no(self):
        i = await self.crear(1); await self.hasta(i, "listo"); self.m.vivos.clear(); await self.hasta(i, "apagado"); self.assertEqual(self.c.caidos, {})


class Fuera(Caso):
    async def test_carpeta_desmontada(self):
        """La carpeta de un NAS sin montar es una carpeta vacía de este disco: ahí no se escribe."""
        nas = pathlib.Path(self.tmp.name) / "nas"; nas.mkdir(); aj = dict(activa=True, cada="dia", dia=0, hora="03:00", conservar=7, carpeta=str(nas))
        await self.bien(self.admin, "POST", "copias/ajustes", {**aj, "carpeta": str(nas / "no")}, 400); await self.bien(self.admin, "POST", "copias/ajustes", aj)
        await self.bien(self.admin, "POST", "copias", estado=202); await self.copias.tarea; self.assertEqual(len(copias.todas(nas)), 1)
        nas.rename(nas.with_name("nas-desmontado")); nas.mkdir()
        await self.bien(self.admin, "POST", "copias", estado=202); await self.copias.tarea; self.assertEqual(list(nas.iterdir()), []); self.assertIn("no está conectada", self.a.ajuste("copias_ultima")["texto"])
        await self.bien(self.admin, "POST", "copias/ajustes", {**aj, "hora": "04:00"}); self.assertEqual(list(nas.iterdir()), [], "cambiar la hora no da por buena la carpeta vacía")
        self.v.hora_lentas = 0; self.assertIn("copia_carpeta", self.v.mirar())
        (nas / copias.MARCA).write_text("Pupitre guarda aquí sus copias. Señal: " + "0" * 32); self.assertRaises(Problema, self.copias.carpeta)        # la señal de otra carpeta tampoco vale
        (nas / copias.MARCA).unlink(); nas.rmdir(); nas.with_name("nas-desmontado").rename(nas); self.assertEqual(self.copias.carpeta(), nas)
        self.a.ajustar("copias", {**self.copias.ajustes(), "red": True}); self.assertRaises(Problema, self.copias.carpeta)      # estaba en otro equipo y ahora no

    async def test_de_antes(self):
        nas = pathlib.Path(self.tmp.name) / "nas"; nas.mkdir(); (nas / copias.MARCA).write_text("Pupitre guarda aquí sus copias de seguridad.\n"); self.a.ajustar("copias", {"carpeta": str(nas), "activa": True}); self.assertEqual(self.copias.carpeta(), nas)

    async def test_mirar_y_ordenes(self):
        nas = pathlib.Path(self.tmp.name) / "nas"; nas.mkdir()
        x = await self.bien(self.admin, "POST", "copias/mirar", {"carpeta": str(nas)}); self.assertTrue(x["escribe"]); self.assertEqual(list(nas.iterdir()), []); self.assertNotIn("huella", x)
        for malo in ("", None, 3, "relativa", str(self.dir), "/no/existe", "/a\n"): await self.bien(self.admin, "POST", "copias/mirar", {"carpeta": malo}, 400)
        with mock.patch.object(sitios, "sitio", lambda *a: {"donde": "memoria", "huella": "", "equipo": ""}): await self.bien(self.admin, "POST", "copias/ajustes", dict(activa=True, cada="dia", dia=0, hora="03:00", conservar=7, carpeta=str(nas)), 400)
        x = await self.bien(self.admin, "POST", "copias/orden", {"tipo": "smb", "equipo": "nas.local", "compartida": "\\Copias del aula\\"}); self.assertIn("//nas.local/Copias\\040del\\040aula", x["pasos"][2]["orden"])
        for malo in ({}, {"tipo": "smb"}, {"tipo": "smb", "equipo": "nas; rm", "compartida": "a"}, {"tipo": "smb", "equipo": "nas", "compartida": "a'b"}, {"tipo": "nfs", "equipo": "nas", "compartida": "../a"}, {"tipo": "smb", "equipo": "nas", "compartida": "a,uid=0"},
                     {"tipo": "smb", "equipo": "nas", "compartida": "a\nb"}, {"tipo": "disco", "disco": "x"}, {"tipo": "smb", "equipo": ["a"], "compartida": "b"}): await self.bien(self.admin, "POST", "copias/orden", malo, 400)


class Sitios(unittest.TestCase):
    MONT = "1 0 8:3 / / rw - ext4 /dev/sda3 rw\n2 1 0:50 / /mnt/n\\040a rw - cifs //nas/copias rw\n3 1 0:51 / /mnt/x rw - autofs systemd-1 rw\n4 3 0:52 / /mnt/x rw - nfs4 nas:/v rw\n5 1 0:5 / /run rw - tmpfs tmpfs rw"

    def test_montaje(self):
        for ruta, tipo in (("/home/a", "ext4"), ("/mnt/n a/copias", "cifs"), ("/mnt/n", "ext4"), ("/mnt/x", "nfs4"), ("/run/a", "tmpfs")): self.assertEqual(sitios.montaje(ruta, self.MONT)[2], tipo, ruta)

    def test_sitio(self):
        with tempfile.TemporaryDirectory() as t:
            s = pathlib.Path(t).resolve()
            for d, n in (("sda/sda3", "8:3"), ("sdb/sdb1", "8:17"), ("virtual/dm-0", "253:0")): (s / "d" / d).mkdir(parents=True); (s / "d" / d / "dev").write_text(n + "\n")
            for d in ("sda/sda3", "sdb/sdb1"): (s / "d" / d / "partition").write_text("1")
            (s / "d/virtual/dm-0/slaves").mkdir(); (s / "d/virtual/dm-0/slaves/sda3").symlink_to(s / "d/sda/sda3"); (s / "dev/block").mkdir(parents=True)
            for d, n in (("sda/sda3", "8:3"), ("sdb/sdb1", "8:17"), ("virtual/dm-0", "253:0")): (s / "dev/block" / n).symlink_to(s / "d" / d)
            self.assertEqual([sitios.fisicos(n, s) for n in ("8:3", "8:17", "253:0", "0:9")], [{"sda"}, {"sdb"}, {"sda"}, set()])      # atraviesa particiones y LVM
            de = {"/vms": ("253:0", "/vms", "ext4", "/dev/dm-0"), "/a": ("8:3", "/a", "ext4", "/dev/sda3"), "/b": ("8:17", "/b", "xfs", "/dev/sdb1"), "/n": ("0:50", "/n", "cifs", "//nas/copias"), "/m": ("0:5", "/m", "tmpfs", "tmpfs"), "/z": ("0:9", "/z", "zfs", "pozo")}
            with mock.patch.object(sitios, "montaje", lambda r: de[str(r)]), mock.patch.object(sitios, "fisicos", lambda n: {"8:3": {"sda"}, "8:17": {"sdb"}, "253:0": {"sda"}}.get(n, set())), mock.patch.object(pathlib.Path, "resolve", lambda x: x):
                self.assertEqual([sitios.sitio(x, "/vms")["donde"] for x in ("/a", "/b", "/n", "/m", "/z")], ["mismo", "otro", "red", "memoria", "desconocido"]); self.assertEqual(sitios.sitio("/n", "/vms")["equipo"], "nas")

    def test_carpeta_colgada(self):
        p, suelta = plazos.Plazo("no contesta"), __import__("threading").Event()
        self.assertEqual(p(lambda: 7), 7); self.assertRaises(ZeroDivisionError, p, lambda: 1 / 0); self.assertRaises(Problema, p, suelta.wait, 0.05); preso = p.preso
        t = time.monotonic(); self.assertRaises(Problema, p, lambda: 1, 5); self.assertLess(time.monotonic() - t, 1); self.assertIs(p.preso, preso, "no gasta otro hilo")
        suelta.set(); preso.join(); self.assertEqual(p(lambda: 8), 8)


class Version(Caso):
    async def test_en_la_api(self):
        x = await self.bien(self.admin, "GET", "version"); self.assertEqual((x["version"], x["esquema"]), (version.VERSION, version.ESQUEMA)); self.assertNotIn("version", json.dumps((await self.ped(await self.cliente(), "GET", "yo"))[1]))

    async def test_estado_para_actualizar(self):
        for _ in range(200):
            x = json.loads((self.dir / ".estado.json").read_text()) if (self.dir / ".estado.json").exists() else {}
            if x.get("listo"): break
            await asyncio.sleep(0.05)
        self.assertEqual((x["version"], x["fallo"], x["pantallas"], x["trabajos"]), (version.VERSION, "", 0, 0)); await self.c.salud()

    async def test_dos_portales(self):
        with self.assertRaises(NoArranca) as e: web.montar(self.dir, self.m)
        self.assertIn("Ya hay otro portal", str(e.exception)); await self.cerrar(); await self.abrir()

    async def test_base_mas_nueva(self):
        r = pathlib.Path(self.tmp.name) / "nueva.db"
        with sqlite3.connect(r) as db: db.execute("CREATE TABLE futura(x)"); db.execute("PRAGMA user_version=99")
        db.close(); antes = r.read_bytes()
        with self.assertRaises(NoArranca) as e: Almacen(r)
        self.assertIn("más nueva", str(e.exception)); self.assertEqual((e.exception.codigo, r.read_bytes()), (78, antes))

    async def test_numero_de_esquema(self):
        """Si cambian las tablas, sube ESQUEMA en vdi/version.py y pon aquí la pareja nueva: una versión anterior no debe abrir esta base."""
        l = sorted(f"{t['name']}.{c['name']}" for t in self.a.todos("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'") for c in self.a.todos(f"PRAGMA table_info(\"{t['name']}\")"))
        self.assertEqual((version.ESQUEMA, hashlib.sha256("\n".join(l).encode()).hexdigest()[:16]), HUELLA, self._testMethodDoc)


for mia in (Avisos, Diaria, Servidores, Fuera, Version):
    for n in [n for n in dir(Base) if n.startswith("test_")]: setattr(mia, n, None)
for n in [n for n in dir(Base) if n.startswith("test_")]: setattr(Caso, n, None)
del Base, Caso, mia

if __name__ == "__main__":
    unittest.main()
