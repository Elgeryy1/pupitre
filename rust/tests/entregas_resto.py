"""Paridad completa de entregas en Rust: detalle, entregar, comprobar, estado y segundo plano."""
import asyncio
from contextlib import closing
import hashlib
import json
import sqlite3
import sys
import time

import aiohttp
from solo_base import Falso, igual, portales, registro, rust

DIA = 86400
AVISO = 7 * DIA
PENDIENTE = ("SELECT 1 FROM maquinas_turno WHERE aviso=''", "SELECT 1 FROM escritorios WHERE estado IN('arrancando','copiando','apagando','creando')")


def total_huella(partes):
    texto = "".join(f"{k} {hashlib.sha256(v).hexdigest()}\n" for k, v in partes)
    return hashlib.sha256(texto.encode()).hexdigest()

PARTES = ("entregar_ver_y_comprobar", "plazos_sustitucion_y_reabierta", "vencimiento_automatico", "caducidad_y_caidas", "sin_parar_el_portal", "parada_a_medias")


async def quieto(a, cliente, base, sesiones):
    """Los dos guardan en segundo plano: espera a que terminen Python y Rust."""
    for _ in range(300):
        st, r = await pedir_json(cliente, base, sesiones, "admin", "GET", "estado")
        assert st == 200, r
        if any(e["estado"] in ("arrancando", "copiando", "apagando", "creando") for e in r["escritorios"]):
            await asyncio.sleep(0.02)
            continue
        if (
            not a.servicio.ocupados
            and not any(a.uno(s) for s in PENDIENTE)
        ):
            return
        await asyncio.sleep(0.02)
    raise AssertionError((a.todos("SELECT * FROM maquinas_turno"), a.todos("SELECT id,estado,aviso FROM escritorios")))


async def pedir_json(cliente, url, sesiones, rol, metodo, ruta, datos=None):
    h = {"Origin": url}
    if rol:
        h["Cookie"] = "vdi_sesion=" + sesiones[rol]
    async with cliente.request(metodo, f"{url}/api/{ruta}", headers=h, json=datos) as r:
        cuerpo = await r.json() if metodo != "HEAD" else await r.read()
        return r.status, cuerpo


def sembrar_clase(a, sesiones, motor):
    a.hacer("INSERT INTO docencia VALUES(3,'A')")
    a.hacer("INSERT OR IGNORE INTO categorias VALUES('otra','Otra','')")
    for usuario, nombre, grupo, rol, cat in (
        ("luis", "Luis", "A", "alumno", "general"),
        ("otro", "Otro", "", "docente", "otra"),
        ("fuera", "Fuera", "B", "alumno", "otra"),
    ):
        i = a.crear_persona(usuario, nombre, grupo, rol, cat, cifrada="externa$$")[0]
        sesiones[usuario] = a.abrir_sesion(i)
    a.hacer("INSERT INTO docencia VALUES(6,'B')")
    motor.nuevo("vdi-e-g1.qcow2", "base-debian13xfce.qcow2", b"apuntes")
    motor.nuevo("vdi-e-d2.qcow2", dentro=b"datos", gib=5)
    motor.nuevo("vdi-e-vars.fd", dentro=b"efi")
    motor.nuevo("vdi-e2-g1.qcow2", "base-debian13xfce.qcow2", b"de luis")
    a.hacer(
        """INSERT INTO escritorios(id,nombre,dueno,creador,plantilla,uuid,volumen,ram,cpu,red,estado,creado,
           disco2,disco2_gb,nvram,firmware,tpm)
           VALUES('e','PC Ana',4,4,'debian13xfce','u-e','vdi-e-g1.qcow2',1024,1,'aislada','listo',1,
           'vdi-e-d2.qcow2',5,'vdi-e-vars.fd','uefi',1)"""
    )
    a.hacer(
        """INSERT INTO escritorios(id,nombre,dueno,creador,plantilla,uuid,volumen,ram,cpu,red,estado,creado)
           VALUES('e2','PC Luis',5,5,'debian13xfce','u-e2','vdi-e2-g1.qcow2',1024,1,'aislada','apagado',2)"""
    )
    motor.vivos.add("u-e")
    motor.uso["vdi-e-g1.qcow2"] = "u-e"


def parte_entregas(a):
    return next(p for p in a.servicio.partes if p.__class__.__module__.endswith(".entregas"))


def escribir_discos(datos, mapa):
    carpeta = datos / "discos-de-prueba"
    carpeta.mkdir(exist_ok=True)
    for nombre, bytes_ in mapa.items():
        (carpeta / nombre).write_bytes(bytes_)


