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

    # Plantillas de un despliegue
    async def test_plantilla_de_un_despliegue_no_se_va_sin_avisar(self):
        doc, d = await self.docente("doc", "G"); otra, o = await self.docente("otra", "G"); t = self.plantilla("tt", d)
        pieza = [dict(nombre="PC", plantilla=t, ram=1024, cpu=1, red="internet")]
        i = await self.desplegar(doc, False, piezas=pieza)              # aún no hay alumnado: ningún escritorio la usa
        self.assertEqual((await self.ve(doc, f"plantillas/{t}/detalle"))["despliegues"], ["Redes"])
        self.assertIn("«Redes»", await self.mal(doc, f"plantillas/{t}/borrar", 409, dict(arrastrar=0)))
        self.assertIn("«Redes»", await self.mal(doc, f"plantillas/{t}/convertir", 409, dict(ram=1024, cpu=1)))
        self.comparte(t, ("grupo", "general/"), ("persona", o))
        await self.desplegar(otra, False, nombre="Secreto", piezas=pieza)
        x = await self.mal(doc, f"plantillas/{t}/borrar", 409, dict(arrastrar=0, despliegues=1))
        self.assertIn("1 despliegue de otra persona", x); self.assertNotIn("Secreto", x)
        self.p.a.hacer("UPDATE despliegues SET borrando=1 WHERE nombre='Secreto'")        # lo que se está borrando no cuenta
        await self.bien(doc, f"plantillas/{t}/borrar", dict(arrastrar=0, despliegues=1))
        self.assertTrue(self.p.a.uno("SELECT 1 FROM despliegues WHERE id=?", i))

    async def test_quien_ayuda_completa_el_despliegue_con_su_plantilla(self):
        doc, d = await self.docente("doc", "G"); co, c = await self.docente("co", "G"); t = self.plantilla("tt", d)
        i = await self.desplegar(doc, False, piezas=[dict(nombre="PC", plantilla=t, ram=1024, cpu=1, red="internet")])
        await self.ok(doc, "POST", f"despliegues/{i}/codocentes", dict(personas=[c])); self.cuenta("ana", grupo="G")
        self.assertEqual(await self.ok(co, "POST", f"despliegues/{i}/faltan"), dict(hechos=1, fallos=[]))
        await self.mal(co, "despliegues", 400, dict(nombre="Mío", para=[dict(con="grupo", valor="general/G")], piezas=[dict(nombre="PC", plantilla=t, ram=1024, cpu=1, red="internet")]))     # para otra cosa sigue sin ser suya
        self.p.a.hacer("UPDATE plantillas SET activa=0 WHERE id=?", t); self.cuenta("eva", grupo="G")
        self.assertIn("plantilla", (await self.ok(co, "POST", f"despliegues/{i}/faltan"))["fallos"][0])

    # Papelera
    async def test_la_papelera_dice_quien_borro_el_despliegue_y_se_lo_ensena(self):
        doc, d = await self.docente("doc", "G"); fuera, _ = await self.docente("fuera", "H"); a, b = self.cuenta("ana", grupo="G"), self.cuenta("eva", grupo="G")
        dos = [dict(nombre=n, plantilla="debian13xfce", ram=1024, cpu=1, red="internet") for n in ("Uno", "Dos")]
        i = await self.desplegar(doc, False, piezas=dos)
        self.lleva(d)                                                    # deja el grupo, pero el despliegue sigue siendo suyo
        z = self.p.a.uno("SELECT id FROM despliegue_piezas WHERE nombre='Dos'")["id"]
        tirado = lambda: sorted(x["quien_nombre"] for x in self.p.a.todos("SELECT quien_nombre FROM papelera"))
        await self.ok(doc, "POST", f"despliegues/{i}/quitar-pieza", dict(pieza=z)); self.assertEqual(tirado(), ["doc"] * 2)
        await self.ok(doc, "POST", f"despliegues/{i}/quitar", dict(persona=a)); self.assertEqual(tirado(), ["doc"] * 3)
        self.p.a.hacer("UPDATE escritorios SET estado='borrando' WHERE dueno=? AND despliegue=? AND estado='apagado'", b, i)       # ocupado: le toca en otra vuelta, sin nadie delante
        await self.ok(doc, "DELETE", f"despliegues/{i}")
        self.p.a.hacer("UPDATE escritorios SET estado='apagado' WHERE estado='borrando'"); self.c.seguir_borrando()
        self.assertEqual(tirado(), ["doc"] * 4)
        for e in self.p.a.todos("SELECT id FROM escritorios"): await self.hasta(e["id"], "papelera")
        l = await self.ve(doc, "papelera"); self.assertEqual((len(l), await self.ve(fuera, "papelera")), (4, []))
        await self.bien(doc, f"papelera/{l[0]['id']}/restaurar")

    # Cuentas desactivadas, categorías y mantenimiento
    async def test_desactivar_una_cuenta_para_lo_suyo_y_no_vuelve(self):
        doc, _ = await self.docente("doc", "G"); a, b = self.cuenta("ana", grupo="G"), self.cuenta("eva", grupo="G")
        i = await self.desplegar(doc); ea, eb = (self.de(i, x)[0]["id"] for x in (a, b))
        await self.bien(self.admin, f"personas/{a}", dict(activa=False)); await self.x.tarea()
        await self.hasta(ea, "apagado"); self.assertEqual(self.estado_de(eb), "listo")
        self.assertIn("desactivada", await self.mal(self.admin, f"escritorios/{ea}/encender", 409))
        for r in (await self.bien(doc, "grupo", dict(grupo="G", accion="encender")), await self.ok(doc, "POST", f"despliegues/{i}/encender")):
            self.assertEqual((r["hechos"], len(r["fallos"])), (0, 1))
        h = self.rec.horarios; h.poner(dict(self.fila(1)), dict(nombre="H", ambito="grupo", objeto="general/G", dias=list(range(7)), encender="08:00"))
        h.orden(self.p.a.uno("SELECT * FROM horarios"), "encender", datetime.datetime.now()); self.assertEqual(self.estado_de(ea), "apagado")
        await self.bien(self.admin, f"personas/{a}", dict(activa=True)); await self.x.tarea()
        await self.bien(self.admin, f"escritorios/{ea}/encender"); await self.hasta(ea, "listo")

    async def test_plantillas_y_medios_no_siguen_abiertos_a_la_categoria_de_antes(self):
        c = (await self.bien(self.admin, "categorias", dict(nombre="Otra")))["id"]
        ana, a = await self.entra("ana", "alumno", "G"); _, d = await self.docente("doc", "G"); t, ajena = self.plantilla("tt", d), self.plantilla("aa", 1)
        self.p.a.hacer("INSERT INTO medios(id,nombre,tipo,volumen,estado,creado,tocado,dueno) VALUES('mm','M','iso','vdi-medio-mm.iso','listo',1,1,?)", d)
        for tipo, o in (("plantilla", t), ("plantilla", ajena), ("medio", "mm")):
            permisos.compartir(self.p.a, dict(rol="admin"), tipo, o, [dict(con=x, valor=v) for x, v in (("categoria", "general"), ("grupo", "general/G"), ("persona", str(a)))])
        ve = lambda tipo, o: permisos.accesible(self.p.a, self.fila(a), tipo, o)
        self.assertTrue(ve("plantilla", t) and ve("medio", "mm"))
        await self.bien(self.admin, f"personas/{d}", dict(categoria=c))
        self.assertEqual((ve("plantilla", t), ve("medio", "mm"), ve("plantilla", ajena)), (False, False, True))
        self.assertNotIn(t, [x["id"] for x in (await self.est(ana))["plantillas"]])

    async def test_mantenimiento_de_una_categoria_no_deja_encender(self):
        c = (await self.bien(self.admin, "categorias", dict(nombre="Otra")))["id"]
        i, j, k = [await self.crear(x, encender=False, ram=1024) for x in (self.cuenta("cai", categoria=c), self.cuenta("ana"), self.cuenta("jefe2", "admin", "", c))]
        for x in (i, j, k): await self.hasta(x, "apagado")
        await self.bien(self.admin, "acceso/ajustes/mantenimiento", {"categorias": [c]})
        self.assertIn("mantenimiento", await self.mal(self.admin, f"escritorios/{i}/encender", 503))
        for x in (j, k): await self.bien(self.admin, f"escritorios/{x}/encender")
        await self.bien(self.admin, "acceso/ajustes/mantenimiento", {"categorias": []}); await self.bien(self.admin, f"escritorios/{i}/encender")

    # Freno de intentos
    async def intenta(self, c, usuario, clave="mal mal mal", **cab):
        r = await c.request("POST", "/api/entrar", json=dict(usuario=usuario, clave=clave), headers={"Origin": str(self.srv.make_url("")).rstrip("/"), **cab})
        return r.status

    async def test_los_fallos_de_otros_no_dejan_fuera_a_quien_acierta(self):
        ana, a = await self.entra("ana", "alumno", "G"); self.cuenta("eva"); malo, nueva = await self.cliente(), await self.cliente()
        self.assertEqual([await self.intenta(malo, f"nadie{n}") for n in range(31)], [401] * 30 + [429])
        self.assertEqual(await self.intenta(ana, "ana", CLAVE), 200)                    # su navegador ya entró antes
        self.assertEqual(await self.intenta(ana, "eva", CLAVE), 200)                    # y el de un aula, aunque ahora se siente otra persona
        self.assertEqual((await self.intenta(malo, "ana", CLAVE), await self.intenta(nueva, "eva", CLAVE)), (429, 429))     # probar una clave con muchos usuarios sigue frenado
        self.assertEqual([await self.intenta(ana, f"otro{n}") for n in range(6)], [401] * 5 + [429])       # y desde un navegador conocido, también
        falsa = await self.cliente(); self.assertEqual(await self.intenta(falsa, "ana", CLAVE, Cookie=f"vdi_equipo={a}.{'0' * 64}"), 429)

    async def test_que_otro_falle_con_tu_usuario_no_te_echa(self):
        ana, _ = await self.entra("ana", "alumno", "G"); malo = await self.cliente()
        self.assertEqual([await self.intenta(malo, "ana") for _ in range(6)], [401] * 5 + [429])
        self.assertEqual((await self.intenta(ana, "ana", CLAVE), await self.intenta(malo, "nadie")), (200, 401))

    async def test_quien_se_equivoca_y_acierta_no_gasta_los_intentos_del_aula(self):
        gente = [self.cuenta(f"alu{n}") and f"alu{n}" for n in range(12)]
        for u in gente:
            c = await self.cliente()
            self.assertEqual([await self.intenta(c, u) for _ in range(3)] + [await self.intenta(c, u, CLAVE)], [401] * 3 + [200], u)
        c = await self.cliente()                                        # acertar con la propia no perdona los fallos con otras
        for n in range(30): self.assertEqual(await self.intenta(c, f"nadie{n}"), 401)
        self.assertEqual((await self.intenta(c, "alu1", CLAVE), await self.intenta(await self.cliente(), "alu2", CLAVE)), (429, 429))

    async def test_direccion_solo_se_cree_a_un_proxy_declarado(self):
        c, malo = await self.cliente(), await self.cliente(); self.cuenta("ana")
        self.assertEqual([await self.intenta(malo, f"a{n}", **{"X-Forwarded-For": f"10.0.0.{n}"}) for n in range(31)][-1], 429)       # sin declararlo, cambiar la cabecera no sirve
        self.p.freno.f.clear(); self.p.proxys = web.proxys("127.0.0.1, 10.9.0.0/16")
        for n in range(31): x = await self.intenta(malo, f"a{n}", **{"X-Forwarded-For": f"{n}.1.1.1, 10.0.0.7, 10.9.1.1"})           # lo que añade el cliente por delante, tampoco
        self.assertEqual((x, await self.intenta(c, "ana", CLAVE, **{"X-Forwarded-For": "10.0.0.8"})), (429, 200))
        self.assertEqual(self.p.a.uno("SELECT direccion FROM accesos WHERE usuario='ana'")["direccion"], "10.0.0.8")
        with self.assertRaises(ValueError): web.proxys("mi-proxy")

    async def test_pedir_enlaces_no_bloquea_los_buenos(self):
        self.p.a.ajustar("correo", dict(servidor="127.0.0.1", puerto=1, remitente="x@y.zz", cifrado="no", usuario="", ca="")); self.p.a.ajustar("direccion", "http://x"); a = self.cuenta("ana"); c = await self.cliente()
        f, g = self.acc.ficha_nueva("clave", {}, 1800, a, unica=True), self.acc.ficha_nueva("correo", {"correo": "ana@casa.test"}, 1800, a, unica=True)
        self.assertEqual([(await self.ped(c, "POST", "acceso/recuperar", dict(cuenta="nadie")))[0] for _ in range(31)][-1], 429)       # pedirlos sí tiene límite
        self.assertEqual([(await self.ped(c, "POST", "acceso/recuperar/poner", dict(ficha=f"mala{n}", nueva=CLAVE)))[0] for n in range(31)][-1], 429)
        await self.bien(c, "acceso/correo/confirmar", dict(ficha=g))
        await self.bien(c, "acceso/recuperar/poner", dict(ficha=f, nueva="otra clave larga")); self.assertEqual(await self.intenta(c, "ana", "otra clave larga"), 200)


for _n in dir(test_portal.Caso):            # las suyas ya se pasan en su archivo
    if _n.startswith("test_"):
        setattr(Permisos, _n, None)
