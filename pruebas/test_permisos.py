"""Quién puede qué cuando cambian los grupos, las cuentas y los dueños, con el motor simulado. Uso: python -m unittest pruebas.test_permisos"""
import asyncio, datetime, sqlite3, time, unittest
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

    # Límites al cambiar de manos
    async def parado(self, dueno, gigas=0):
        i = await self.crear(dueno, ram=1024, encender=False); await self.hasta(i, "apagado")
        self.p.a.hacer("UPDATE escritorios SET disco2_gb=?, creador=dueno WHERE id=?", gigas, i)
        return i

    async def test_el_disco_se_mira_al_cambiar_de_dueno(self):
        a, b, c = self.cuenta("ana", grupo="G"), self.cuenta("eva", grupo="G"), self.cuenta("leo", grupo="H")
        i, _ = await self.parado(a, 40), await self.parado(c, 40)
        self.limite("grupo", "general/H", disco=50)
        self.assertIn("50 GB", await self.mal(self.admin, f"equipos/{i}/dueno", 409, dict(dueno=c)))
        self.limite("grupo", "general/G", disco=40, escritorios=1)
        await self.bien(self.admin, f"equipos/{i}/dueno", dict(dueno=b))                # dentro del grupo no se gana nada: cabe aunque esté lleno
        self.assertEqual(self.p.a.escritorio(i)["dueno"], b)

    async def test_el_disco_se_mira_al_mudar_una_cuenta(self):
        vieja, a = await self.entra("vieja", "alumno", "G"); nueva, b = await self.entra("nueva", "alumno", "H")
        i, j = await self.parado(a, 40), await self.parado(b, 40)
        k = (await self.bien(vieja, "acceso/mudanza/salida", dict(clave=CLAVE)))["codigo"]
        self.x.cuotas.guardar("persona", str(b), dict(disco=50))
        self.assertIn("50 GB", await self.mal(nueva, "acceso/mudanza/entrada", 409, dict(codigo=k))); self.assertEqual(self.p.a.escritorio(i)["dueno"], a)
        self.p.a.hacer("UPDATE escritorios SET creador=1 WHERE id=?", i)                 # se lo dio su docente: no gasta su cuota, pero sí la del grupo
        self.limite("grupo", "general/H", disco=79)
        self.assertIn("79 GB", await self.mal(nueva, "acceso/mudanza/entrada", 409, dict(codigo=k)))
        self.limite("grupo", "general/H", disco=80); await self.bien(nueva, "acceso/mudanza/entrada", dict(codigo=k)); self.assertEqual(self.p.a.escritorio(i)["dueno"], b)

    async def test_borrar_una_cuenta_no_reparte_lo_que_no_cabe(self):
        a, b = self.cuenta("ana", grupo="G"), self.cuenta("eva", grupo="H")
        for _ in range(2): await self.parado(a, 10)
        for lim, dice in ((dict(escritorios=1), "máximo"), (dict(disco=19), "19 GB")):
            self.limite("grupo", "general/H", **lim)
            self.assertIn(dice, await self.mal(self.admin, f"personas/{a}/borrar", 409, dict(destino=b)))
            self.assertEqual((len(self.p.a.todos("SELECT 1 FROM escritorios WHERE dueno=?", a)), self.fila(a)["activa"]), (2, 1))        # ni uno, ni la baja
        self.limite("grupo", "general/H", escritorios=2, disco=20)
        await self.bien(self.admin, f"personas/{a}/borrar", dict(destino=b)); self.assertEqual(len(self.p.a.todos("SELECT 1 FROM escritorios WHERE dueno=?", b)), 2)

    # Lo que dice el directorio
    async def directorio(self, **aj):
        self.p.a.ajustar("direccion", "https://portal.test")
        i = (await self.bien(self.admin, "acceso/proveedores", dict(tipo="oidc", nombre="Centro", activo=True, secreto="x", ajustes=dict(
            emisor="https://id.centro.test", cliente="c", alta=True, recalcular=True, rol="alumno", campo_grupos="groups", **aj))))["id"]
        return self.acc.proveedor(i)

    async def llega(self, v, usuario, *grupos, **mas):
        return await self.acc.reconocer(v, dict(externo=usuario, usuario=usuario, nombre=usuario.title(), correo="", correo_fiable=False, grupos=list(grupos), atributos=mas))

    async def test_el_directorio_no_pasa_el_maximo_de_personas(self):
        c = (await self.bien(self.admin, "categorias", dict(nombre="Otra")))["id"]
        v = await self.directorio(reglas=[dict(valor=g.lower(), grupo=g) for g in ("G1", "G2")], categoria_atributo="centro")
        aqui, alli = dict(centro=["General"]), dict(centro=["Otra"])
        p = await self.llega(v, "ana", "g1", **aqui); self.cuenta("eva", grupo="G2"); self.secundario(p["id"], "G2", "G3")
        self.limite("grupo", "general/G2", personas=1)
        self.assertEqual((await self.llega(v, "ana", "g2", **aqui))["grupo"], "G1")                      # no cabe: entra y sigue donde estaba
        self.assertIn("máximo de 1", self.p.a.uno("SELECT * FROM registro ORDER BY id DESC")["que"])
        self.limite("categoria", c, personas=0)
        with self.assertRaisesRegex(Problema, "máximo de 0"): await self.llega(v, "ana", "g1", **alli)     # a otra categoría sin sitio, no entra: en la de antes ya no debería estar
        self.assertIn("máximo de 0", self.p.a.uno("SELECT * FROM registro ORDER BY id DESC")["que"])
        self.assertEqual(self.p.a.uno("SELECT categoria c FROM personas WHERE id=?", p["id"])["c"], "general")
        self.limite("grupo", "general/G2", personas=2)
        self.assertEqual((await self.llega(v, "ana", "g2", **aqui))["grupo"], "G2")
        self.assertEqual(self.p.a.todos("SELECT grupo FROM secundarios WHERE persona=?", p["id"]), [dict(grupo="G3")])     # el suyo ya no es también secundario

    # Un mismo grupo escrito de otra manera
    async def test_no_nace_un_grupo_que_solo_cambia_en_como_se_escribe(self):
        await self.bien(self.admin, "grupos", dict(nombre="SMX 1A")); doc, d = await self.docente("doc", "SMX 1A")
        n = (await self.bien(self.admin, "personas", dict(usuario="ana", nombre="Ana", rol="alumno", grupo="smx  1a")))["id"]
        self.assertEqual(self.fila(n)["grupo"], "SMX 1A")
        pide = dict(grupo="Smx 1a", nombres=["Eva"], plantilla="debian13xfce", ram=1024, cpu=1, red="internet", encender=False)
        await self.bien(doc, "clase", pide); self.assertEqual(self.p.a.uno("SELECT grupo FROM personas WHERE nombre='Eva'")["grupo"], "SMX 1A")     # es la suya: puede
        otro, _ = await self.docente("otro"); await self.mal(otro, "clase", 403, pide)                                                              # y sigue sin ser de quien no la lleva
        await self.bien(doc, "acceso/inscripciones", dict(grupo="smx 1a", rol="alumno", dias=1, maximo=1)); self.assertEqual(self.p.a.uno("SELECT grupo FROM inscripciones")["grupo"], "SMX 1A")
        texto = "usuario;nombre;grupo\nuno;Uno;smx 1a\ndos;Dos;Nuevo B\ntres;Tres;nuevo b"
        await self.bien(self.admin, "personas/csv", dict(texto=texto, crear=True))
        self.assertEqual(self.x.nombres_de_grupo("general"), ["Nuevo B", "SMX 1A"])

    async def test_el_directorio_usa_el_grupo_que_ya_existe(self):
        await self.bien(self.admin, "grupos", dict(nombre="SMX 1A"))
        v = await self.directorio(reglas=[dict(valor="profes", rol="docente"), dict(valor="uno", grupo="smx 1a"), dict(valor="dos", grupo="SMX  1a"), dict(valor="otro", grupo="Dos B"), dict(valor="mas", grupo="dos b")])
        a = await self.llega(v, "ana", "uno"); self.assertEqual(a["grupo"], "SMX 1A")
        p = await self.llega(v, "pep", "profes", "uno", "dos", "otro", "mas")
        self.assertEqual([x["grupo"] for x in self.p.a.todos("SELECT grupo FROM docencia WHERE persona=? ORDER BY 1", p["id"])], ["Dos B", "SMX 1A"])
        await self.llega(v, "ana", "uno"); self.assertEqual(self.fila(a["id"])["grupo"], "SMX 1A")

    async def test_los_grupos_repetidos_de_antes_se_ven_y_no_se_juntan(self):
        a, b = self.cuenta("ana", grupo="SMX 1A"), self.cuenta("eva", grupo="smx 1a"); self.cuenta("leo", grupo="Otro")
        l = {x["nombre"]: x["repetido"] for x in await self.ve(self.admin, "grupos")}
        self.assertEqual(l, {"SMX 1A": ["smx 1a"], "smx 1a": ["SMX 1A"], "Otro": []})
        n = (await self.bien(self.admin, "personas", dict(usuario="uno", nombre="Uno", rol="alumno", grupo="smx 1a")))["id"]; self.assertEqual(self.fila(n)["grupo"], "smx 1a")        # escrito igual que uno de ellos: ese
        await self.bien(self.admin, "grupos/editar", dict(categoria="general", nombre="smx 1a", nuevo="smx 1a", detalle="Tarde"))
        await self.bien(self.admin, "grupos/mover", dict(categoria="general", nombre="smx 1a", destino="SMX 1A"))
        self.assertEqual((self.fila(a)["grupo"], self.fila(b)["grupo"]), ("SMX 1A", "SMX 1A"))

    # Grupos secundarios
    async def test_el_grupo_secundario_cuenta_como_el_principal(self):
        doc, d = await self.docente("doc", "Refuerzo"); ana, a = await self.entra("ana", "alumno", "G"); self.cuenta("leo", grupo="G"); self.secundario(a, "Refuerzo")
        suyo = await self.crear(a, ram=1024, encender=False); await self.hasta(suyo, "apagado")
        i = await self.desplegar(doc, False, para=[dict(con="grupo", valor="general/Refuerzo")]); e = self.de(i, a)[0]["id"]; await self.hasta(e, "apagado")
        est = await self.ve(doc, "estado"); self.assertEqual([(g["clave"], g["alumnado"]) for g in est["grupos"]], [("general/Refuerzo", [a])])
        self.assertEqual({x["id"] for x in est["escritorios"]}, {e})                                                # pertenecer no da mando: sigue sin ver el otro
        x = dict(ambito="grupo", objeto="general/Refuerzo"); hs = self.rec.horarios
        self.assertEqual([y["id"] for y in hs.escritorios(dict(x, persona=d))], [e])                                # su horario llega a lo que le ha dado
        self.assertEqual({y["id"] for y in hs.escritorios(dict(x, persona=1))}, {e, suyo})
        rs = self.rec.reservas; self.assertTrue(rs.lleva(self.fila(d), "general/Refuerzo")); self.assertFalse(rs.lleva(self.fila(d), "general/G"))
        n = time.time(); self.p.a.hacer("INSERT INTO reservas(serie,recurso,titulo,persona,categoria,ambito,objeto,unidades,inicio,fin,prioridad,sitio,creado) VALUES('s','grafica','T',?,'general','grupo','general/Refuerzo',1,?,?,50,0,?)", d, n - 60, n + 3600, n)
        self.p.a.hacer("UPDATE recursos SET activo=1 WHERE id='grafica'"); self.p.a.hacer("INSERT INTO usa(escritorio,recurso) VALUES(?,'grafica')", e)
        rs.permitir(self.p.a.escritorio(e)); self.assertGreater(self.p.a.uno("SELECT hasta FROM usa")["hasta"], n)     # con la reserva de su clase puede encender
        r = (await self.bien(self.admin, "reglas", dict(nombre="De refuerzo", prioridad=1, antelacion=0, duracion=60, maximo=1, con=[dict(con="grupo", valor="general/Refuerzo")])))["id"]
        self.assertEqual(rs.regla(self.fila(a))["id"], r)
        red = (await self.bien(doc, "redes", dict(nombre="Práctica", grupo="Refuerzo")))["id"]; self.assertEqual([x["id"] for x in (await self.ve(ana, "estado"))["redes_usables"]], [red])
        self.assertEqual((await self.bien(doc, f"redes/{red}/conectar", dict(grupo="general/Refuerzo")))["hechos"], 1)
        self.assertEqual([x["escritorio"] for x in self.p.a.todos("SELECT escritorio FROM tarjetas WHERE red=?", red)], [e])
        self.assertEqual((await self.bien(doc, "redes-personales", dict(grupo="general/Refuerzo")))["hechos"], 1)

    # Quien deja de llevar un grupo
    async def test_quien_ya_no_lleva_el_grupo_no_crea_mas(self):
        doc, d = await self.docente("doc", "G", "H"); otra, o = await self.docente("otra", "G"); ges, _ = await self.entra("ges", "gestor", ""); a = self.cuenta("ana", grupo="G")
        i = await self.desplegar(doc, False, para=[dict(con="grupo", valor="general/G"), dict(con="grupo", valor="general/H")]); self.assertEqual(self.uno_de(await self.ve(ges, "estado"), i)["sin_docente"], [])
        self.lleva(d, "H"); n, h = self.cuenta("eva", grupo="G"), self.cuenta("leo", grupo="H")
        r = await self.ok(doc, "POST", f"despliegues/{i}/faltan"); self.assertEqual((r["hechos"], len(r["fallos"]), len(self.de(i, n)), len(self.de(i, h))), (1, 1, 0, 1))
        self.assertIn("ya no llevas", r["fallos"][0].lower())
        z = await self.ok(doc, "POST", f"despliegues/{i}/pieza", dict(nombre="Otro", plantilla="debian13xfce", ram=1024, cpu=1, red="internet")); self.assertEqual((z["hechos"], len(self.de(i, a))), (1, 1))      # lo ya creado sigue ahí
        self.assertEqual([self.uno_de(await self.ve(c, "estado"), i)["sin_docente"] for c in (doc, ges)], [["G"], ["G"]])
        await self.ok(ges, "POST", f"despliegues/{i}/dueno", dict(persona=o)); self.lleva(o, "G", "H")
        self.assertEqual(self.uno_de(await self.ve(ges, "estado"), i)["sin_docente"], []); self.assertEqual((await self.ok(otra, "POST", f"despliegues/{i}/faltan"))["hechos"], 3)

    def uno_de(self, est, i):
        return next(x for x in est["despliegues"] if x["id"] == i)

    async def test_el_horario_de_quien_ya_no_lleva_el_grupo_se_pausa(self):
        doc, d = await self.docente("doc", "G", "H"); otra, o = await self.docente("otra", "G"); ges, _ = await self.entra("ges", "gestor", ""); a, b = self.cuenta("ana", grupo="G"), self.cuenta("leo", grupo="H")
        e = await self.crear(a, ram=1024, encender=False); await self.hasta(e, "apagado"); hs = self.rec.horarios
        i = await self.desplegar(doc, False, para=[dict(con="grupo", valor="general/G"), dict(con="grupo", valor="general/H")]); ea, eb = self.de(i, a)[0]["id"], self.de(i, b)[0]["id"]
        hs.ahora = lambda: datetime.datetime(2026, 5, 4, 7, 0)
        pide = dict(dias=[0], encender="08:00", apagar="09:00")
        for nombre, ambito, objeto in (("Grupo", "grupo", "general/G"), ("Suelto", "escritorio", e), ("Redes", "despliegue", i)): await self.bien(doc, "horarios", dict(pide, nombre=nombre, ambito=ambito, objeto=objeto))
        ids = {x["nombre"]: x["id"] for x in (await self.ve(doc, "horarios"))["horarios"]}; self.assertEqual({x["pausa"] for x in (await self.ve(ges, "horarios"))["horarios"]}, {""})
        self.lleva(d, "H"); hs.ahora = lambda: datetime.datetime(2026, 5, 4, 8, 1); hs.pasar()
        await self.hasta(eb, "listo"); self.assertEqual((self.estado_de(e), self.estado_de(ea)), ("apagado", "apagado"))                       # del despliegue, solo lo de H
        v = {x["nombre"]: x["pausa"] for x in (await self.ve(ges, "horarios"))["horarios"]}; self.assertEqual((bool(v["Grupo"]), bool(v["Suelto"]), v["Redes"]), (True, True, ""))
        await self.mal(doc, f"horarios/{ids['Redes']}/dueno", 403, dict(persona=1)); await self.mal(otra, f"horarios/{ids['Grupo']}/dueno", 403, dict(persona=o))
        self.assertIn("no lleva", await self.mal(ges, f"horarios/{ids['Grupo']}/dueno", 409, dict(persona=d)))
        await self.bien(ges, f"horarios/{ids['Grupo']}/dueno", dict(persona=o)); hs.pasar(); await self.hasta(e, "listo"); await self.hasta(ea, "listo")        # pasa a otra docente: vuelve a contar
        hs.ahora = lambda: datetime.datetime(2026, 5, 4, 8, 55); self.assertEqual(set(hs.por_parar()), {e, ea, eb}); self.lleva(o); self.assertEqual(set(hs.por_parar()), {eb})
        hs.ahora = lambda: datetime.datetime(2026, 5, 4, 9, 0); hs.pasar(); await self.hasta(eb, "apagado"); self.assertEqual((self.estado_de(e), self.estado_de(ea)), ("listo", "listo"))      # en pausa tampoco para nada
        self.lleva(o, "G", "H"); await self.ok(ges, "POST", f"despliegues/{i}/dueno", dict(persona=o)); self.assertEqual(self.p.a.uno("SELECT persona FROM horarios WHERE id=?", ids["Redes"])["persona"], o)      # el horario va con su despliegue

    # Lo que se borró a propósito
    async def test_anadir_no_recrea_lo_que_se_borro_a_otra_persona(self):
        doc, d = await self.docente("doc", "G", "H"); a, b = self.cuenta("ana", grupo="G"), self.cuenta("leo", grupo="H"); i = await self.desplegar(doc, False); e = self.de(i, a)[0]["id"]
        await self.bien(doc, f"escritorios/{e}", metodo="DELETE"); await asyncio.sleep(0.05); self.assertEqual(self.de(i, a), [])
        self.assertEqual((await self.ok(doc, "POST", f"despliegues/{i}/anadir", dict(para=[dict(con="persona", valor=b)])))["hechos"], 1); self.assertEqual((len(self.de(i, a)), len(self.de(i, b))), (0, 1))
        z = await self.ok(doc, "POST", f"despliegues/{i}/pieza", dict(nombre="Otro", plantilla="debian13xfce", ram=1024, cpu=1, red="internet")); self.assertEqual((z["hechos"], [x["nombre"] for x in self.de(i, a)]), (2, ["Otro"]))
        v = await self.ok(doc, "POST", f"despliegues/{i}/faltan", dict(ver=True)); self.assertEqual((v["faltan"], len(self.de(i))), ([dict(nombre="Ana", escritorio="Práctica")], 3))      # antes de crear, dice qué y a quién
        self.assertEqual((await self.ok(doc, "POST", f"despliegues/{i}/faltan"))["hechos"], 1); self.assertEqual(len(self.de(i, a)), 2)
        await self.bien(doc, f"escritorios/{self.de(i, a)[0]['id']}", metodo="DELETE"); await asyncio.sleep(0.05)
        self.assertEqual((await self.ok(doc, "POST", f"despliegues/{i}/anadir", dict(para=[dict(con="persona", valor=a)])))["hechos"], 1)      # nombrarla sí es pedirlo para ella

    async def test_desde_la_base_en_uso(self):
        """Una base de antes, con datos y un despliegue a medio borrar, se amplía al abrir, y dos veces no pasa nada."""
        doc, d = await self.docente("doc", "G"); a = self.cuenta("ana", grupo="G"); i = await self.desplegar(doc, False)
        self.p.a.hacer("UPDATE despliegues SET borrando=1 WHERE id=?", i)
        ruta = str(self.dir / "antes.db"); self.p.a.db.execute("VACUUM INTO ?", (ruta,))
        v = sqlite3.connect(ruta); v.execute("ALTER TABLE despliegues DROP COLUMN borra"); v.commit(); v.close()
        for _ in range(2):
            n = Almacen(ruta)
            for x in self.p.partes: n.ampliar(x.esquema, x.columnas)
            self.assertEqual(dict(n.uno("SELECT dueno, borrando, borra FROM despliegues WHERE id=?", i)), dict(dueno=d, borrando=1, borra=None)); n.db.close()
        self.c.seguir_borrando()                                         # sin saber quién lo pidió, acaba igual
        for e in self.p.a.todos("SELECT id FROM escritorios WHERE dueno=?", a): await self.hasta(e["id"], "papelera")
        self.c.seguir_borrando(); self.assertIsNone(self.p.a.uno("SELECT 1 FROM despliegues WHERE id=?", i))


for _n in dir(test_portal.Caso):            # las suyas ya se pasan en su archivo
    if _n.startswith("test_"):
        setattr(Permisos, _n, None)