async def entregar_ver_y_comprobar(cliente):
    motor = Falso()
    sesiones_extra = {}

    def preparar(a):
        sembrar_clase(a, sesiones_extra, motor)
        a.hacer(
            """INSERT INTO maquinas_pedidas(id,titulo,detalle,autor,tipo,valor,para,categoria,creado,limite)
               VALUES('000000000001','Servidor web','Incluye nginx',3,'grupo','general/A','A','general',10,?)""",
            time.time() + 3600,
        )

    async with portales(preparar, motor) as (a, original, datos, sesiones):
        sesiones.update(sesiones_extra)
        parte_entregas(a).t.copiar = lambda o, n: motor.nuevo(n, dentro=motor.dentro[o])
        escribir_discos(
            datos,
            {
                "vdi-e-g1.qcow2": b"apuntes",
                "vdi-e-d2.qcow2": b"datos",
                "vdi-e-vars.fd": b"efi",
                "vdi-e2-g1.qcow2": b"de luis",
            },
        )
        async with rust(datos) as base:
            # Permisos de GET / HEAD /api/entregas/{id} en los 4 roles + docente ajeno
            for metodo in ("GET", "HEAD"):
                for rol, cod in (("alumno", 403), ("otro", 404), ("docente", 200), ("gestor", 200), ("admin", 200)):
                    py = await pedir_json(cliente, original, sesiones, rol, metodo, "entregas/000000000001")
                    rs = await pedir_json(cliente, base, sesiones, rol, metodo, "entregas/000000000001")
                    assert py == rs and py[0] == cod, (metodo, rol, py, rs)

            # Casos denegados en POST /api/entregas/{id}/entregar
            for rol, qid, eid in (
                ("fuera", "000000000001", "e"),
                ("luis", "000000000001", "e"),
                ("alumno", "000000000000", "e"),
                ("alumno", "000000000001", "noexiste"),
            ):
                await igual(cliente, original, base, sesiones, rol, "POST", f"entregas/{qid}/entregar", {"escritorio": eid}, 404)

            # Entrega real con máquina en marcha, dos discos y UEFI
            await igual(cliente, original, base, sesiones, "alumno", "POST", "entregas/000000000001/entregar", {"escritorio": "e"}, 202)
            await quieto(a, cliente, base, sesiones)

            # La máquina vuelve a estar encendida
            for url in (original, base):
                st, est = await pedir_json(cliente, url, sesiones, "alumno", "GET", "estado")
                assert st == 200
                pc = next(x for x in est["escritorios"] if x["id"] == "e")
                assert pc["estado"] == "listo", (url, pc)

            # Detalle de la entrega coincide y tiene la misma huella SHA-256
            esperada = total_huella([("disco", b"apuntes"), ("disco2", b"datos"), ("nvram", b"efi")])
            py_det = (await pedir_json(cliente, original, sesiones, "docente", "GET", "entregas/000000000001"))[1]
            rs_det = (await pedir_json(cliente, base, sesiones, "docente", "GET", "entregas/000000000001"))[1]
            assert py_det["dias"] == rs_det["dias"] == 90
            assert len(py_det["personas"]) == len(rs_det["personas"]) == 2
            f_py = next(x for x in py_det["personas"] if x["persona"] == 4)
            f_rs = next(x for x in rs_det["personas"] if x["persona"] == 4)
            for f in (f_py, f_rs):
                en = f["entrega"]
                assert en["huella"] == esperada, en
                assert [h["que"] for h in en["huellas"]] == ["disco", "segundo disco", "arranque UEFI"]
                assert en["como"] == "a_tiempo" and en["numero"] == 1 and en["tpm"] is True
                assert en["ocupado"] > 0 and en["bytes"] > 0 and en["copia"] is None
                assert "disco" not in en
            assert next(x for x in rs_det["personas"] if x["persona"] == 5)["entrega"] is None

            # Estado por rol: docente+, alumnado, y ajenos
            for rol, n in (("docente", 1), ("gestor", 1), ("admin", 1), ("alumno", 1), ("luis", 1), ("otro", 0), ("fuera", 0)):
                st, est = await pedir_json(cliente, base, sesiones, rol, "GET", "estado")
                assert st == 200 and len(est["entregas"]) == n, (rol, est.get("entregas"))
                if rol in ("docente", "gestor", "admin", "otro"):
                    assert est["entregas_dias"] == 90
                else:
                    assert "entregas_dias" not in est

            # Abrir copia: aparece en GET /api/entregas/{id} y en GET /api/estado
            mid_py, mid_rs = f_py["entrega"]["id"], f_rs["entrega"]["id"]
            st, copia_rs = await pedir_json(cliente, base, sesiones, "docente", "POST", f"entregas/maquinas/{mid_rs}/abrir", {})
            assert st == 202
            det_con_copia = (await pedir_json(cliente, base, sesiones, "docente", "GET", "entregas/000000000001"))[1]
            f_copia = next(x for x in det_con_copia["personas"] if x["persona"] == 4)["entrega"]["copia"]
            assert f_copia["id"] == copia_rs["id"] and f_copia["red"] == "aislada", f_copia
            est_doc = (await pedir_json(cliente, base, sesiones, "docente", "GET", "estado"))[1]
            assert next(x for x in est_doc["escritorios"] if x["id"] == copia_rs["id"])["entrega"] == mid_rs

            # Comprobar huella intacta (permisos + respuesta)
            for rol, cod in (("alumno", 403), ("otro", 404)):
                st1, _ = await pedir_json(cliente, original, sesiones, rol, "POST", f"entregas/maquinas/{mid_py}/comprobar", {})
                st2, _ = await pedir_json(cliente, base, sesiones, rol, "POST", f"entregas/maquinas/{mid_rs}/comprobar", {})
                assert st1 == st2 == cod, (rol, st1, st2)
            c_py = await pedir_json(cliente, original, sesiones, "docente", "POST", f"entregas/maquinas/{mid_py}/comprobar", {})
            c_rs = await pedir_json(cliente, base, sesiones, "docente", "POST", f"entregas/maquinas/{mid_rs}/comprobar", {})
            assert c_py == c_rs == (200, {"igual": True, "huella": esperada}), (c_py, c_rs)

            # Alterar el disco nvram entregado: comprobar detecta NO COINCIDE
            nv_py = a.uno("SELECT nvram FROM maquinas_entregadas WHERE id=?", mid_py)["nvram"]
            motor.dentro[nv_py] = b"tocado"
            nv_rs = f"vdi-e-e{mid_rs}-vars.fd"
            (datos / "discos-de-prueba" / nv_rs).write_bytes(b"tocado")
            esperada_mal = total_huella([("disco", b"apuntes"), ("disco2", b"datos"), ("nvram", b"tocado")])
            c_py2 = await pedir_json(cliente, original, sesiones, "docente", "POST", f"entregas/maquinas/{mid_py}/comprobar", {})
            c_rs2 = await pedir_json(cliente, base, sesiones, "docente", "POST", f"entregas/maquinas/{mid_rs}/comprobar", {})
            assert c_py2 == c_rs2 == (200, {"igual": False, "huella": esperada_mal}), (c_py2, c_rs2)

        with closing(sqlite3.connect(datos / "portal.db")) as db:
            regs = [r[0] for r in db.execute("SELECT que FROM registro ORDER BY rowid")]
            assert any("no ha cambiado" in r for r in regs), regs
            assert any("NO COINCIDE" in r for r in regs), regs
            assert not db.execute("PRAGMA foreign_key_check").fetchall()


