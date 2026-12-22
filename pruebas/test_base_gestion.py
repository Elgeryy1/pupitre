"""Personas, permisos, despliegues y reservas en las situaciones que más daño hacen en un centro, con el motor simulado. Uso: python -m unittest pruebas.test_base_gestion"""
import asyncio, datetime, os, time, unicodedata, unittest
from unittest import mock
from vdi import csvs, despliegues, permisos
from vdi.almacen import EXTERNA, Problema
from pruebas import test_permisos, test_personas

CLAVE = test_permisos.CLAVE
PC = dict(nombre="PC", plantilla="debian13xfce", ram=1024, cpu=1, red="internet")
CLASE = dict(plantilla="debian13xfce", ram=1024, cpu=1, red="internet", encender=False)


class Gestion(test_permisos.Permisos):
    locals().update({n: None for n in dir(test_permisos.Permisos) if n.startswith("test_")})      # las suyas ya corren en su archivo

    texto = test_personas.Personas.texto

    async def otra(self, nombre="Otra"):
        return (await self.bien(self.admin, "categorias", dict(nombre=nombre)))["id"]

    async def con_maquina(self, usuario, grupo="G1", categoria="general", encender=False):
        i = self.cuenta(usuario, grupo=grupo, categoria=categoria)
        e = await self.crear(i, ram=1024, encender=encender)
        await self.hasta(e, "listo" if encender else "apagado")
        return i, e

    async def externa(self, i):
        v = await self.directorio()
        self.p.a.hacer("UPDATE personas SET clave=?, cambiar=0 WHERE id=?", EXTERNA, i)
        self.p.a.hacer("INSERT INTO identidades(proveedor,externo,persona,cuando) VALUES(?,'x',?,1)", v["id"], i)

    # Quién ve o toca lo de otros
    async def test_una_orden_al_grupo_no_llega_al_de_otra_categoria(self):
        c = await self.otra()
        (_, aqui), (_, alli) = await self.con_maquina("ana", encender=True), await self.con_maquina("eva", categoria=c, encender=True)
        r = await self.bien(self.admin, "grupo", dict(grupo="G1", categoria="general", accion="apagar"))
        await self.hasta(aqui, "apagado")
        self.assertEqual((r["hechos"], self.estado_de(alli)), (1, "listo"))
        self.assertIn("categoría", await self.mal(self.admin, "grupo", 409, dict(grupo="G1", accion="restaurar")))      # una página de antes no lo dice: mejor nada que las dos
        self.assertEqual((self.estado_de(aqui), self.estado_de(alli)), ("apagado", "listo"))
        ges, _ = await self.entra("ges", "gestor")
        self.assertEqual((await self.bien(ges, "grupo", dict(grupo="G1", categoria=c, accion="apagar")))["hechos"], 0)
        self.assertEqual((await self.bien(ges, "grupo", dict(grupo="G1", accion="encender")))["hechos"], 1)

    async def test_con_el_numero_de_lo_ajeno_no_se_llega_a_nada(self):
        c = await self.otra()
        doc, d = await self.docente("doc", "G"); ana, a = await self.entra("ana", "alumno", "G")
        i = await self.desplegar(doc, False); e = self.de(i)[0]["id"]; t = self.plantilla("tt", d)
        h = (await self.bien(doc, "horarios", dict(nombre="H", ambito="grupo", objeto="general/G", dias=[0], encender="08:00"))).get("id") or self.p.a.uno("SELECT id FROM horarios")["id"]
        self.rec.reservas.reservar(dict(self.fila(d)), dict(recurso="memoria", ambito="grupo", objeto="general/G", puestos=1, ram=1024, fecha=f"{datetime.date.today() + datetime.timedelta(days=9)}", desde="09:00", hasta="10:00"))
        v = self.p.a.uno("SELECT id FROM reservas")["id"]
        fuera, _ = await self.docente("fuera", "H"); ges, _ = await self.entra("ges", "gestor", "", c); luis, _ = await self.entra("luis", "alumno", "G")
        for quien, cli in (("docente", fuera), ("gestor", ges), ("alumno", luis)):
            for m, ruta, x in (("POST", f"escritorios/{e}/encender", {}), ("POST", f"escritorios/{e}/restaurar", {}), ("DELETE", f"escritorios/{e}", None), ("GET", f"escritorios/{e}/miniatura", None),
                               ("POST", f"despliegues/{i}/faltan", {}), ("POST", f"despliegues/{i}/restaurar", {}), ("DELETE", f"despliegues/{i}", None),
                               ("POST", f"plantillas/{t}/borrar", dict(arrastrar=0)), ("POST", f"personas/{a}/clave", {}), ("POST", f"personas/{a}", dict(nombre="X")), ("DELETE", f"personas/{a}", None),
                               ("DELETE", f"horarios/{h}", None), ("POST", f"horarios/{h}", dict(nombre="H", ambito="grupo", objeto="general/G", dias=[0], encender="09:00")), ("DELETE", f"reservas/{v}", None)):
                with self.subTest(quien=quien, ruta=f"{m} {ruta}"):
                    self.assertIn((await self.ped(cli, m, ruta, x))[0], (403, 404))
        self.assertEqual((self.estado_de(e), self.fila(a)["usuario"], len(self.p.a.todos("SELECT id FROM horarios UNION ALL SELECT id FROM reservas"))), ("apagado", "ana", 2))

    async def test_quien_solo_tiene_el_grupo_como_adicional_tambien_esta_en_el_aula(self):
        doc, d = await self.docente("doc", "G", "Refuerzo"); a = self.cuenta("ana", grupo="G"); b = self.cuenta("eva", grupo="H"); self.secundario(a, "Refuerzo"); self.secundario(b, "Refuerzo")
        q = f"asistencia?desde={int(time.time()) - 60}&hasta={int(time.time())}&tipo=grupo&valor=general/Refuerzo"
        self.assertEqual([x["usuario"] for x in (await self.ve(doc, q))["filas"]], ["ana"])      # a Eva no la lleva: el grupo adicional no da mando
        self.assertEqual({x["usuario"]: x["secundarios"] for x in (await self.est(doc))["personas"]}["ana"], ["Refuerzo"])
        e = await self.crear(a, ram=1024, encender=False); f = await self.crear(b, ram=1024, encender=False)
        amb = lambda p: self.c.ambito(dict(self.fila(p)), dict(tipo="grupo", valor="general/Refuerzo"))
        self.assertEqual([self.c.esta_en(amb(d), x) for x in (e, f)], [True, False])
        self.assertEqual([self.c.esta_en(amb(1), x) for x in (e, f)], [True, True])
        await self.hasta(e, "apagado"); await self.hasta(f, "apagado")
        await self.bien(doc, "entregas", dict(titulo="Web", detalle="", ambito=dict(tipo="grupo", valor="general/Refuerzo")))
        ent = self.p.por_nombre["entregas"]; q = self.p.a.uno("SELECT * FROM maquinas_pedidas")
        self.assertEqual([x["id"] for x in ent.gente(q)], [a])
        self.assertEqual([len(ent.mias(dict(self.fila(i)), {e, f})) for i in (a, b)], [1, 0])
        self.lleva(d); self.p.a.hacer("UPDATE personas SET grupo='Refuerzo' WHERE id=?", b)      # el grupo pasa a otra docente: los suyos siguen teniendo que entregar
        self.assertEqual([x["id"] for x in ent.gente(q)], [b])

    # Grupos y categorías a mitad de curso
    async def test_la_clave_de_registro_sigue_a_su_grupo(self):
        doc, _ = await self.docente("doc", "1A")
        for g in ("1A", "2B"):
            await self.bien(self.admin, "acceso/inscripciones", dict(grupo=g, rol="alumno", dias=9, maximo=9))
        k = {x["grupo"]: x["clave"] for x in self.p.a.todos("SELECT * FROM inscripciones")}
        self.cuenta("leo", grupo="2B")
        await self.bien(self.admin, "grupos/editar", dict(nombre="1A", nuevo="1A tarde"))
        self.assertEqual((await self.bien(await self.cliente(), "acceso/registro", dict(clave=k["1A"], nombre="Ana", usuario="ana", nueva=CLAVE)))and self.p.a.uno("SELECT grupo FROM personas WHERE usuario='ana'")["grupo"], "1A tarde")
        await self.bien(self.admin, "grupos/borrar", dict(nombre="2B"))
        await self.mal(await self.cliente(), "acceso/registro", 404, dict(clave=k["2B"], nombre="Eva", usuario="eva", nueva=CLAVE))      # crearía otra vez el grupo eliminado
        self.assertNotIn("2B", self.x.nombres_de_grupo("general"))

    async def test_el_directorio_sigue_al_grupo_que_cambia_de_nombre(self):
        v = await self.directorio(reglas=[dict(valor="alu", grupo="1A"), dict(valor="prof", grupo="1A", rol="docente")])
        a, d = (await self.llega(v, "ana", "alu"))["id"], (await self.llega(v, "doc", "prof"))["id"]
        await self.bien(self.admin, "grupos/editar", dict(nombre="1A", nuevo="1A tarde"))
        v = self.acc.proveedor(v["id"])
        for u, g in (("ana", "alu"), ("doc", "prof")):
            await self.llega(v, u, g)
        self.assertEqual((self.fila(a)["grupo"], [x["grupo"] for x in self.p.a.todos("SELECT grupo FROM docencia WHERE persona=?", d)]), ("1A tarde", ["1A tarde"]))
        self.assertNotIn("1A", self.x.nombres_de_grupo("general"))
        await self.llega(v, "doc", "otro")              # el directorio ya no se lo da: se quita, aunque haya cambiado de nombre
        self.assertEqual(self.p.a.todos("SELECT * FROM docencia UNION ALL SELECT * FROM docencia_externa"), [])

    async def test_el_directorio_no_mete_a_nadie_en_una_categoria_que_se_va(self):
        c = await self.otra(); v = await self.directorio(categoria_atributo="centro")
        a = (await self.llega(v, "ana", centro=["General"]))["id"]
        self.p.a.hacer("INSERT INTO bajas(tipo,clave,quien) VALUES('categoria',?,1)", c)
        with self.assertRaisesRegex(Problema, "eliminando"):
            await self.llega(v, "ana", centro=["Otra"])
        self.assertEqual(self.fila(a)["categoria"], "general")
        await self.sin_bajas()
        self.assertIsNone(self.p.a.uno("SELECT 1 FROM categorias WHERE id=?", c))

    async def test_administracion_que_vuelve_a_la_inicial_no_trae_grupos(self):
        c = await self.otra(); self.cuenta("ana", grupo="G1")
        j = self.cuenta("jefe", "admin", "G1", c); self.secundario(j, "G2"); self.plantilla("tt", 1); self.comparte("tt", ("grupo", "general/G2"), ("persona", j))
        await self.bien(self.admin, f"categorias/{c}/borrar", dict(confirma="Otra")); await self.sin_bajas()
        self.assertEqual((self.fila(j)["categoria"], permisos.grupos_de(self.p.a, j)), ("general", set()))

    # Límites
    async def test_al_eliminar_cuentas_y_escritorios_queda_su_sitio(self):
        self.p.a.ajustar("papelera", dict(horas=0))
        self.limite("grupo", "general/G1", personas=2, escritorios=2)
        (a, e), (b, f) = await self.con_maquina("ana"), await self.con_maquina("eva")
        alta = lambda u: dict(usuario=u, nombre=u, grupo="G1", rol="alumno")
        await self.mal(self.admin, "personas", 409, alta("leo"))
        await self.bien(self.admin, "personas/bloque", dict(ids=[a], accion="borrar")); await self.sin_bajas()
        n = (await self.bien(self.admin, "personas", alta("leo")))["id"]
        await self.crear(n, ram=1024, encender=False)
        self.assertEqual(self.x.cuotas.uso_conjunto("grupo", "general", "G1")["escritorios"], 2)

    # Contraseñas de quien entra con otra cuenta
    async def test_no_se_pone_contrasena_a_quien_entra_con_una_cuenta_externa(self):
        a, b = self.cuenta("ana"), self.cuenta("eva"); await self.externa(a)
        self.assertIn("externa", await self.mal(self.admin, f"personas/{a}/clave", 409))
        r = await self.bien(self.admin, "personas/bloque", dict(ids=[a, b], accion="claves"))
        self.assertEqual(([x["usuario"] for x in r["claves"]], [x["nombre"] for x in r["fallos"]]), (["eva"], ["Ana"]))
        self.assertEqual((self.fila(a)["clave"], self.fila(a)["cambiar"]), (EXTERNA, 0))
        self.p.a.hacer("UPDATE proveedores SET activo=0")           # el centro deja de usarlo: es la única forma de que vuelva a entrar
        k = (await self.bien(self.admin, f"personas/{a}/clave"))["clave"]
        await self.bien(await self.cliente(), "entrar", dict(usuario="ana", clave=k))

    # Listas
    def test_csv_con_una_coma_de_mas_no_se_corta_en_silencio(self):
        with self.assertRaisesRegex(Problema, "línea 3"):
            csvs.leer("nombre,grupo\nAna Gil,1A\nGil, Eva,1A\n", ("nombre",))
        self.assertEqual(csvs.leer("nombre;grupo\nAna Gil;1A;;\n", ("nombre",)), [(2, dict(nombre="Ana Gil", grupo="1A"))])        # las hojas de cálculo dejan celdas vacías al final

    async def test_csv_con_los_apellidos_aparte(self):
        f = (await self.bien(self.admin, "personas/csv", dict(texto="Nombre;Apellidos;Grupo\nAna;Gil Núñez;1A\nEva;;1A\n")))["filas"]
        self.assertEqual([(x["nombre"], x["usuario"]) for x in f], [("Ana Gil Núñez", "ana.gil"), ("Eva", "eva")])

    async def test_csv_dice_que_columnas_no_usa(self):
        r = await self.bien(self.admin, "personas/csv", dict(texto="nombre;gruppo;rol\nAna;1A;alumno\n"))
        self.assertEqual(r["ignoradas"], ["gruppo"])
        t = await self.texto(self.admin, "personas/csv")
        self.assertEqual((await self.bien(self.admin, "personas/csv/cambios", dict(texto=t)))["ignoradas"], [])      # lo que exporta el portal se conoce entero

    async def test_csv_con_un_usuario_que_ya_es_de_otra_persona(self):
        c = await self.otra(); self.cuenta("ana.gil", categoria=c); self.cuenta("eva.paz")
        t = "nombre;usuario;grupo\nAna Gil;ana.gil;G1\nEva Paz Soler;eva.paz;G1\n"
        ges, _ = await self.entra("ges", "gestor")
        for cli in (self.admin, ges):
            f = (await self.bien(cli, "personas/csv", dict(texto=t)))["filas"]
            self.assertTrue(f[0]["error"]); self.assertNotIn("Otra", f[0]["error"])
            self.assertEqual((f[1]["ya"], f[1]["error"], f[1]["de"]), (True, "", "Eva.Paz"))         # quien revisa ve de quién es
        r = await self.bien(self.admin, "personas/csv", dict(texto=t, crear=True))
        self.assertEqual((r["creadas"], r["ya"], [x["linea"] for x in r["fallos"]]), ([], 1, [2]))

    async def test_repetir_la_lista_con_o_sin_tildes_no_duplica(self):
        t = "nombre;grupo\nJosé Núñez;1A\nZoë Vidal;1A\n"
        self.assertEqual(len((await self.bien(self.admin, "personas/csv", dict(texto=t, crear=True)))["creadas"]), 2)
        for otra in (t.upper().replace("NOMBRE;GRUPO", "nombre;grupo"), unicodedata.normalize("NFD", t), "nombre;grupo\nJose Nunez;1a\nZoe  Vidal;1A\n"):
            r = await self.bien(self.admin, "personas/csv", dict(texto=otra, crear=True))
            self.assertEqual((r["creadas"], r["ya"]), ([], 2))
        r = await self.bien(self.admin, "clase", dict(CLASE, grupo="1A", nombres=["Jose Nuñez"]))
        self.assertEqual([x["usuario"] for x in r["personas"]], ["jose.nunez"])

    async def test_dos_personas_con_el_mismo_nombre_en_una_clase(self):
        r = await self.bien(self.admin, "clase", dict(CLASE, grupo="1A", nombres=["Ana Gil", "Eva Paz", "Ana Gil"]))
        self.assertEqual(([x["usuario"] for x in r["personas"]], len(r["fallos"])), (["ana.gil", "eva.paz"], 1))
        self.assertIn("Ana Gil", r["fallos"][0])

    async def test_dos_veces_a_la_vez_no_duplica(self):
        t = dict(texto="nombre;grupo\nAna Gil;1A\nEva Paz;1A\n", crear=True); pide = dict(CLASE, grupo="2A", nombres=["Leo Mas", "Zoe Vil"])
        await asyncio.gather(*(self.ped(self.admin, "POST", "personas/csv", t) for _ in range(3)), *(self.ped(self.admin, "POST", "clase", pide) for _ in range(3)))
        self.assertEqual([x["usuario"] for x in self.p.a.todos("SELECT usuario FROM personas WHERE grupo<>'' ORDER BY usuario")], ["ana.gil", "eva.paz", "leo.mas", "zoe.vil"])
        self.assertEqual(self.p.a.uno("SELECT COUNT(*) n FROM escritorios")["n"], 2)

    async def test_cuenta_nueva_con_la_categoria_mal(self):
        for c in (["general"], "nada", {"a": 1}, 7):
            await self.mal(self.admin, "personas", 400, dict(usuario="ana", nombre="Ana", grupo="G1", rol="alumno", categoria=c))
        for i in (10**30, -10**30, 0):                          # un número que no cabe en la base tampoco es un fallo del servidor
            await self.mal(self.admin, "escritorios", 400, {**PC, "dueno": i})

    # Despliegues
    async def test_crear_los_que_faltan_dos_veces_a_la_vez(self):
        doc, _ = await self.docente("doc", "G"); i = await self.desplegar(doc, False)
        for u in ("ana", "eva"): self.cuenta(u, grupo="G")
        r = await asyncio.gather(*(self.ok(doc, "POST", f"despliegues/{i}/faltan") for _ in range(4)))
        self.assertEqual((sum(x["hechos"] for x in r), len(self.de(i))), (2, 2))

    async def test_despliegue_a_medias_se_completa_sin_repetir(self):
        doc, _ = await self.docente("doc", "G")
        for u in ("ana", "eva", "leo"): self.cuenta(u, grupo="G")
        self.limite("grupo", "general/G", escritorios=2)
        i, r = self.c.desplegar(dict(self.p.a.uno("SELECT * FROM personas WHERE usuario='doc'")), dict(nombre="X", para=[dict(con="grupo", valor="general/G")], piezas=[PC]))
        self.assertEqual((r["hechos"], len(r["fallos"])), (2, 1))
        antes = {e["id"] for e in self.de(i)}
        self.limite("grupo", "general/G", escritorios=3)
        self.assertEqual((await self.ok(doc, "POST", f"despliegues/{i}/faltan"))["hechos"], 1)
        self.assertEqual((len(self.de(i)), antes <= {e["id"] for e in self.de(i)}, len({e["dueno"] for e in self.de(i)})), (3, True, 3))

    async def test_a_quien_tiene_la_cuenta_desactivada_se_le_dice(self):
        """Solo si acierta la contraseña: a quien prueba se le sigue diciendo lo mismo que con cualquier cuenta."""
        ana = self.cuenta("ana"); c = await self.cliente()
        self.p.a.hacer("UPDATE personas SET activa=0 WHERE id=?", ana)
        self.assertIn("desactivada", await self.mal(c, "entrar", 401, dict(usuario="ana", clave=CLAVE)))
        self.assertEqual(await self.mal(c, "entrar", 401, dict(usuario="ana", clave="otra-cosa-1")), await self.mal(c, "entrar", 401, dict(usuario="nadie", clave="otra-cosa-1")))
        acc = self.p.por_nombre["acceso"]                       # y lo mismo a quien entra con el directorio del centro
        with mock.patch.object(acc, "proveedores", return_value=[{"tipo": "ldap"}]), mock.patch.object(acc, "_ldap", mock.AsyncMock(return_value={"externo": "x"})), \
                mock.patch.object(acc, "reconocer", mock.AsyncMock(return_value=dict(self.fila(ana)))):
            self.assertIn("desactivada", await self.mal(await self.cliente(), "entrar", 401, dict(usuario="ana2", clave=CLAVE)))
        self.assertEqual(self.p.a.uno("SELECT COUNT(*) n FROM sesiones WHERE persona=?", ana)["n"], 0)

    async def test_iniciar_y_parar_solo_a_una_persona(self):
        """Con varios escritorios por persona, la orden para una no toca a las demás, y quien no está en el despliegue no vale."""
        doc, _ = await self.docente("doc", "G")
        ana, eva, leo = (self.cuenta(u, grupo=g) for u, g in (("ana", "G"), ("eva", "G"), ("leo", "Z")))
        i, _ = self.c.desplegar(dict(self.p.a.uno("SELECT * FROM personas WHERE usuario='doc'")), dict(nombre="X", para=[dict(con="grupo", valor="general/G")], piezas=[PC, {**PC, "nombre": "Otro"}]))
        for e in self.de(i): await self.hasta(e["id"], "apagado")
        self.assertEqual((await self.ok(doc, "POST", f"despliegues/{i}/encender", {"persona": ana}))["hechos"], 2)
        self.assertEqual({e["dueno"] for e in self.de(i) if e["estado"] != "apagado"}, {ana})
        for e in self.de(i):
            if e["dueno"] == ana: await self.hasta(e["id"], "listo")
        self.assertEqual((await self.ok(doc, "POST", f"despliegues/{i}/apagar", {"persona": eva}))["hechos"], 0)
        self.assertEqual((await self.ok(doc, "POST", f"despliegues/{i}/forzar", {"persona": ana}))["hechos"], 2)
        for malo in (leo, str(ana), True, 0):
            await self.mal(doc, f"despliegues/{i}/encender", 404, {"persona": malo})

    async def test_enlaces_solo_para_quien_no_tiene(self):
        """Quien llega tarde recibe el suyo sin que dejen de valer los que ya se han repartido."""
        doc, _ = await self.docente("doc", "G")
        self.cuenta("ana", grupo="G")
        i, _ = self.c.desplegar(dict(self.p.a.uno("SELECT * FROM personas WHERE usuario='doc'")), dict(nombre="X", para=[dict(con="grupo", valor="general/G")], piezas=[PC]))
        self.p.a.ajustar("visores", {**self.p.por_nombre["visores"].general(), "enlaces": True})
        self.assertEqual([f["usuario"] for f in (await self.ok(doc, "POST", f"despliegues/{i}/enlaces", {"dias": 7}))["filas"]], ["ana"])
        antes = self.p.a.todos("SELECT * FROM enlaces")
        self.cuenta("eva", grupo="G"); await self.ok(doc, "POST", f"despliegues/{i}/faltan")
        self.assertEqual([f["usuario"] for f in (await self.ok(doc, "POST", f"despliegues/{i}/enlaces", {"dias": 7, "nuevos": True}))["filas"]], ["eva"])
        self.assertEqual([x for x in self.p.a.todos("SELECT * FROM enlaces") if x["escritorio"] == antes[0]["escritorio"]], antes)
        self.p.a.hacer("UPDATE enlaces SET caduca=1 WHERE escritorio=?", antes[0]["escritorio"])      # caducado es como no tenerlo
        self.assertEqual([f["usuario"] for f in (await self.ok(doc, "POST", f"despliegues/{i}/enlaces", {"dias": 7, "nuevos": True}))["filas"]], ["ana"])

    # Reservas y horarios
    def el_dia(self, n=9):
        return f"{datetime.date.today() + datetime.timedelta(days=n)}"

    def pide(self, **x):
        return {**dict(recurso="lic", ambito="grupo", objeto="general/G", puestos=2, fecha=self.el_dia(), desde="09:00", hasta="10:00"), **x}

    async def con_licencias(self, n=2):
        self.p.a.hacer("INSERT INTO recursos VALUES('lic','Licencias','',?,1,1,1)", n)
        self.comparte("lic", ("todos", "")); self.p.a.hacer("UPDATE compartido SET tipo='recurso' WHERE objeto='lic'")
        self.cuenta("ana", grupo="G")
        return self.rec.reservas

    def recados(self, i):
        return [x["texto"] for x in self.p.a.todos("SELECT texto FROM recados WHERE persona=? ORDER BY id", i)]

    async def test_reservas_seguidas_caben_y_solapadas_no(self):
        r, yo = await self.con_licencias(), dict(self.fila(1)); self.cuenta("eva", grupo="H")
        r.reservar(yo, self.pide()); r.reservar(yo, self.pide(objeto="general/H", desde="10:00", hasta="11:00")); r.reservar(yo, self.pide(objeto="general/H", desde="08:00", hasta="09:00"))
        for a, b in (("09:59", "10:30"), ("08:30", "09:05"), ("07:00", "12:00"), ("09:20", "09:40")):
            with self.subTest(a=a), self.assertRaises(Problema): r.reservar(yo, self.pide(objeto="general/H", puestos=1, desde=a, hasta=b))

    async def test_reserva_en_la_hora_que_no_existe(self):
        r, yo = await self.con_licencias(), dict(self.fila(1))
        with mock.patch.dict(os.environ, TZ="Europe/Madrid"):
            time.tzset()
            try:
                r.reloj = datetime.datetime(2027, 3, 20, 12).timestamp
                with self.assertRaisesRegex(Problema, "hora"): r.reservar(yo, self.pide(fecha="2027-03-28", desde="02:30", hasta="03:15"))
                self.assertEqual(self.p.a.todos("SELECT * FROM reservas WHERE fin<=inicio"), [])
                r.reservar(yo, self.pide(fecha="2027-03-28", desde="01:00", hasta="04:00"))
                x = self.p.a.uno("SELECT * FROM reservas"); self.assertEqual(x["fin"] - x["inicio"], 2 * 3600)
            finally:
                r.reloj = time.time
        time.tzset()

    async def test_no_se_quitan_unidades_que_ya_estan_reservadas(self):
        r, yo = await self.con_licencias(5), dict(self.fila(1)); r.reservar(yo, self.pide(puestos=4))
        guarda = lambda n: dict(nombre="Licencias", unidades=n)
        self.assertIn("4 unidades", await self.mal(self.admin, "recursos/lic", 409, guarda(3)))
        await self.bien(self.admin, "recursos/lic", guarda(4))

    async def test_quien_pierde_su_reserva_se_entera(self):
        r = await self.con_licencias(9); doc, d = await self.docente("doc", "G", "H"); self.cuenta("eva", grupo="H")
        yo = dict(self.fila(d))
        r.reservar(yo, self.pide(titulo="Una")); await self.bien(self.admin, "grupos/borrar", dict(nombre="G"))
        self.assertEqual(len(self.recados(d)), 1); self.assertIn("Una", self.recados(d)[0])
        r.reservar(yo, self.pide(titulo="Dos", objeto="general/H")); await self.bien(self.admin, "recursos/lic", metodo="DELETE")
        self.assertEqual(len(self.recados(d)), 2); self.assertIn("Dos", self.recados(d)[1])

    async def test_un_escritorio_en_la_papelera_no_ocupa_su_reserva(self):
        r = await self.con_licencias(1); doc, d = await self.docente("doc", "G"); a = self.p.a.uno("SELECT id FROM personas WHERE usuario='ana'")["id"]
        e = await self.crear(a, ram=1024, encender=False); await self.hasta(e, "apagado"); self.p.a.hacer("INSERT INTO usa(escritorio,recurso) VALUES(?,'lic')", e)
        r.reservar(dict(self.fila(d)), self.pide(ambito="escritorio", objeto=e, titulo="Examen"))
        await self.bien(doc, f"escritorios/{e}", metodo="DELETE"); await self.hasta(e, "papelera")
        self.assertEqual(self.p.a.todos("SELECT * FROM reservas"), []); self.assertIn("Examen", self.recados(d)[0])
        r.reservar(dict(self.fila(1)), self.pide(puestos=1))

    async def test_lo_de_la_clase_se_queda_cuando_su_docente_cambia_de_categoria(self):
        c = await self.otra(); r = await self.con_licencias(9); doc, d = await self.docente("doc", "G"); ges, g = await self.entra("ges", "gestor")
        r.reservar(dict(self.fila(d)), self.pide()); await self.bien(doc, "redes", dict(nombre="R", grupo="G", rango="192.168.10.0/24"))
        await self.bien(doc, "horarios", dict(nombre="H", ambito="grupo", objeto="general/G", dias=[0], encender="08:00"))
        await self.bien(self.admin, f"personas/{d}", dict(categoria=c))
        self.assertEqual([self.p.a.uno(f"SELECT {x} n FROM {t}")["n"] for t, x in (("reservas", "persona"), ("redes", "dueno"), ("horarios", "persona"))], [g] * 3)
        self.assertEqual((self.rec.horarios.pausa(self.p.a.uno("SELECT * FROM horarios")), await self.ve(doc, "redes"), (await self.ve(doc, "horarios"))["horarios"]), ("", [], []))

    async def test_un_horario_de_medianoche_se_hace_aunque_el_portal_vuelva_despues(self):
        _, e = await self.con_maquina("ana", "G", encender=True); hs = self.rec.horarios
        hs.ahora = lambda: datetime.datetime(2026, 10, 19, 20, 0)          # lunes
        hs.poner(dict(self.fila(1)), dict(nombre="Noche", ambito="grupo", objeto="general/G", dias=[0], apagar="23:50"))
        hs.ahora = lambda: datetime.datetime(2026, 10, 20, 0, 5); hs.pasar(); await self.hasta(e, "apagado")
        self.p.s.encender(e); await self.hasta(e, "listo"); hs.pasar(); self.assertEqual(self.estado_de(e), "listo")       # una sola vez
        hs.ahora = lambda: datetime.datetime(2026, 10, 21, 0, 5); hs.pasar(); self.assertEqual(self.estado_de(e), "listo")      # el martes no tocaba


if __name__ == "__main__":
    unittest.main()
