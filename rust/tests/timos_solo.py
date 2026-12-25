"""Prueba del laboratorio de timos en modo solo (Rust). No depende de Python para estas rutas."""
import asyncio
import json
import sys
import tempfile
from pathlib import Path

import aiohttp
from solo_base import rust

BASE = Path("/root/timos")


async def _pedir(cliente, base, sesion, metodo, ruta, datos=None, raw=False):
    h = {"Origin": base}
    if sesion:
        h["Cookie"] = f"vdi_sesion={sesion}"
    async with cliente.request(metodo, base + "/api/" + ruta, headers=h, json=datos) as r:
        if raw:
            return r.status, dict(r.headers), await r.text()
        try:
            body = await r.json()
        except Exception:
            body = await r.text()
        return r.status, dict(r.headers), body


async def probar():
    with tempfile.TemporaryDirectory() as tmp:
        datos = Path(tmp) / "datos"
        datos.mkdir()
        sys.path.insert(0, str(BASE))
        import hashlib
        from vdi import almacen

        db = almacen.Almacen(str(datos / "vdi.db"))
        import time

        ahora = time.time()
        # Crear personas: admin, docente cat A, alumno A1 (grupo 1A), alumno A2 (grupo 1B), docente cat B, alumno B1
        def add_persona(pid, usuario, nombre, rol, cat="", grupo=""):
            db.db.execute(
                "INSERT INTO personas(id,usuario,nombre,clave,rol,grupo,categoria,creado) VALUES(?,?,?,'x',?,?,?,?)",
                (pid, usuario, nombre, rol, grupo, cat, ahora),
            )
            ficha = f"ficha-{usuario}-{pid}"
            db.db.execute(
                "INSERT INTO sesiones(huella,persona,caduca) VALUES(?,?,?)",
                (hashlib.sha256(ficha.encode()).hexdigest(), pid, ahora + 86400),
            )
            return ficha

        s_admin = add_persona(1, "admin", "Admin", "admin", "", "")
        s_doc_a = add_persona(2, "doca", "Docente A", "docente", "catA", "")
        s_alu_a1 = add_persona(3, "alua1", "Alumna A1", "alumno", "catA", "1A")
        s_alu_a2 = add_persona(4, "alua2", "Alumno A2", "alumno", "catA", "1B")
        s_doc_b = add_persona(5, "docb", "Docente B", "docente", "catB", "")
        s_alu_b1 = add_persona(6, "alub1", "Alumno B1", "alumno", "catB", "1A")
        db.db.execute("INSERT INTO docencia(persona,grupo) VALUES(2,'1A'),(2,'1B'),(5,'1A')")
        db.db.execute("PRAGMA application_id=1347768404")  # PUPT
        db.db.commit()
        db.db.close()

        # En modo solo Rust usa portal.db dentro de datos/
        (datos / "vdi.db").rename(datos / "portal.db")

        async with rust(datos) as base, aiohttp.ClientSession() as cli:
            # 1. Catálogo: alumno denegado (403), docente permitido (200)
            st, _, _ = await _pedir(cli, base, s_alu_a1, "GET", "timos/escenarios")
            assert st == 403, f"alumno vio escenarios: {st}"
            st, _, cat = await _pedir(cli, base, s_doc_a, "GET", "timos/escenarios")
            assert st == 200 and len(cat["escenarios"]) == 2 and len(cat["senales"]) >= 6, cat

            # 2. Validación de creación: escenario inválido, alumno de otra categoría
            st, _, _ = await _pedir(cli, base, s_doc_a, "POST", "timos/sesiones", {
                "titulo": "Mal escenario", "escenario": "no-existe"
            })
            assert st == 400, st
            st, _, _ = await _pedir(cli, base, s_doc_a, "POST", "timos/sesiones", {
                "titulo": "Intento otra cat", "escenario": "oficina-basico", "personas": [6]
            })
            assert st == 404, f"docA pudo asignar alumno B1: {st}"

            # 3. Alumno no puede crear sesión
            st, _, _ = await _pedir(cli, base, s_alu_a1, "POST", "timos/sesiones", {
                "titulo": "No", "escenario": "oficina-basico"
            })
            assert st == 403, st

            # 4. Crear sesión para grupo 1A (solo entra alua1 en catA)
            st, _, cr = await _pedir(cli, base, s_doc_a, "POST", "timos/sesiones", {
                "titulo": "Práctica 1", "escenario": "oficina-basico", "grupo": "1A", "nota": "Revisa cabeceras"
            })
            assert st == 201 and cr["alumnos"] == 1, (st, cr)
            sid = cr["id"]

            # 5. Aislamiento: alua2, docb y alub1 ven 404
            for quien in (s_alu_a2, s_doc_b, s_alu_b1):
                st, _, _ = await _pedir(cli, base, quien, "GET", f"timos/sesiones/{sid}")
                assert st == 404, f"acceso indebido: {st}"
                st, _, lista = await _pedir(cli, base, quien, "GET", "timos/sesiones")
                assert st == 200 and lista == [], lista

            # 6. Admin sí la ve
            st, _, det_admin = await _pedir(cli, base, s_admin, "GET", f"timos/sesiones/{sid}")
            assert st == 200 and "es_timo" in det_admin["correos"][0], det_admin

            # 7. Alumno no ve solución antes de que se muestre
            st, _, det_a = await _pedir(cli, base, s_alu_a1, "GET", f"timos/sesiones/{sid}")
            assert st == 200 and len(det_a["correos"]) == 4
            assert all("es_timo" not in c and "explicacion" not in c and "pista" not in c for c in det_a["correos"])

            # 8. Descarga segura en texto plano defangado
            st, cab, txt = await _pedir(cli, base, s_alu_a1, "GET", f"timos/sesiones/{sid}/correos/paquete-retenido/archivo", raw=True)
            assert st == 200, st
            assert "text/plain" in cab.get("Content-Type", ""), cab
            assert "attachment" in cab.get("Content-Disposition", ""), cab
            assert cab.get("X-Content-Type-Options") == "nosniff", cab
            assert "no-store" in cab.get("Cache-Control", ""), cab
            assert "https://" not in txt and "http://" not in txt, txt
            assert "hxxps://" in txt and "[.]" in txt and "[@]" in txt, txt

            # 9. Respuesta inválida rechazada; respuesta válida guardada
            st, _, _ = await _pedir(cli, base, s_alu_a1, "POST", f"timos/sesiones/{sid}/correos/paquete-retenido/responder", {
                "veredicto": "talvez"
            })
            assert st == 400, st
            st, _, _ = await _pedir(cli, base, s_alu_a1, "POST", f"timos/sesiones/{sid}/correos/paquete-retenido/responder", {
                "veredicto": "timo", "senales": ["inventada"]
            })
            assert st == 400, st
            st, _, _ = await _pedir(cli, base, s_alu_a1, "POST", f"timos/sesiones/{sid}/correos/paquete-retenido/responder", {
                "veredicto": "timo", "senales": ["remitente_falso", "spf_falla", "dominio_parecido"], "explicacion": "Dominio falso"
            })
            assert st == 200, st
            st, _, _ = await _pedir(cli, base, s_alu_a1, "POST", f"timos/sesiones/{sid}/correos/factura-papeleria/responder", {
                "veredicto": "timo", "senales": ["urgencia"]
            })
            assert st == 200, st

            # 10. Pedir pista registra uso y devuelve pista
            st, _, pi = await _pedir(cli, base, s_alu_a1, "POST", f"timos/sesiones/{sid}/correos/paquete-retenido/pista", {})
            assert st == 200 and pi["pista"], pi

            # 11. Resultados docentes (no anónimo)
            st, _, res = await _pedir(cli, base, s_doc_a, "GET", f"timos/sesiones/{sid}/resultados")
            assert st == 200 and res["participacion"] == {"total": 1, "con_respuestas": 1}, res
            p1 = next(x for x in res["por_correo"] if x["id"] == "paquete-retenido")
            assert p1["aciertos"] == 1 and p1["pistas"] == 1, p1
            f1 = next(x for x in res["por_correo"] if x["id"] == "factura-papeleria")
            assert f1["falsos_positivos"] == 1, f1
            assert len(res["personas"]) == 1 and res["personas"][0]["aciertos"] == 1, res

            # 12. Estado de solución 0 -> 1 -> 2
            st, _, so = await _pedir(cli, base, s_doc_a, "POST", f"timos/sesiones/{sid}/solucion", {"mostrar": True})
            assert st == 200 and so["solucion"] == 1, so
            st, _, det_a = await _pedir(cli, base, s_alu_a1, "GET", f"timos/sesiones/{sid}")
            assert st == 200 and det_a["correos"][0]["es_timo"] is True
            # No se puede cambiar respuesta con solución mostrada
            st, _, _ = await _pedir(cli, base, s_alu_a1, "POST", f"timos/sesiones/{sid}/correos/factura-papeleria/responder", {
                "veredicto": "legitimo"
            })
            assert st == 409, st
            # Ocultar tras mostrar -> solucion=2: oculta para alumno y sigue cerrada
            st, _, so = await _pedir(cli, base, s_doc_a, "POST", f"timos/sesiones/{sid}/solucion", {"mostrar": False})
            assert st == 200 and so["solucion"] == 2, so
            st, _, det_a = await _pedir(cli, base, s_alu_a1, "GET", f"timos/sesiones/{sid}")
            assert st == 200 and all("es_timo" not in c for c in det_a["correos"])
            st, _, _ = await _pedir(cli, base, s_alu_a1, "POST", f"timos/sesiones/{sid}/correos/factura-papeleria/responder", {
                "veredicto": "legitimo"
            })
            assert st == 409, st

            # 13. Sesión anónima no devuelve lista de personas
            st, _, cr2 = await _pedir(cli, base, s_doc_a, "POST", "timos/sesiones", {
                "titulo": "Anónima", "escenario": "fraude-avanzado", "anonimo": True
            })
            assert st == 201 and cr2["alumnos"] == 2, (st, cr2)
            sid2 = cr2["id"]
            st, _, res2 = await _pedir(cli, base, s_doc_a, "GET", f"timos/sesiones/{sid2}/resultados")
            assert st == 200 and "personas" not in res2, res2

            # 14. Borrado denegado a alumno y docente B; permitido a docente A
            st, _, _ = await _pedir(cli, base, s_alu_a1, "DELETE", f"timos/sesiones/{sid}")
            assert st == 403, st
            st, _, _ = await _pedir(cli, base, s_doc_b, "DELETE", f"timos/sesiones/{sid}")
            assert st == 404, st
            st, _, _ = await _pedir(cli, base, s_doc_a, "DELETE", f"timos/sesiones/{sid}")
            assert st == 200, st
            st, _, _ = await _pedir(cli, base, s_doc_a, "GET", f"timos/sesiones/{sid}")
            assert st == 404, st

    print("timos_solo: OK")


if __name__ == "__main__":
    asyncio.run(probar())