async def plazos_sustitucion_y_reabierta(cliente):
    motor = Falso()
    sesiones_extra = {}

    def preparar(a):
        sembrar_clase(a, sesiones_extra, motor)
        a.hacer("UPDATE escritorios SET estado='apagado'")
        motor.vivos.clear()
        ahora = time.time()
        # q1: repetir=1, futuro; q2: repetir=0, futuro; q3: vencida sin tardias; q4: vencida con tardias
        for qid, titulo, lim, tardias, repetir in (
            ("000000000001", "Repite", ahora + 3600, 0, 1),
            ("000000000002", "Una vez", ahora + 3600, 0, 0),
            ("000000000003", "Sin tardias", ahora - 60, 0, 1),
            ("000000000004", "Con tardias", ahora - 60, 1, 1),
        ):
            a.hacer(
                """INSERT INTO maquinas_pedidas(id,titulo,autor,tipo,valor,para,categoria,creado,limite,tardias,repetir)
                   VALUES(?,?,3,'grupo','general/A','A','general',1,?,?,?)""",
                qid, titulo, lim, tardias, repetir,
            )
        # Despliegue y su entrega (para comprobar filtro por despliegue)
        a.hacer("INSERT INTO despliegues(id,nombre,dueno,categoria,creado,visible) VALUES('d1','Redes',3,'general',1,1)")
        a.hacer(
            """INSERT INTO escritorios(id,nombre,dueno,creador,plantilla,uuid,volumen,ram,cpu,red,estado,creado,despliegue)
               VALUES('ed','PC Red',4,3,'debian13xfce','u-ed','vdi-ed-g1.qcow2',1024,1,'aislada','apagado',3,'d1')"""
        )
        motor.nuevo("vdi-ed-g1.qcow2", "base-debian13xfce.qcow2", b"red")
        a.hacer(
            """INSERT INTO maquinas_pedidas(id,titulo,autor,tipo,valor,para,categoria,creado,limite)
               VALUES('000000000005','Del despliegue',3,'despliegue','d1','Redes','general',1,?)""",
            ahora + 3600,
        )

    async with portales(preparar, motor) as (a, original, datos, sesiones):
        sesiones.update(sesiones_extra)
        parte_entregas(a).t.copiar = lambda o, n: motor.nuevo(n, dentro=motor.dentro[o])
        escribir_discos(
            datos,
            {
                "vdi-e-g1.qcow2": b"v1",
                "vdi-e-d2.qcow2": b"d2",
                "vdi-e-vars.fd": b"nv",
                "vdi-ed-g1.qcow2": b"red",
            },
        )
        motor.dentro["vdi-e-g1.qcow2"] = b"v1"
        motor.dentro["vdi-e-d2.qcow2"] = b"d2"
        motor.dentro["vdi-e-vars.fd"] = b"nv"
        async with rust(datos) as base:
            # 1) Sustitución conservando comentario y devuelta, y borrando disco anterior
            await igual(cliente, original, base, sesiones, "alumno", "POST", "entregas/000000000001/entregar", {"escritorio": "e"}, 202)
            await quieto(a, cliente, base, sesiones)
            d1_py = next(x for x in (await pedir_json(cliente, original, sesiones, "docente", "GET", "entregas/000000000001"))[1]["personas"] if x["persona"] == 4)["entrega"]
            d1_rs = next(x for x in (await pedir_json(cliente, base, sesiones, "docente", "GET", "entregas/000000000001"))[1]["personas"] if x["persona"] == 4)["entrega"]
            viejo_disco = f"vdi-e-e{d1_rs['id']}.qcow2"
            assert (datos / "discos-de-prueba" / viejo_disco).is_file()

            # Docente devuelve con comentario (sin reabrir aún)
            for url, mid in ((original, d1_py["id"]), (base, d1_rs["id"])):
                st, _ = await pedir_json(cliente, url, sesiones, "docente", "POST", f"entregas/maquinas/{mid}/devolver", {"comentario": "Mejora el cortafuegos"})
                assert st == 200

            # Cambia el disco y vuelve a entregar
            motor.dentro["vdi-e-g1.qcow2"] = b"v2"
            (datos / "discos-de-prueba" / "vdi-e-g1.qcow2").write_bytes(b"v2")
            await igual(cliente, original, base, sesiones, "alumno", "POST", "entregas/000000000001/entregar", {"escritorio": "e"}, 202)
            await quieto(a, cliente, base, sesiones)
            d2_py = next(x for x in (await pedir_json(cliente, original, sesiones, "docente", "GET", "entregas/000000000001"))[1]["personas"] if x["persona"] == 4)["entrega"]
            d2_rs = next(x for x in (await pedir_json(cliente, base, sesiones, "docente", "GET", "entregas/000000000001"))[1]["personas"] if x["persona"] == 4)["entrega"]
            for d2 in (d2_py, d2_rs):
                assert d2["numero"] == 2 and d2["comentario"] == "Mejora el cortafuegos" and d2["devuelta"] is not None, d2
            assert d2_py["huella"] == d2_rs["huella"] != d1_rs["huella"]
            assert not (datos / "discos-de-prueba" / viejo_disco).exists()

            # 2) repetir=0: segunda entrega denegada; luego reabrir permite volver a entregar como "reabierta"
            await igual(cliente, original, base, sesiones, "alumno", "POST", "entregas/000000000002/entregar", {"escritorio": "e"}, 202)
            await quieto(a, cliente, base, sesiones)
            await igual(cliente, original, base, sesiones, "alumno", "POST", "entregas/000000000002/entregar", {"escritorio": "e"}, 409)
            m2_py = next(x for x in (await pedir_json(cliente, original, sesiones, "docente", "GET", "entregas/000000000002"))[1]["personas"] if x["persona"] == 4)["entrega"]["id"]
            m2_rs = next(x for x in (await pedir_json(cliente, base, sesiones, "docente", "GET", "entregas/000000000002"))[1]["personas"] if x["persona"] == 4)["entrega"]["id"]
            for url, mid in ((original, m2_py), (base, m2_rs)):
                st, _ = await pedir_json(cliente, url, sesiones, "docente", "POST", f"entregas/maquinas/{mid}/devolver", {"comentario": "Falta el DNS", "reabrir": True})
                assert st == 200
            # Alumna ve pega="" y el comentario en /api/estado
            est_al = (await pedir_json(cliente, base, sesiones, "alumno", "GET", "estado"))[1]
            q2_al = next(x for x in est_al["entregas"] if x["id"] == "000000000002")
            assert q2_al["pega"] == "" and q2_al["entrega"]["comentario"] == "Falta el DNS", q2_al
            await igual(cliente, original, base, sesiones, "alumno", "POST", "entregas/000000000002/entregar", {"escritorio": "e"}, 202)
            await quieto(a, cliente, base, sesiones)
            r2_py = next(x for x in (await pedir_json(cliente, original, sesiones, "docente", "GET", "entregas/000000000002"))[1]["personas"] if x["persona"] == 4)["entrega"]
            r2_rs = next(x for x in (await pedir_json(cliente, base, sesiones, "docente", "GET", "entregas/000000000002"))[1]["personas"] if x["persona"] == 4)["entrega"]
            for r2 in (r2_py, r2_rs):
                assert (r2["como"], r2["numero"], r2["reabierta"], r2["comentario"]) == ("reabierta", 2, False, "Falta el DNS"), r2
            await igual(cliente, original, base, sesiones, "alumno", "POST", "entregas/000000000002/entregar", {"escritorio": "e"}, 409)

            # 3) Plazo vencido: sin tardías (409) y con tardías (202 como "tarde", segunda 409)
            await igual(cliente, original, base, sesiones, "alumno", "POST", "entregas/000000000003/entregar", {"escritorio": "e"}, 409)
            await igual(cliente, original, base, sesiones, "alumno", "POST", "entregas/000000000004/entregar", {"escritorio": "e"}, 202)
            await quieto(a, cliente, base, sesiones)
            t_py = next(x for x in (await pedir_json(cliente, original, sesiones, "docente", "GET", "entregas/000000000004"))[1]["personas"] if x["persona"] == 4)["entrega"]
            t_rs = next(x for x in (await pedir_json(cliente, base, sesiones, "docente", "GET", "entregas/000000000004"))[1]["personas"] if x["persona"] == 4)["entrega"]
            assert t_py["como"] == t_rs["como"] == "tarde"
            await igual(cliente, original, base, sesiones, "alumno", "POST", "entregas/000000000004/entregar", {"escritorio": "e"}, 409)

            # 4) Entrega de despliegue: solo acepta escritorio de ese despliegue
            await igual(cliente, original, base, sesiones, "alumno", "POST", "entregas/000000000005/entregar", {"escritorio": "e"}, 404)
            await igual(cliente, original, base, sesiones, "alumno", "POST", "entregas/000000000005/entregar", {"escritorio": "ed"}, 202)
            await quieto(a, cliente, base, sesiones)

        # 5) Rollback si falla registro: nada queda en maquinas_turno ni en maquinas_entregadas
        with closing(sqlite3.connect(datos / "portal.db")) as db:
            db.execute("DELETE FROM maquinas_entregadas WHERE pedida='000000000005'")
            db.executescript("CREATE TRIGGER rechazo BEFORE INSERT ON registro WHEN NEW.que LIKE 'Entrega su máquina%' BEGIN SELECT RAISE(ABORT,'fallo'); END")
        async with rust(datos) as base:
            st, _ = await pedir_json(cliente, base, sesiones, "alumno", "POST", "entregas/000000000005/entregar", {"escritorio": "ed"})
            assert st == 500, st
        with closing(sqlite3.connect(datos / "portal.db")) as db:
            assert not db.execute("SELECT * FROM maquinas_turno WHERE pedida='000000000005'").fetchall()
            assert not db.execute("SELECT * FROM maquinas_entregadas WHERE pedida='000000000005'").fetchall()


