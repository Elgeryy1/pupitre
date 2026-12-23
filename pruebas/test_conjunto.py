"""Lo que solo puede fallar cuando las partes están juntas. Uso: python -m unittest pruebas.test_conjunto"""
import asyncio, collections, os, pathlib, re, unittest, unittest.mock
import aiohttp.web
from vdi import copias
from vdi.partes import visores
from pruebas.test_clase import PIDE, SALUDO, Clase as BaseClase, qemu
from pruebas.test_equipos import Equipos as BaseEquipos
from pruebas.test_personas import CLAVE, PROPIO, Personas as Base


class Estilos(unittest.TestCase):
    IGUALES = {"aparte", "cifras", "enlace"}        # dos partes la definen casi igual y ninguna estorba a la otra

    def test_cada_clase_es_de_una_parte(self):
        """Todas las hojas se cargan juntas: si dos partes dan estilo a la misma clase, una descoloca a la otra."""
        de = collections.defaultdict(set)
        for f in (pathlib.Path(__file__).parents[1] / "web/partes").glob("*.css"):
            t = re.sub(r"/\*.*?\*/|@media print\s*\{(?:[^{}]*\{[^{}]*\})*[^{}]*\}", "", f.read_text("utf-8"), flags=re.S)
            for selectores, _ in re.findall(r"([^{}@;]+)\{([^{}]*)\}", t):
                for c in re.findall(r"(?:^|,)\s*\.([\w-]+)\s*(?=,|$)", selectores):
                    de[c].add(f.name)
        self.assertGreater(len(de), 80)
        self.assertEqual({c: sorted(x) for c, x in de.items() if len(x) > 1 and c not in self.IGUALES}, {})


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
        ana, _ = await self.entra("ana", "alumno", "G1"); eva, e = await self.entra("eva", "alumno", "G1")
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
        k = await self.bien(self.admin, "acceso/claves", dict(nombre="k", dias=1, permiso="todo", clave=CLAVE))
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
        ana, a = await self.entra("ana", "alumno", "G1"); eva, e = await self.entra("eva", "alumno", "G1")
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
        doc, d = await self.entra("doc", "docente"); ana, a = await self.entra("ana", "alumno", "G1"); eva, e = await self.entra("eva", "alumno", "G1")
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


