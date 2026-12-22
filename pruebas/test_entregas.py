"""Entregar la máquina entera, con un motor simulado. Uso: python -m unittest pruebas.test_entregas"""
import asyncio, time, unittest
from vdi import web
from vdi.partes import entregas
from pruebas import test_almacenaje
from pruebas.test_almacenaje import DIA


class Entregas(test_almacenaje.Caso):
    async def abrir(self):
        await super().abrir()
        self.en, self.al = self.p.por_nombre["entregas"], self.mod
        self.en.t.copiar = lambda o, n: self.m.nuevo(n, dentro=self.m.dentro[o])
        self.p.por_nombre["equipos"].t.preparar_nvram = lambda e, n, de: None

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.ana, self.a = await self.alumno_listo("ana"); self.luis, self.l = await self.alumno_listo("luis")
        self.doc, self.d = await self.docente()

    async def pide(self, espera=201, c=None, **x):
        r = await self.va(c or self.doc, "POST", "entregas", {**dict(titulo="Servidor web", ambito=dict(tipo="grupo", valor="general/G"), limite=time.time() + 3600), **x}, espera)
        return r.get("id")

    async def con_disco(self, dueno, dentro=b"apuntes", **x):
        i, _ = await self.usado(dueno, dentro, **x)
        return i

    async def da(self, c, q, i, espera=202):
        r = await self.va(c, "POST", f"entregas/{q}/entregar", dict(escritorio=i), espera); await self.quieto(); return r

    def una(self, q, persona): return self.p.a.uno("SELECT * FROM maquinas_entregadas WHERE pedida=? AND persona=?", q, persona)
    async def fila(self, q, persona, c=None): return next(x for x in (await self.va(c or self.doc, "GET", f"entregas/{q}"))["personas"] if x["persona"] == persona)
    def vence(self, q): self.p.a.hacer("UPDATE maquinas_pedidas SET limite=? WHERE id=?", time.time() - 1, q)

    def coherente(self):
        a = self.p.a
        de = {x["v"] for t, c in (("escritorios", "volumen"), ("escritorios", "disco2"), ("plantillas", "volumen"), ("puntos", "volumen"), ("maquinas_entregadas", "disco"), ("maquinas_entregadas", "disco2"), ("maquinas_entregadas", "nvram"))
              for x in a.todos(f"SELECT {c} v FROM {t} WHERE {c} NOT IN('ninguno','')")}
        self.assertEqual({d for d in self.m.discos if not d.startswith("base-")} - de, set(), "sobran discos"); self.assertEqual(de - self.m.discos, set(), "faltan discos")
        self.assertEqual(self.sobra(), [])

    # Lo principal
    async def test_entregar_seguir_y_abrir(self):
        q = await self.pide(); i = await self.con_disco(self.a)
        await self.va(self.ana, "POST", f"escritorios/{i}/encender"); await self.hasta(i, "listo")
        await self.da(self.ana, q, i); await self.hasta(i, "listo")                 # vuelve a encenderse solo
        x = self.una(q, self.a); self.assertEqual((self.m.dentro[x["disco"]], x["numero"], self.m.base[x["disco"]]), (b"apuntes", 1, web.BASE))
        self.m.dentro[self.p.a.escritorio(i)["volumen"]] = b"cambiado"
        f = await self.fila(q, self.a); self.assertEqual((f["entrega"]["como"], f["entrega"]["bytes"] > 0, f["entrega"]["copia"]), ("a_tiempo", True, None))
        self.assertNotIn("disco", f["entrega"]); self.assertEqual((await self.fila(q, self.l))["entrega"], None)
        c = (await self.va(self.doc, "POST", f"entregas/maquinas/{x['id']}/abrir", {}, 202))["id"]; e = await self.hasta(c, "listo")
        self.assertEqual((self.m.dentro[e["volumen"]], e["red"], e["temporal"], e["dueno"]), (b"apuntes", "aislada", 1, self.d))
        self.assertEqual((await self.va(self.doc, "POST", f"entregas/maquinas/{x['id']}/abrir", {}, 202))["id"], c)        # no abre otra
        await self.va(self.doc, "POST", f"entregas/maquinas/{x['id']}/abrir", dict(red="internet"), 409)
        self.assertEqual(next(y for y in (await self.va(self.doc, "GET", "estado"))["escritorios"] if y["id"] == c)["entrega"], x["id"])
        self.m.dentro[e["volumen"]] = b"trasteado"
        await self.va(self.doc, "POST", f"escritorios/{c}/apagar"); await self.hasta(c, None); await self.quieto()
        self.assertEqual(self.m.dentro[x["disco"]], b"apuntes"); self.assertTrue((await self.va(self.doc, "POST", f"entregas/maquinas/{x['id']}/comprobar"))["igual"])
        self.coherente()

    async def test_se_conserva_la_ultima(self):
        q = await self.pide(); i = await self.con_disco(self.a); await self.da(self.ana, q, i); uno = self.una(q, self.a)
        self.m.dentro[self.p.a.escritorio(i)["volumen"]] = b"mejor"; await self.da(self.ana, q, i); dos = self.una(q, self.a)
        self.assertEqual((self.m.dentro[dos["disco"]], dos["numero"], uno["disco"] in self.m.discos, uno["huella"] == dos["huella"]), (b"mejor", 2, False, False))
        self.vence(q); await self.da(self.ana, q, i, 409)
        q2 = await self.pide(repetir=False); await self.da(self.ana, q2, i); await self.da(self.ana, q2, i, 409); self.coherente()

    async def test_tarde(self):
        no, si = await self.pide(), await self.pide(tardias=True); i = await self.con_disco(self.a)
        for q in (no, si): self.vence(q)
        self.assertIn("tardías", (await self.da(self.ana, no, i, 409))["error"]); await self.da(self.ana, si, i)
        self.assertEqual((await self.fila(si, self.a))["entrega"]["como"], "tarde"); self.assertIsNone(self.una(no, self.a))
        await self.da(self.ana, si, i, 409)         # una segunda, ya fuera de plazo, no pisa la que hay
        # Pedida a tiempo y copiada después: está a tiempo, y se ven las dos horas
        q = await self.pide(); self.m.lento = 0.3
        await self.va(self.ana, "POST", f"entregas/{q}/entregar", dict(escritorio=i), 202); limite = time.time() + 0.05; self.p.a.hacer("UPDATE maquinas_pedidas SET limite=? WHERE id=?", limite, q)
        await self.quieto(); self.m.lento = 0; f = (await self.fila(q, self.a))["entrega"]; self.assertEqual(f["como"], "a_tiempo"); self.assertLessEqual(f["solicitada"], limite)

    async def test_quien_no_pulso(self):
        no, q = await self.pide(), await self.pide(recoger=True)
        i, j = await self.con_disco(self.a, b"de ana"), await self.con_disco(self.l, b"de luis"); k = await self.con_disco((await self.alumno_listo("eva"))[1]); eva = self.p.a.escritorio(k)["dueno"]
        await self.con_disco(eva)                   # eva tiene dos: no se adivina
        await self.va(self.luis, "POST", f"escritorios/{j}/encender"); await self.hasta(j, "listo")
        for x in (no, q): self.vence(x)
        # Con el plazo vencido y antes de que el portal lo haya mirado, el escritorio parado ya no se puede encender para cambiarlo
        self.assertIn("Se está guardando", (await self.va(self.ana, "POST", f"escritorios/{i}/encender", {}, 409))["error"])
        await self.en.tarea(); await self.quieto(); await self.hasta(j, "listo")
        self.assertEqual([self.m.dentro[self.una(q, x)["disco"]] for x in (self.a, self.l)], [b"de ana", b"de luis"])
        limite = self.p.a.uno("SELECT limite FROM maquinas_pedidas WHERE id=?", q)["limite"]
        for x in (self.a, self.l):
            f = (await self.fila(q, x))["entrega"]; self.assertEqual((f["por"], f["como"], f["solicitada"]), ("limite", "al_acabar", limite)); self.assertGreater(f["congelada"], limite)
        f = await self.fila(q, eva); self.assertEqual(f["entrega"], None); self.assertIn("no eligió", f["aviso"])
        self.assertEqual([self.una(no, x) for x in (self.a, self.l, eva)], [None] * 3)          # sin pedirlo, no se recoge nada
        await self.va(self.ana, "POST", f"escritorios/{i}/encender"); self.assertIn("se ha guardado tu máquina", (await self.va(self.ana, "GET", "estado"))["mensajes"][0]["texto"])

    def test_como(self):
        x = dict(por="limite", viva=1, solicitada=1000, congelada=1000 + entregas.COLA + 1, corregida=0)
        self.assertEqual([entregas.como({**x, **y}, 1000) for y in ({}, dict(viva=0), dict(congelada=1100), dict(por="alumno"), dict(por="alumno", solicitada=1001), dict(por="alumno", solicitada=1001, corregida=1))],
                         ["tras_plazo", "al_acabar", "al_acabar", "a_tiempo", "tarde", "reabierta"])

    async def test_caidas(self):
        q = await self.pide(); i = await self.con_disco(self.a); self.m.lento = 0.3
        for n in range(3):
            await (self.va(self.ana, "POST", f"entregas/{q}/entregar", dict(escritorio=i), 202) if n == 0 else self.en.tarea())
            for _ in range(200):
                if any(f"-{i}-e" in d for d in self.m.discos): break        # con el número delante: uno que empiece por «e» también lleva «-e»
                await asyncio.sleep(0.01)
            medias = [d for d in self.m.discos if f"-{i}-e" in d]; self.assertTrue(medias); self.assertIsNone(self.una(q, self.a))
            await self.caida(); await self.quieto()
            self.assertIsNone(self.una(q, self.a)); self.assertFalse(set(medias) & self.m.discos); self.coherente(); self.assertEqual(self.dentro(i), b"apuntes")
            if n == 0:
                self.m.lento = 0; await self.en.tarea(); await self.quieto()        # la primera vez se repite sola y conserva la hora en que se pidió
                self.assertEqual(self.m.dentro[self.una(q, self.a)["disco"]], b"apuntes"); self.coherente()
                self.p.a.hacer("DELETE FROM maquinas_entregadas"); await self._sobrantes(i); self.m.lento = 0.3
                self.p.a.hacer("INSERT INTO maquinas_turno(pedida,persona,escritorio,por,solicitada,intentos) VALUES(?,?,?,'alumno',?,1)", q, self.a, i, time.time())
        t = self.p.a.uno("SELECT * FROM maquinas_turno"); self.assertIn("varias veces", t["aviso"]); self.m.lento = 0
        await self.va(self.admin, "POST", f"escritorios/{i}/encender")            # no se queda bloqueado para siempre

    async def _sobrantes(self, i):
        for d in [d for d in self.m.discos if f"-{i}-e" in d]: self.p.a.hacer("INSERT INTO sobrantes VALUES(?)", d)
        await self.p.s.recoger()

    async def test_falla_la_copia(self):
        q = await self.pide(); i = await self.con_disco(self.a); await self.va(self.ana, "POST", f"escritorios/{i}/encender"); await self.hasta(i, "listo")
        self.m.fallar = "capa"; await self.da(self.ana, q, i); self.m.fallar = None; await self.hasta(i, "listo")
        f = await self.fila(q, self.a); self.assertEqual(f["entrega"], None); self.assertIn("No se ha podido", f["aviso"]); self.assertNotIn("ruta", f["aviso"]); self.coherente()
        self.m.libre = 10**9; self.assertIn("sitio", (await self.da(self.ana, q, i, 507))["error"]); self.assertFalse((await self.va(self.doc, "POST", "entregas", dict(titulo="x", ambito=dict(tipo="grupo", valor="general/G")), 201))["cabe"]); self.m.libre = 10**11
        await self.da(self.ana, q, i); self.assertEqual((await self.fila(q, self.a))["aviso"], ""); self.coherente()

    # Lo que sobrevive
    async def test_sobrevive_a_todo(self):
        t = await self.plantilla(self.doc); self.p.a.hacer("INSERT OR IGNORE INTO compartido VALUES('plantilla',?,'rol','docente')", t)
        i = await self.con_disco(self.a, b"suyo", plantilla=t); q = await self.pide(); await self.da(self.ana, q, i); x = self.una(q, self.a); base = self.m.base[x["disco"]]
        self.p.a.ajustar("papelera", dict(horas=0))
        await self.va(self.admin, "DELETE", f"escritorios/{i}"); await self.hasta(i, None)
        await self.va(self.doc, "DELETE", f"plantillas/{t}"); await self.quieto(); await self.al.tarea(); self.assertIsNone(self.p.a.uno("SELECT 1 FROM plantillas WHERE id=?", t))
        self.assertIn(base, self.m.discos)          # la plantilla ya no existe, pero su disco sigue mientras haga falta
        await self.va(self.admin, "DELETE", f"personas/{self.a}"); self.assertIsNone(self.p.a.uno("SELECT 1 FROM personas WHERE id=?", self.a))
        f = await self.fila(q, self.a); self.assertEqual((f["nombre"], f["sigue"], f["entrega"]["plantilla"]), ("Ana", False, "Con GIMP"))
        self.assertTrue([1 for y in self.p.a.todos("SELECT que FROM registro") if "Se conservan 1 máquinas" in y["que"]])
        c = (await self.va(self.doc, "POST", f"entregas/maquinas/{x['id']}/abrir", {}, 202))["id"]; e = await self.hasta(c, "listo"); self.assertEqual((self.m.dentro[e["volumen"]], self.m.base[e["volumen"]]), (b"suyo", base))
        await self.va(self.doc, "POST", f"escritorios/{c}/apagar"); await self.hasta(c, None); await self.quieto()
        await self.va(self.doc, "DELETE", f"entregas/{q}", {}, 409); await self.va(self.doc, "DELETE", f"entregas/{q}?maquinas=1"); await self.al.tarea()
        self.assertNotIn(x["disco"], self.m.discos); self.assertNotIn(base, self.m.discos)      # y se va con la última que la usaba

    async def test_dos_discos_y_uefi(self):
        i = await self.con_disco(self.a); e = self.p.a.escritorio(i); d2, nv = f"vdi-{i}-d2.qcow2", f"vdi-{i}-vars.fd"
        for n, dentro in ((d2, b"datos"), (nv, b"efi")): self.m.nuevo(n, dentro=dentro)
        self.p.a.hacer("UPDATE escritorios SET disco2=?, disco2_gb=5, nvram=?, firmware='uefi', tpm=1 WHERE id=?", d2, nv, i)
        self.p.a.hacer("UPDATE escritorios SET so='' WHERE id=?", i)
        q = await self.pide(); await self.da(self.ana, q, i); x = self.una(q, self.a); self.assertEqual([self.m.dentro[x[k]] for k in entregas.DISCOS], [b"apuntes", b"datos", b"efi"])
        self.m.disco_vacio = lambda n, g: self.assertIn(n, self.m.discos)
        c = await self.en.abrir_copia(x["id"], self.p.a.uno("SELECT * FROM personas WHERE id=?", self.d)); y = await self.hasta(c["id"], "listo")
        self.assertEqual([self.m.dentro[y[k]] for k in ("volumen", "disco2", "nvram")], [b"apuntes", b"datos", b"efi"]); self.assertNotEqual(y["uuid"], e["uuid"]); self.assertEqual((y["firmware"], y["tpm"]), ("uefi", 1))
        f = (await self.fila(q, self.a))["entrega"]; self.assertTrue(f["tpm"]); self.assertEqual([h["que"] for h in f["huellas"]], ["disco", "segundo disco", "arranque UEFI"])
        self.m.dentro[x["nvram"]] = b"tocado"; self.assertFalse((await self.va(self.doc, "POST", f"entregas/maquinas/{x['id']}/comprobar"))["igual"])

    async def test_caduca_con_aviso(self):
        q = await self.pide(); i = await self.con_disco(self.a); await self.da(self.ana, q, i); x = self.una(q, self.a)
        pon = lambda **y: [self.p.a.hacer(f"UPDATE {'maquinas_pedidas' if k in ('limite', 'conservar') else 'maquinas_entregadas'} SET {k}=?", v) for k, v in y.items()]
        viejo = time.time() - 200 * DIA; pon(congelada=viejo, limite=viejo); await self.en._caducar()
        x = self.una(q, self.a); self.assertTrue(x["avisada"]); self.assertIn(x["disco"], self.m.discos)        # aunque se le haya pasado de largo, primero avisa
        self.assertAlmostEqual((await self.va(self.doc, "GET", "estado"))["entregas"][0]["se_borra"], time.time() + entregas.AVISO, delta=5)
        await self.va(self.doc, "POST", f"entregas/{q}/editar", dict(conservar=True)); await self.en._caducar(); self.assertIsNone(self.una(q, self.a)["avisada"])
        pon(conservar=viejo); await self.en._caducar(); pon(avisada=time.time() - entregas.AVISO - 1); await self.en._caducar()
        self.assertNotIn(x["disco"], self.m.discos); f = (await self.fila(q, self.a))["entrega"]; self.assertTrue(f["borrada"]); self.assertEqual(f["huella"], x["huella"])
        await self.va(self.doc, "POST", f"entregas/maquinas/{x['id']}/abrir", {}, 409); await self.va(self.ana, "GET", f"entregas/maquinas/{x['id']}"); self.coherente()
        for mal in (3, "9", True, 9999): await self.va(self.admin, "POST", "entregas/ajustes", dict(dias=mal), 400)
        await self.va(self.admin, "POST", "entregas/ajustes", dict(dias=30)); await self.va(self.doc, "POST", "entregas/ajustes", dict(dias=30), 403)

    # Permisos
    async def test_quien_puede_que(self):
        q = await self.pide(); i, j = await self.con_disco(self.a), await self.con_disco(self.l); await self.da(self.ana, q, i); x = self.una(q, self.a)["id"]
        otro, _ = await self.docente("otro", ("H",)); fuera, _ = await self.entra("fuera", "alumno", "H"); bis, _ = await self.docente("bis")
        await self.da(self.luis, q, i, 404); await self.da(fuera, q, i, 404); await self.da(self.ana, "0" * 12, i, 404)
        for c in (self.luis, fuera, otro): await self.va(c, "GET", f"entregas/maquinas/{x}", {}, 404)
        for c, s in ((self.luis, 403), (self.ana, 403), (otro, 404)):
            for m, r in (("GET", f"entregas/{q}"), ("DELETE", f"entregas/{q}?maquinas=1"), ("POST", f"entregas/{q}/editar"), ("POST", f"entregas/maquinas/{x}/abrir"), ("POST", f"entregas/maquinas/{x}/devolver"),
                         ("POST", f"entregas/maquinas/{x}/comprobar"), ("DELETE", f"entregas/maquinas/{x}")): await self.va(c, m, r, {}, s)
        self.assertEqual([len((await self.va(c, "GET", "estado"))["entregas"]) for c in (self.ana, self.luis, fuera, otro, self.doc, bis)], [1, 1, 0, 0, 1, 1])
        self.assertIsNone((await self.va(self.luis, "GET", "estado"))["entregas"][0]["entrega"])
        c = (await self.va(self.doc, "POST", f"entregas/maquinas/{x}/abrir", {}, 202))["id"]; await self.hasta(c, "listo")
        for z in (self.ana, bis): await self.va(z, "POST", f"escritorios/{c}/apagar", {}, 404)
        self.assertNotIn(c, {e["id"] for z in (self.ana, self.luis) for e in (await self.va(z, "GET", "estado"))["escritorios"]})
        for mal in (dict(titulo=""), dict(limite=5), dict(limite="x"), dict(limite=True), dict(tardias=1), dict(ambito=None), dict(ambito=dict(tipo="grupo", valor="general/H")), dict(ambito=dict(tipo="grupo", valor="general/")), dict(limite=None, tardias=True), dict(limite=None, recoger=True)):
            await self.pide(400, **mal)
        await self.va(self.doc, "POST", f"entregas/maquinas/{x}/abrir", dict(red=["x"]), 400)

    async def test_devolver_y_reabrir(self):
        q = await self.pide(repetir=False); i = await self.con_disco(self.a); await self.da(self.ana, q, i); self.vence(q); x = self.una(q, self.a)["id"]
        await self.va(self.doc, "POST", f"entregas/maquinas/{x}/devolver", {}, 400); await self.va(self.doc, "POST", f"entregas/maquinas/{x}/devolver", dict(comentario="Falta <b>el DNS</b>")); await self.da(self.ana, q, i, 409)
        await self.va(self.doc, "POST", f"entregas/maquinas/{x}/devolver", dict(comentario="Falta el DNS", reabrir=True)); y = (await self.va(self.ana, "GET", "estado"))
        self.assertEqual((y["entregas"][0]["pega"], y["entregas"][0]["entrega"]["comentario"]), ("", "Falta el DNS")); self.assertIn("Puedes volver a entregar", y["mensajes"][0]["texto"])
        await self.da(self.ana, q, i); f = (await self.fila(q, self.a))["entrega"]; self.assertEqual((f["como"], f["numero"], f["reabierta"], f["comentario"]), ("reabierta", 2, False, "Falta el DNS")); await self.da(self.ana, q, i, 409); self.coherente()

    async def test_despliegue(self):
        d = (await self.va(self.doc, "POST", "despliegues", dict(nombre="Redes", para=[dict(con="grupo", valor="general/G")], piezas=[dict(nombre="PC", plantilla="debian13xfce", ram=1024, cpu=1, red="internet")]), 201))["id"]
        for _ in range(200):
            l = self.p.a.todos("SELECT * FROM escritorios WHERE despliegue=?", d)
            if len(l) == 2 and all(e["estado"] == "apagado" for e in l): break
            await asyncio.sleep(0.01)
        q = await self.pide(ambito=dict(tipo="despliegue", valor=d)); suyo = next(e["id"] for e in l if e["dueno"] == self.a); suelto = await self.con_disco(self.a)
        self.assertEqual([e["id"] for e in (await self.va(self.ana, "GET", "estado"))["entregas"][0]["escritorios"]], [suyo])
        await self.da(self.ana, q, suelto, 404); await self.da(self.ana, q, suyo); self.assertEqual(self.una(q, self.a)["escritorio"], suyo)

    async def test_cuenta_en_almacenamiento_y_copias(self):
        q = await self.pide(); i = await self.con_disco(self.a); await self.da(self.ana, q, i); x = self.una(q, self.a)
        r = await self.va(self.doc, "GET", "almacenaje"); self.assertEqual([(e["nombre"], e["sub"]) for e in r["entregas"]], [("Ana", "Servidor web")]); self.assertGreater(r["entregas"][0]["ocupado"], 0)
        self.assertEqual(await self.va(self.admin, "GET", "almacenaje/huerfanos"), [])
        from vdi.copias import apuntados
        self.assertIn(x["disco"], apuntados(self.p.a.db, "vdi"))

    async def test_otra_parte_se_entera(self):
        vistas = []; self.p.por_nombre["recursos"].al_entregar = vistas.append
        q = await self.pide(); i = await self.con_disco(self.a); await self.da(self.ana, q, i); self.assertEqual((vistas[0]["persona"], vistas[0]["huella"]), (self.a, self.una(q, self.a)["huella"]))


for n in dir(test_almacenaje.Caso):         # de ahí interesan los ayudantes, no repetir sus pruebas
    if n.startswith("test_"): setattr(Entregas, n, None)

if __name__ == "__main__":
    unittest.main()