async def vencimiento_automatico(cliente):
    motor = Falso()
    sesiones_extra = {}
    limite = time.time() - 5

    def preparar(a):
        sembrar_clase(a, sesiones_extra, motor)
        # Ana tiene 1 escritorio parado, Luis tiene 1 encendido, Eva tiene 2 (no se adivina)
        eva = a.crear_persona("eva", "Eva", "A", "alumno", "general", cifrada="externa$$")[0]
        sesiones_extra["eva"] = a.abrir_sesion(eva)
        a.hacer("UPDATE escritorios SET estado='apagado',disco2='',disco2_gb=0,nvram='',firmware='bios',tpm=0 WHERE id='e'")
        a.hacer("UPDATE escritorios SET estado='listo' WHERE id='e2'")
        motor.vivos.clear()
        motor.vivos.add("u-e2")
        motor.uso["vdi-e2-g1.qcow2"] = "u-e2"
        for eid, nom in (("e3a", "Eva 1"), ("e3b", "Eva 2")):
            vol = f"vdi-{eid}-g1.qcow2"
            motor.nuevo(vol, "base-debian13xfce.qcow2", b"eva")
            a.hacer(
                """INSERT INTO escritorios(id,nombre,dueno,creador,plantilla,uuid,volumen,ram,cpu,red,estado,creado)
                   VALUES(?,?,?,?,'debian13xfce',?,?,1024,1,'aislada','apagado',5)""",
                eid, nom, eva, eva, "u-" + eid, vol,
            )
        a.hacer(
            """INSERT INTO maquinas_pedidas(id,titulo,autor,tipo,valor,para,categoria,creado,limite,recoger)
               VALUES('000000000010','Sin recoger',3,'grupo','general/A','A','general',1,?,0),
                     ('000000000011','Recoge sola',3,'grupo','general/A','A','general',1,?,1)""",
            limite, limite,
        )

    async with portales(preparar, motor) as (a, original, datos, sesiones):
        sesiones.update(sesiones_extra)
        escribir_discos(datos, {"vdi-e-g1.qcow2": b"de ana", "vdi-e2-g1.qcow2": b"de luis"})
        motor.dentro["vdi-e-g1.qcow2"] = b"de ana"
        async with rust(datos) as base:
            # Antes de que pase la tarea de 2s, encender el escritorio parado ya se bloquea
            r = await igual(cliente, original, base, sesiones, "alumno", "POST", "escritorios/e/encender", {}, 409)
            assert "Se está guardando" in r["error"], r

            # Esperar a que vigilar_entregas (y la tarea de Python) recojan las entregas
            for _ in range(80):
                st, det = await pedir_json(cliente, base, sesiones, "docente", "GET", "entregas/000000000011")
                assert st == 200
                ana = next(x for x in det["personas"] if x["persona"] == 4)
                luis = next(x for x in det["personas"] if x["persona"] == 5)
                if ana["entrega"] and luis["entrega"]:
                    break
                await asyncio.sleep(0.1)
            else:
                raise AssertionError(det)
            await quieto(a, cliente, base, sesiones)

            for persona, esperado in ((4, b"de ana"), (5, b"de luis")):
                fila = next(x for x in det["personas"] if x["persona"] == persona)
                en = fila["entrega"]
                assert en["por"] == "limite" and en["como"] == "al_acabar"
                assert abs(en["solicitada"] - limite) < 0.01 and en["congelada"] > limite
                assert en["huella"] == total_huella([("disco", esperado)]), en

            eva_fila = next(x for x in det["personas"] if x["usuario"] == "eva")
            assert eva_fila["entrega"] is None and "Tiene 2 escritorios y no eligió" in eva_fila["aviso"], eva_fila

            # La que tiene recoger=0 no guardó nada
            det_no = (await pedir_json(cliente, base, sesiones, "docente", "GET", "entregas/000000000010"))[1]
            assert all(x["entrega"] is None for x in det_no["personas"])

            # Luis vuelve a tener su máquina en marcha; Ana puede encender la suya y tiene el mensaje
            est_luis = (await pedir_json(cliente, base, sesiones, "luis", "GET", "estado"))[1]
            assert next(x for x in est_luis["escritorios"] if x["id"] == "e2")["estado"] == "listo"
            st, _ = await pedir_json(cliente, base, sesiones, "alumno", "POST", "escritorios/e/encender", {})
            assert st == 200
            est_ana = (await pedir_json(cliente, base, sesiones, "alumno", "GET", "estado"))[1]
            assert any("se ha guardado tu máquina" in m["texto"] for m in est_ana["mensajes"]), est_ana["mensajes"]

        with closing(sqlite3.connect(datos / "portal.db")) as db:
            assert db.execute("SELECT cerrada FROM maquinas_pedidas WHERE id='000000000011'").fetchone() == (1,)
            regs = [r[0] for r in db.execute("SELECT que FROM registro")]
            assert any("guarda 2 máquinas de quien no ha entregado" in r for r in regs), regs