class ConEquipos(BaseEquipos):
    """Arranque UEFI, segundo disco, medios y temporales cuando además hay papelera, puntos, copias y despliegues."""
    bien = Base.bien

    async def win11(self, **x):
        i = await self.nuevo(medio=await self.medio(), so="win11", **x); self.ya_preparado(i)
        return self.p.a.escritorio(i)

    async def quieto(self):
        for _ in range(300):
            if not self.p.s.ocupados and not [t for t in self.p.s.tareas if not t.done()]: return
            await asyncio.sleep(0.01)
        self.fail("sigue ocupado")

    async def copia(self):
        c = self.p.por_nombre["almacenaje"].copias
        await self.bien(self.admin, "copias"); await c.tarea
        u = self.p.a.ajuste("copias_ultima")
        self.assertTrue(u["ok"], u)
        return copias.todas(c.carpeta())[0]

    async def test_copias_y_limpieza_conocen_todos_los_discos(self):
        await self.configurar()
        e = await self.win11(); i = e["id"]
        await self.bien(self.admin, f"equipos/{i}", dict(disco2=10))
        await self.bien(self.admin, f"escritorios/{i}/encender"); await self.hasta(i, "listo")
        await self.bien(self.admin, f"escritorios/{i}/apagar"); await self.hasta(i, "apagado")
        e = self.p.a.escritorio(i)
        self.assertTrue({e["nvram"], e["disco2"]} <= self.m.discos)
        self.assertEqual((await self.ped(self.admin, "GET", "almacenaje/huerfanos"))[1], [])
        self.m.dentro[self.p.a.uno("SELECT volumen FROM medios")["volumen"]] = b"iso"
        self.m.dentro[e["nvram"]], self.m.dentro[e["disco2"]] = b"uefi", b"datos"
        d = await self.copia(); m = copias.manifiesto(d)
        self.assertTrue({e["nvram"], e["disco2"], e["volumen"]} <= {x["volumen"] for x in m["discos"]})
        self.assertEqual(m["saltados"], [])
        await self.p.s.borrar_del_todo(i); await self.quieto(); await self.calma()
        self.assertFalse({e["nvram"], e["disco2"]} & self.m.discos)
        await self.bien(self.admin, f"copias/{d.name}/recuperar", dict(escritorio=i)); await self.p.por_nombre["almacenaje"].copias.tarea
        self.assertTrue(self.p.a.ajuste("copias_aviso")["ok"], self.p.a.ajuste("copias_aviso"))
        x = self.p.a.escritorio(i)
        self.assertEqual((x["estado"], self.m.dentro[x["nvram"]], self.m.dentro[x["disco2"]]), ("apagado", b"uefi", b"datos"))
        self.assertFalse(self.p.a.todos("SELECT 1 FROM sobrantes WHERE volumen IN(?,?)", x["nvram"], x["disco2"]))

    async def test_variables_uefi_de_plantillas(self):
        await self.configurar()
        e = await self.win11(encender=True)
        t = (await self.bien(self.admin, "plantillas", dict(escritorio=e["id"], nombre="Win"))).get("id") or self.p.a.uno("SELECT id FROM plantillas WHERE nombre='Win'")["id"]
        await self.hasta(e["id"], "apagado")
        de = lambda t: self.p.a.uno("SELECT * FROM plantillas WHERE id=?", t)
        v1 = de(t)["nvram"]
        self.assertIn(v1, self.m.discos)
        t2 = (await self.bien(self.admin, f"plantillas/{t}/duplicar", dict(nombre="Copia")))["id"]
        self.assertEqual((de(t2)["nvram"], de(t2)["equipo"]), (v1, de(t)["equipo"]))
        o = (await self.bien(self.admin, f"plantillas/{t}/abrir", dict(ram=4096, cpu=2)))["id"]
        await self.hasta(o, "listo")
        self.assertEqual(self.p.a.escritorio(o)["so"], "win11")
        await self.bien(self.admin, f"discos/{o}/publicar"); await self.hasta(o, "apagado"); await self.quieto()
        self.assertNotEqual(de(t)["nvram"], v1)
        self.assertTrue({v1, de(t)["nvram"]} <= self.m.discos)              # la primera la usa todavía el duplicado
        self.assertFalse(hasattr(self.m, "limpio"))
        self.assertEqual((await self.ped(self.admin, "GET", "almacenaje/huerfanos"))[1], [])
        self.p.a.ajustar("papelera", dict(horas=0))
        await self.ped(self.admin, "DELETE", f"plantillas/{t2}"); await self.p.por_nombre["almacenaje"].barrer(); await self.quieto(); await self.calma()
        self.assertNotIn(v1, self.m.discos)

    async def test_punto_conserva_el_arranque_y_restaurar_no(self):
        await self.configurar()
        e = await self.win11(encender=True); await self.bien(self.admin, "plantillas", dict(escritorio=e["id"], nombre="Win")); await self.hasta(e["id"], "apagado")
        i = await self.nuevo(plantilla=self.p.a.uno("SELECT id FROM plantillas WHERE nombre='Win'")["id"], encender=True)
        await self.bien(self.admin, f"escritorios/{i}/apagar"); await self.hasta(i, "apagado")
        n = self.p.a.escritorio(i)["nvram"]
        await self.bien(self.admin, f"discos/{i}/puntos", dict(nombre="Uno")); await self.quieto()
        p = (await self.ped(self.admin, "GET", f"discos/{i}"))[1]["puntos"][0]["id"]
        await self.bien(self.admin, f"discos/{i}/puntos/{p}/volver"); await self.quieto()
        self.assertEqual(self.p.a.escritorio(i)["nvram"], n); self.assertIn(n, self.m.discos)
        await self.bien(self.admin, f"escritorios/{i}/restaurar"); await self.quieto(); await self.p.s.recoger()
        self.assertNotEqual(self.p.a.escritorio(i)["nvram"], n); self.assertNotIn(n, self.m.discos)

    async def test_temporal_y_papelera(self):
        await self.configurar()
        i = await self.nuevo(plantilla="debian13xfce", temporal=True, encender=True)
        await self.ped(self.admin, "DELETE", f"escritorios/{i}"); await self.hasta(i, "papelera")
        await self.bien(self.admin, f"papelera/{self.p.a.uno('SELECT id FROM papelera')['id']}/restaurar")
        await self.q.tarea(); await self.quieto()
        self.assertEqual(self.p.a.escritorio(i)["estado"], "apagado")       # recuperarlo no es apagarlo
        await self.bien(self.admin, f"escritorios/{i}/encender"); await self.hasta(i, "listo")
        await self.bien(self.admin, f"escritorios/{i}/apagar"); await self.desaparece(i)
        self.assertEqual(self.p.a.todos("SELECT 1 FROM papelera"), [])

    async def test_cambiar_de_dueno_lo_saca_del_despliegue(self):
        await self.configurar()
        a, b = (self.p.a.crear_persona(u, u, "G1", "alumno", "una clave larga", "general")[0] for u in ("ana", "eva"))
        i = (await self.bien(self.admin, "despliegues", dict(nombre="D", para=[dict(con="persona", valor=str(a))], piezas=[dict(nombre="PC", plantilla="debian13xfce", ram=1024, cpu=1, red="internet")])))["id"]
        e = self.p.a.uno("SELECT id FROM escritorios WHERE despliegue=?", i)["id"]; await self.hasta(e, "apagado")
        await self.bien(self.admin, f"equipos/{e}/dueno", dict(dueno=b))
        x = self.p.a.escritorio(e)
        self.assertEqual((x["dueno"], x["despliegue"]), (b, None))
        self.assertEqual((await self.bien(self.admin, f"despliegues/{i}/faltan"))["hechos"], 1)

    async def test_descarga_no_se_cuenta_dos_veces(self):
        await self.configurar()
        doc, d = await self.entra("doc", "docente")
        await self.bien(self.admin, "cuotas", dict(ambito="persona", clave=str(d), cuota=dict(medios=1)))
        i = await self.medio(doc); p = self.p.a.uno("SELECT * FROM personas WHERE id=?", d)
        for x in self.p.partes: x.antes_de_crear(p, "medio", {"tam": 5, "medio": i})
        self.assertEqual((await self.ped(doc, "POST", "medios", dict(nombre="Otro", tipo="iso", tam=99999)))[0], 409)