async def caducidad_y_caidas(cliente):
    motor = Falso()
    sesiones_extra = {}
    viejo = time.time() - 200 * DIA

    def preparar(a):
        sembrar_clase(a, sesiones_extra, motor)
        a.hacer("UPDATE escritorios SET estado='copiando',disco2='',disco2_gb=0,nvram='',firmware='bios',tpm=0 WHERE id IN('e','e2')")
        motor.vivos.clear()
        eq = json.dumps(dict(plantilla="Base", so="linux", firmware="bios", tpm=0, disco_bus="virtio", tarjeta_red="virtio", video="vga", ram=1024, cpu=1, disco2_gb=0))
        a.hacer(
            """INSERT INTO maquinas_pedidas(id,titulo,autor,tipo,valor,para,categoria,creado,limite)
               VALUES('000000000020','Vieja',3,'grupo','general/A','A','general',1,?),
                     ('000000000021','Recupera',3,'grupo','general/A','A','general',1,?)""",
            viejo, time.time() + 3600,
        )
        a.hacer(
            """INSERT INTO maquinas_entregadas(id,pedida,persona,nombre,usuario,grupo,escritorio,escritorio_nombre,
               disco,equipo,por,solicitada,congelada,viva,huella,huellas,bytes)
               VALUES('0000000000aa','000000000020',4,'Alumno','alumno','A','e','PC Ana',
               'vdi-caduca',?,'alumno',?,?,0,'hh','{}',100)""",
            eq, viejo, viejo,
        )
        # Dos turnos tras caída: uno agotado (intentos=3), otro recuperable (intentos=1, viva=1)
        a.hacer(
            """INSERT INTO maquinas_turno(pedida,persona,escritorio,por,solicitada,viva,intentos,aviso)
               VALUES('000000000021',4,'e','alumno',100,0,3,''),
                     ('000000000021',5,'e2','alumno',101,1,1,'')"""
        )
        # Dos copias abiertas paradas: una olvidada (>6h) y otra reciente
        a.hacer(
            """INSERT INTO escritorios(id,nombre,dueno,creador,plantilla,uuid,volumen,ram,cpu,red,estado,creado,entrega,temporal)
               VALUES('olv','Copia vieja',3,3,'sin-plantilla','u-olv','vdi-olv-g1.qcow2',1024,1,'aislada','apagado',?,'0000000000aa',1),
                     ('rec','Copia nueva',3,3,'sin-plantilla','u-rec','vdi-rec-g1.qcow2',1024,1,'aislada','apagado',?,'0000000000aa',1)""",
            time.time() - 7 * 3600, time.time() - 60,
        )

    async with portales(preparar, motor) as (_, _, datos, sesiones):
        sesiones.update(sesiones_extra)
        escribir_discos(
            datos,
            {
                "vdi-caduca": b"vieja",
                "vdi-e-g1.qcow2": b"ana",
                "vdi-e2-g1.qcow2": b"luis",
                "vdi-olv-g1.qcow2": b"olv",
                "vdi-rec-g1.qcow2": b"rec",
            },
        )
        # 1) Primer arranque: retomar marca intentos>=3; vigilar recupera intentos=1, avisa caducidad y borra copia olvidada
        async with rust(datos) as base:
            # Inmediatamente al arrancar, Ana ya puede encender su escritorio (intentos>=3 dejó de bloquear)
            st, _ = await pedir_json(cliente, base, sesiones, "alumno", "POST", "escritorios/e/encender", {})
            assert st == 200, st

            # Esperar barrido (2s)
            for _ in range(80):
                st, det = await pedir_json(cliente, base, sesiones, "docente", "GET", "entregas/000000000021")
                assert st == 200
                luis = next(x for x in det["personas"] if x["persona"] == 5)
                ana = next(x for x in det["personas"] if x["persona"] == 4)
                est_doc = (await pedir_json(cliente, base, sesiones, "docente", "GET", "estado"))[1]
                ids_e = {x["id"] for x in est_doc["escritorios"]}
                if luis["entrega"] and "olv" not in ids_e:
                    break
                await asyncio.sleep(0.1)
            else:
                raise AssertionError((det, ids_e))

            assert ana["entrega"] is None and "varias veces" in ana["aviso"], ana
            assert luis["entrega"]["solicitada"] == 101 and luis["entrega"]["huella"] == total_huella([("disco", b"luis")])
            assert "rec" in ids_e and "olv" not in ids_e
            # Luis tenía viva=1: vuelve a estar en marcha
            est_luis = (await pedir_json(cliente, base, sesiones, "luis", "GET", "estado"))[1]
            assert next(x for x in est_luis["escritorios"] if x["id"] == "e2")["estado"] == "listo"

            # La entrega vieja recibe aviso primero (no se borra todavía) y se_borra queda a +7 días
            vieja_res = next(x for x in est_doc["entregas"] if x["id"] == "000000000020")
            assert abs(vieja_res["se_borra"] - (time.time() + AVISO)) < 15, vieja_res
            assert (datos / "discos-de-prueba" / "vdi-caduca").is_file()

            # Alargar con conservar=True limpia avisada
            st, _ = await pedir_json(cliente, base, sesiones, "docente", "POST", "entregas/000000000020/editar", {"conservar": True})
            assert st == 200

        with closing(sqlite3.connect(datos / "portal.db")) as db:
            assert db.execute("SELECT avisada,borrada FROM maquinas_entregadas WHERE id='0000000000aa'").fetchone() == (None, None)
            assert not db.execute("SELECT 1 FROM papelera WHERE objeto='olv'").fetchall()
            # Simular que ya pasó la semana desde el aviso
            db.execute("UPDATE maquinas_pedidas SET conservar=? WHERE id='000000000020'", (viejo,))
            db.execute("UPDATE maquinas_entregadas SET avisada=? WHERE id='0000000000aa'", (time.time() - AVISO - 5,))
            db.commit()

        # 2) Segundo arranque: ahora caduca y borra el disco, conservando el recibo
        async with rust(datos) as base:
            for _ in range(80):
                st, rec = await pedir_json(cliente, base, sesiones, "alumno", "GET", "entregas/maquinas/0000000000aa")
                assert st == 200
                if rec["borrada"] is not None:
                    break
                await asyncio.sleep(0.1)
            else:
                raise AssertionError(rec)
            assert rec["se_borra"] is None and rec["huella"] == "hh"
            st, _ = await pedir_json(cliente, base, sesiones, "docente", "POST", "entregas/maquinas/0000000000aa/comprobar", {})
            assert st == 409

        with closing(sqlite3.connect(datos / "portal.db")) as db:
            assert not (datos / "discos-de-prueba" / "vdi-caduca").exists()
            assert not db.execute("SELECT * FROM sobrantes WHERE volumen='vdi-caduca'").fetchall()
            regs = [r[0] for r in db.execute("SELECT que FROM registro")]
            assert any("Acaba el tiempo que se guarda «Vieja»: borra 1 máquinas entregadas" in r for r in regs), regs


async def parada_a_medias(cliente):
    """Solo Rust: que estaba en marcha queda apuntado aunque la parada no llegue a confirmarse, como si el portal cayera a la mitad."""
    motor = Falso()
    sesiones_extra = {}

    def preparar(a):
        sembrar_clase(a, sesiones_extra, motor)
        a.hacer("UPDATE escritorios SET disco2='',disco2_gb=0,nvram='',firmware='bios',tpm=0 WHERE id='e'")
        a.hacer(
            """INSERT INTO maquinas_pedidas(id,titulo,autor,tipo,valor,para,categoria,creado,limite)
               VALUES('000000000031','A medias',3,'grupo','general/A','A','general',1,?)""",
            time.time() + 3600,
        )

    async with portales(preparar, motor) as (_, _, datos, sesiones):
        sesiones.update(sesiones_extra)
        async with rust(datos):
            pass                                    # crea las tablas que solo tiene Rust
        with closing(sqlite3.connect(datos / "portal.db")) as db, db:
            # Todo lo que hace la transacción de parar se deshace, igual que si no llegara a acabar.
            db.execute("CREATE TRIGGER corte BEFORE UPDATE OF estado ON escritorios WHEN NEW.estado='copiando' BEGIN SELECT RAISE(ABORT,'corte'); END")
        async with rust(datos) as base:
            st, r = await pedir_json(cliente, base, sesiones, "alumno", "POST", "entregas/000000000031/entregar", {"escritorio": "e"})
            assert st in (200, 202), (st, r)
            for _ in range(2000):
                r = (await pedir_json(cliente, base, sesiones, "docente", "GET", "entregas/000000000031"))[1]
                if next(x for x in r["personas"] if x["persona"] == 4)["aviso"]:
                    break
                await asyncio.sleep(0.01)
        with closing(sqlite3.connect(datos / "portal.db")) as db:
            assert db.execute("SELECT viva FROM maquinas_turno WHERE pedida='000000000031'").fetchall() == [(1,)]