class ConClase(BaseClase):
    """Las otras formas de abrir un escritorio también obedecen al aula."""
    async def preparar(self):
        self.p.por_nombre["visores"].puertos.update(programa=1, rdp=1)
        await self.configurar()
        doc, _ = await self.docente("doc", "G"); ana, a = await self.alum("ana")
        i = await self.desplegar(doc)
        return doc, ana, i, self.de(i, a)[0]

    async def enlace(self, doc, e):
        return (await self.ok(doc, "POST", f"visores/{e['id']}/enlace", dict(dias=1)))["ruta"].split("#")[1]

    async def test_enlace_directo_en_el_aula(self):
        doc, ana, i, e = await self.preparar()
        f, libre = await self.enlace(doc, e), await self.cliente()
        ver = lambda: self.ped(libre, "POST", "enlace/ver", dict(ficha=f))
        w = await libre.ws_connect("/api/enlace/pantalla", headers=self.ORIGEN, protocols=("binary", "ficha." + f))
        await w.send_bytes(SALUDO + qemu(30)); await self.calma(); m = self.maquinas[e["uuid"]][-1]
        self.assertIn(qemu(30), m.recibido)
        self.assertEqual(self.p.a.todos("SELECT 1 FROM conexiones"), [])                # no se sabe quién es: no cuenta como asistencia
        await self.ok(doc, "POST", "aula/bloquear", dict(ambito=dict(tipo="grupo", valor="general/G"))); await self.calma()
        self.assertIn(qemu(30, 0), m.recibido); antes = m.recibido
        await w.send_bytes(qemu(31) + PIDE); await self.calma(); self.assertEqual(m.recibido, antes + PIDE)
        self.assertTrue((await ver())[1]["parada"])
        self.assertEqual((await self.ped(libre, "POST", "enlace/reiniciar", dict(ficha=f)))[0], 409)
        await self.ok(doc, "POST", f"despliegues/{i}/ver", dict(visible=False))
        self.assertTrue(await self.cerrado(w)); self.assertEqual((await ver())[0], 404)

    async def test_enlace_y_mantenimiento_y_dueno(self):
        doc, ana, i, e = await self.preparar(); f, libre = await self.enlace(doc, e), await self.cliente()
        with unittest.mock.patch.object(self.p, "bloqueo", lambda p: "Mantenimiento"):
            self.assertEqual((await self.ped(libre, "POST", "enlace/encender", dict(ficha=f)))[0], 503)
        self.assertEqual((await self.ped(libre, "POST", "enlace/ver", dict(ficha=f)))[0], 200)
        _, l = await self.alum("luis"); await self.ok(ana, "POST", f"escritorios/{e['id']}/apagar"); await self.hasta(e["id"], "apagado")
        await self.ok(self.admin, "POST", f"equipos/{e['id']}/dueno", dict(dueno=l))
        self.assertEqual((await self.ped(libre, "POST", "enlace/ver", dict(ficha=f)))[0], 404)

    async def test_sonido_solo_con_la_pantalla_abierta(self):
        doc, ana, i, e = await self.preparar(); ruta = f"/api/escritorios/{e['id']}/sonido"
        r = await doc.get(ruta, headers=self.ORIGEN); self.assertEqual((r.status, (await r.json())["error"][:10]), (409, "Abre antes"))
        w, _ = await self.pantalla(doc, e); pide = []
        async def dar(r, e, vale, p=()): pide.append(bool(vale())); return aiohttp.web.json_response({})
        with unittest.mock.patch.object(self.p.por_nombre["visores"], "dar_sonido", dar):
            await doc.get(ruta, headers=self.ORIGEN); await ana.get(ruta, headers=self.ORIGEN)
            await w.close(); await self.calma(); self.assertEqual((await doc.get(ruta, headers=self.ORIGEN)).status, 409)
        self.assertEqual(pide, [True, True])

    async def test_programas_obedecen_al_aula(self):
        doc, ana, i, e = await self.preparar(); v, ruta = self.p.por_nombre["visores"], f"visores/{e['id']}/programa"
        with unittest.mock.patch.object(v, "abrir_grafico", unittest.mock.AsyncMock(side_effect=lambda *_: os.open(os.devnull, os.O_RDONLY))):
            s, d = await self.ped(doc, "POST", ruta, {}); self.assertEqual((s, "Controlar" in d["error"]), (409, True))
            await self.ok(doc, "POST", "aula/modo", dict(escritorio=e["id"], modo="controlar")); await self.ok(doc, "POST", ruta)
            await self.ok(ana, "POST", ruta)
            await self.ok(doc, "POST", "aula/bloquear", dict(ambito=dict(tipo="grupo", valor="general/G")))
            s, d = await self.ped(ana, "POST", ruta, {}); self.assertEqual((s, "parado" in d["error"]), (409, True))
            await self.ok(doc, "POST", "aula/soltar", dict(id=(await self.est(doc))["bloqueos"][0]["id"]))
            # Una sesión abierta cuenta como pantalla: sale en la asistencia, el bloqueo la alcanza y perder el permiso la corta
            await self.ok(ana, "POST", ruta); x = list(v.pasos.values())[-1]; fin = asyncio.Event()
            t = asyncio.create_task(v.atender(x, unittest.mock.Mock(), True, fin.wait)); await self.calma()
            self.assertEqual((x.vivo, self.p.s.mirando[e["id"]], len(self.p.a.todos("SELECT 1 FROM conexiones"))), (True, 1, 1))
            await self.ok(doc, "POST", "aula/bloquear", dict(ambito=dict(tipo="grupo", valor="general/G"))); await self.calma()
            self.assertFalse(x.filtro.manda)
            await self.ok(doc, "POST", f"despliegues/{i}/ver", dict(visible=False)); await asyncio.wait_for(t, 3)
            self.assertEqual((x.vivo, self.p.s.mirando[e["id"]]), (False, 0))

    async def test_rdp_se_corta_al_parar_la_clase(self):
        doc, ana, i, e = await self.preparar(); v = self.p.por_nombre["visores"]
        await self.ok(doc, "POST", f"visores/{e['id']}", dict(rdp=True))
        x = visores.Paso("rdp", e, lambda: {**self.p.a.uno("SELECT * FROM personas WHERE id=?", e["dueno"]), "suplente": None})
        t = asyncio.create_task(v.atender(x, unittest.mock.Mock(), True, asyncio.Event().wait)); await self.calma(); self.assertTrue(x.vivo)
        await self.ok(doc, "POST", "aula/bloquear", dict(ambito=dict(tipo="grupo", valor="general/G"))); await asyncio.wait_for(t, 3)
        self.assertFalse(x.vivo)


for n in [n for n in dir(BaseClase) if n.startswith("test_")]:
    setattr(ConClase, n, None)
del BaseClase
for n in [n for n in dir(BaseEquipos) if n.startswith("test_")]:
    setattr(ConEquipos, n, None)
del BaseEquipos
for n in [n for n in dir(Base) if n.startswith("test_")]:       # las heredadas ya se prueban en su sitio
    setattr(Conjunto, n, None)
del Base

if __name__ == "__main__":
    unittest.main()