async def sin_parar_el_portal(cliente):
    """Solo Rust: copiar una máquina grande no para el portal, lo que se copia no se borra, un fallo se explica y un corte se retoma."""
    motor = Falso()
    sesiones_extra = {}
    grande = bytes(range(256)) * (48 << 12)     # 48 MB

    def preparar(a):
        sembrar_clase(a, sesiones_extra, motor)
        a.hacer("UPDATE escritorios SET disco2='',disco2_gb=0,nvram='',firmware='bios',tpm=0 WHERE id='e'")
        a.hacer(
            """INSERT INTO maquinas_pedidas(id,titulo,autor,tipo,valor,para,categoria,creado,limite)
               VALUES('000000000030','Grande',3,'grupo','general/A','A','general',1,?)""",
            time.time() + 3600,
        )

    async with portales(preparar, motor) as (_, _, datos, sesiones):
        sesiones.update(sesiones_extra)
        discos = datos / "discos-de-prueba"
        escribir_discos(datos, {"vdi-e-g1.qcow2": grande, "vdi-e2-g1.qcow2": b"luis"})
        (discos / "vdi-e2-g1.qcow2").chmod(0)

        def base_dice(sql):
            """Solo con el portal parado: mientras funciona, la base es suya."""
            with closing(sqlite3.connect(datos / "portal.db")) as db:
                return db.execute(sql).fetchall()

        def copias(de="e"):
            return [x.name for x in discos.iterdir() if x.name.startswith(f"vdi-{de}-e")]

        async def espera(f, que):
            for _ in range(2000):
                if r := await f():
                    return r
                await asyncio.sleep(0.01)
            raise AssertionError(que)

        async def pide(base, rol, metodo, ruta, d=None):
            return await pedir_json(cliente, base, sesiones, rol, metodo, ruta, d)

        async def pc(base, rol):
            """El único escritorio de esa persona."""
            st, r = await pide(base, rol, "GET", "estado")
            assert st == 200, r
            return r["escritorios"][0]

        async def ficha(base, persona):
            r = (await pide(base, "docente", "GET", "entregas/000000000030"))[1]
            return next(x for x in r["personas"] if x["persona"] == persona)

        # Se mata a media copia: al pedirle que pare, una copia corta aún puede acabar antes de salir.
        async with rust(datos, de_golpe=True) as base:
            st, r = await pide(base, "alumno", "POST", "entregas/000000000030/entregar", {"escritorio": "e"})
            assert st in (200, 202), (st, r)

            async def empieza():
                return copias()
            await espera(empieza, "empieza a copiar")
            for _ in range(3):
                t = time.monotonic()
                e = await pc(base, "alumno")
                assert time.monotonic() - t < 1, "el portal se para mientras copia"
            st, r = await pide(base, "alumno", "POST", "escritorios/e/encender", {})
            assert st == 409, r
            assert e["estado"] == (await pc(base, "alumno"))["estado"] == "copiando", "la copia ha acabado antes de mirar"
        # Se ha cortado a medias: lo que se escribía está apuntado para borrarlo y no hay entrega.
        assert not base_dice("SELECT 1 FROM maquinas_entregadas") and base_dice("SELECT volumen FROM sobrantes") == [(copias()[0],)]
        cortada = copias()
        async with rust(datos) as base:
            async def acaba():
                return (await ficha(base, 4))["entrega"]
            en = await espera(acaba, "se retoma")
            assert en["huella"] == total_huella([("disco", grande)])
            assert (await pc(base, "alumno"))["estado"] == "listo", "vuelve a encenderse"
            # La de Luis no se puede leer: se le dice, su escritorio queda como estaba y no hay restos.
            st, r = await pide(base, "luis", "POST", "entregas/000000000030/entregar", {"escritorio": "e2"})
            assert st in (200, 202), (st, r)

            async def falla():
                return (await ficha(base, 5))["aviso"]
            fallo = "No se ha podido guardar la máquina. El escritorio está como estaba."
            assert await espera(falla, "avisa del fallo") == fallo
            e = await pc(base, "luis")
            assert (e["estado"], e["aviso"]) == ("apagado", fallo) and not (await ficha(base, 5))["entrega"] and not copias("e2")
            # Arreglado, se puede volver a entregar.
            (discos / "vdi-e2-g1.qcow2").chmod(0o600)
            st, r = await pide(base, "luis", "POST", "entregas/000000000030/entregar", {"escritorio": "e2"})
            assert st in (200, 202), (st, r)

            async def otra():
                return (await ficha(base, 5))["entrega"]
            await espera(otra, "segunda vez")
        buenas = {x for x, in base_dice("SELECT disco FROM maquinas_entregadas")}
        assert len(buenas) == 2 and buenas <= {*copias(), *copias("e2")}
        # De la copia cortada se encarga la limpieza de cada minuto: sigue apuntada o ya no está.
        assert {*copias(), *copias("e2")} - buenas <= {x for x, in base_dice("SELECT volumen FROM sobrantes")} <= {*cortada}


async def principal():
    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as cliente:
        await asyncio.gather(*(globals()[x](cliente) for x in sys.argv[2:] or PARTES))


if __name__ == "__main__":
    asyncio.run(principal())
