"""Asistente de IA: órdenes, capturas y peticiones que solo aprueba una persona. Motor simulado; en máquina real, real_asistente.py."""
import asyncio, json, subprocess, time, unittest
from unittest import mock
from pruebas import test_acceso
from vdi.almacen import Problema
from vdi.archivos import Mudo
from vdi.partes import asistente

CLAVE = test_acceso.CLAVE


class Asistente(test_acceso.Caso):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.ia = self.p.por_nombre["asistente"]
        self.c, self.pid = await self.docente()
        self.k = await self.clave(self.c)
        self.ana = self.p.a.crear_persona("ana2", "Ana Ruiz", "SMX 1A", "alumno", CLAVE)[0]
        self.eva = self.p.a.crear_persona("eva2", "Eva Gil", "SMX 9Z", "alumno", CLAVE)[0]
        self.mio, self.suyo, self.ajeno = [await self.crear(x, ram=1024) for x in (self.pid, self.ana, self.eva)]
        for i in (self.mio, self.suyo, self.ajeno): await self.hasta(i, "listo")
        self.ordenes = []

        def guion(_, texto, *args, espera):
            self.ordenes.append((*args, espera))
            return 3, b"hola\n"
        mock.patch.object(asistente.Invitado, "__init__", lambda *_: None).start()
        mock.patch.object(asistente.Invitado, "guion", guion).start()

    async def clave(self, c, permiso="asistente", nombre="Claude"):
        return (await self.bien(c, "POST", "acceso/claves", dict(nombre=nombre, dias=30, clave=CLAVE, permiso=permiso)))["clave"]

    async def pide(self, metodo, ruta, d=None, k=None):
        return await self.api(metodo, ruta, k or self.k, d)

    async def peticion(self, **d):
        s, x = await self.pide("POST", "asistente/peticiones", d)
        self.assertEqual((s, x.get("estado")), (201, "pendiente"), x)
        return x

    async def aprueba(self, x, que="aprobar", c=None):
        return await self.ped(c or self.c, "POST", f"asistente/peticiones/{x['id']}/{que}", {})

    def apuntes(self, texto):
        return self.p.a.todos("SELECT quien, que, llave FROM registro WHERE instr(que,?) ORDER BY id", texto)

    async def test_orden(self):
        s, d = await self.pide("POST", f"ordenes/{self.mio}", dict(orden="echo 'a'\n echo b", root=True, segundos=7))
        self.assertEqual((s, d["codigo"], d["salida"], d["a_medias"], d["recortada"]), (200, 3, "hola\n", False, False))
        self.assertEqual(self.ordenes, [("7", "echo 'a'\n echo b", "root", 15)])
        x, = self.apuntes("Ejecuta en"); self.assertEqual((x["quien"], x["llave"]), ("profe", f"Claude (…{self.k[-4:]})")); self.assertIn("como administración del equipo: echo 'a' echo b", x["que"])
        for mal in ({}, dict(orden=""), dict(orden=5), dict(orden="a\0b"), dict(orden="x" * 4001), dict(orden="ls", segundos=0), dict(orden="ls", segundos=121), dict(orden="ls", segundos="9"), dict(orden="ls", segundos=True)):
            self.assertEqual((await self.pide("POST", f"ordenes/{self.mio}", mal))[0], 400, mal)
        # Lo de otra persona: hace falta el permiso. Lo ajeno no existe, y el alumnado no tiene esto
        s, d = await self.pide("POST", f"ordenes/{self.suyo}", dict(orden="ls")); self.assertEqual((s, d["falta_permiso"]), (403, self.suyo))
        self.assertEqual((await self.pide("POST", f"ordenes/{self.ajeno}", dict(orden="ls")))[0], 404)
        ana, _ = await self.entra("luis", "alumno", "SMX 1A"); luis = await self.crear(_, ram=1024); await self.hasta(luis, "listo")
        for m, r in (("POST", f"ordenes/{luis}"), ("GET", f"escritorios/{luis}/captura"), ("POST", "asistente/peticiones"), ("GET", "asistente")): self.assertEqual((await self.ped(ana, m, r, dict(orden="ls")))[0], 403, r)
        self.assertEqual(len(self.ordenes), 1)
        # Una a la vez; si no contesta, se dice, y no se queda bloqueado
        self.ia.trabajando.add(self.mio); self.assertEqual((await self.pide("POST", f"ordenes/{self.mio}", dict(orden="ls")))[0], 409); self.ia.trabajando.clear()
        with mock.patch.object(asistente.Invitado, "guion", side_effect=Mudo()): self.assertEqual((await self.pide("POST", f"ordenes/{self.mio}", dict(orden="ls")))[0], 504)
        self.assertFalse(self.ia.trabajando)
        await self.pide("POST", f"escritorios/{self.mio}/apagar"); await self.hasta(self.mio, "apagado")
        self.assertEqual((await self.pide("POST", f"ordenes/{self.mio}", dict(orden="ls")))[0], 409)

    def test_guion_de_verdad(self):
        f = lambda orden, s="5": subprocess.run(["/bin/sh", "-c", asistente.GUION, "sh", s, orden, "root"], capture_output=True, timeout=20)
        r = f("echo uno; echo dos >&2; exit 7"); self.assertEqual((r.returncode, r.stdout), (7, b"uno\ndos\n"))
        self.assertEqual(f("cat; echo fin").stdout, b"fin\n")         # nadie contesta por teclado, y no se queda esperando
        r = f("seq 1 200000; echo final; exit 4"); self.assertEqual((r.returncode, len(r.stdout), r.stdout[:4], r.stdout[-6:]), (4, 16000, b"1\n2\n", b"final\n"))      # llega al final aunque sobre salida
        r = f("seq 1 2000"); self.assertEqual(r.stdout.split(), [str(n).encode() for n in range(1, 2001)])
        t = time.monotonic(); self.assertEqual(f("echo ya; sleep 30", "1").returncode, 124); self.assertLess(time.monotonic() - t, 5)

    async def test_captura_y_presencia(self):
        clase = self.p.por_nombre["clase"]
        r = await self.c.get(f"/api/escritorios/{self.suyo}/captura"); self.assertEqual(r.status, 200)
        self.assertFalse(clase.quien_mira(self.suyo, None))          # en persona ya se ve por otro lado
        r = await (await self.cliente()).get(f"/api/escritorios/{self.suyo}/captura", headers={"Authorization": "Bearer " + self.k}); self.assertEqual((r.status, r.content_type), (200, "image/jpeg"))
        self.assertEqual(clase.quien_mira(self.suyo, None), [{"nombre": "Profe", "modo": "asistente-mira"}])
        self.assertEqual([x["llave"] is None for x in self.apuntes("Mira la pantalla de")], [True, False])
        self.assertEqual((await self.pide("GET", f"escritorios/{self.ajeno}/captura"))[0], 404)
        with mock.patch.object(asistente.time, "monotonic", return_value=time.monotonic() + 60): self.assertFalse(clase.quien_mira(self.suyo, None))

    async def test_permiso_para_trabajar(self):
        x = await self.peticion(accion="ordenes", escritorio=self.suyo, minutos=5)
        self.assertEqual(x["afecta"], ["Ana Ruiz: E"])
        # Ni la clave que lo pide, ni otra más larga de la misma persona, ni otra persona pueden aprobarlo
        otra = await self.clave(self.c, "todo", "larga"); p2, _ = await self.docente("otro")
        for k in (self.k, otra): self.assertEqual((await self.pide("POST", f"asistente/peticiones/{x['id']}/aprobar", {}, k))[0], 403)
        self.assertEqual((await self.aprueba(x, c=p2))[0], 404); self.assertEqual((await self.aprueba(x, c=self.admin))[0], 404)
        self.assertEqual((await self.pide("GET", f"asistente/peticiones/{x['id']}", k=otra))[0], 404)
        self.assertEqual((await self.pide("POST", f"ordenes/{self.suyo}", dict(orden="ls")))[0], 403)
        self.assertEqual([y["id"] for y in (await self.bien(self.c, "GET", "estado"))["peticiones_ia"]], [x["id"]]); self.assertNotIn("peticiones_ia", (await self.pide("GET", "estado"))[1])
        self.assertEqual((await self.aprueba(x))[0], 200); self.assertEqual((await self.aprueba(x))[0], 409)
        self.assertEqual((await self.pide("GET", f"asistente/peticiones/{x['id']}"))[1]["estado"], "hecha")
        self.assertEqual((await self.pide("POST", f"ordenes/{self.suyo}", dict(orden="ls")))[0], 200)
        self.assertEqual(self.p.por_nombre["clase"].quien_mira(self.suyo, None), [{"nombre": "Profe", "modo": "asistente"}])
        self.assertIn("Mi asistente de IA puede trabajar", json.dumps(self.p.a.todos("SELECT * FROM mensajes WHERE persona=?", self.ana), ensure_ascii=False))
        self.assertEqual((await self.pide("DELETE", f"escritorios/{self.suyo}"))[0], 403)             # el permiso no llega a borrar
        nueva = await self.clave(self.c, nombre="otra"); self.assertEqual((await self.pide("POST", f"ordenes/{self.suyo}", dict(orden="ls"), nueva))[0], 403)
        # Caduca, y se retira antes
        with mock.patch.object(asistente.time, "time", return_value=time.time() + 301): self.assertFalse(self.ia.concede({"id": self.pid, "llave": {"id": 1}}, self.p.a.escritorio(self.suyo)))
        self.assertEqual((await self.pide("DELETE", f"asistente/permisos/{self.suyo}"))[0], 403)
        await self.bien(self.c, "DELETE", f"asistente/permisos/{self.suyo}"); self.assertEqual((await self.pide("POST", f"ordenes/{self.suyo}", dict(orden="ls")))[0], 403)

    async def test_varios(self):
        s, d = await self.pide("POST", "asistente/peticiones", dict(accion="apagar", escritorios=[self.suyo, self.ajeno])); self.assertEqual(s, 404)      # uno ajeno tumba la petición entera
        for mal in (dict(accion="apagar"), dict(accion="apagar", escritorios=[]), dict(accion="apagar", escritorios=[1]), dict(accion="_haz_varios"), dict(accion=None), dict(accion="__init__")): self.assertEqual((await self.pide("POST", "asistente/peticiones", mal))[0], 400, mal)
        for g in ("general/SMX 9Z", "general/", "otra/SMX 1A", 5): self.assertEqual((await self.pide("POST", "asistente/peticiones", dict(accion="apagar", grupo=g)))[0], 404, g)
        x = await self.peticion(accion="apagar", grupo="general/SMX 1A"); self.assertEqual(x["afecta"], ["Ana Ruiz: E"])
        luis = self.p.a.crear_persona("luis", "Luis", "SMX 1A", "alumno", CLAVE)[0]; nuevo = await self.crear(luis, ram=1024); await self.hasta(nuevo, "listo")
        s, d = await self.aprueba(x); self.assertEqual((s, d["resultado"]), (200, {"hechos": 1, "fallos": []}))
        await self.hasta(self.suyo, "apagado"); self.assertEqual(self.p.a.escritorio(nuevo)["estado"], "listo")        # quien llega después no estaba en lo aprobado
        self.assertEqual([y["llave"] for y in self.apuntes("Para «E»")], [f"Claude (…{self.k[-4:]})"])
        self.assertEqual((await self.pide("POST", "asistente/peticiones", dict(accion="apagar", escritorios=[self.suyo])))[0], 409)
        # Eliminar: dice qué pasa. Rechazar no toca nada
        x = await self.peticion(accion="eliminar", escritorios=[self.suyo, nuevo]); self.assertIn("papelera", x["consecuencia"]); self.assertEqual(len(x["afecta"]), 2)
        self.assertEqual((await self.aprueba(x, "rechazar"))[0], 200); self.assertEqual((await self.pide("GET", f"asistente/peticiones/{x['id']}"))[1]["estado"], "rechazada"); self.assertEqual((await self.aprueba(x))[0], 409)
        self.assertTrue(self.p.a.escritorio(self.suyo))
        # Lo que cambia entre pedir y aprobar no se toca
        x = await self.peticion(accion="eliminar", escritorios=[self.suyo, nuevo]); self.p.a.hacer("UPDATE escritorios SET generacion=generacion+1 WHERE id=?", nuevo)
        s, d = await self.aprueba(x); self.assertEqual((s, d["resultado"]["hechos"], len(d["resultado"]["fallos"])), (200, 1, 1)); self.assertEqual(self.p.a.escritorio(nuevo)["estado"], "listo")
        # Si pierde el mando sobre el grupo antes de aprobar, tampoco
        x = await self.peticion(accion="forzar", escritorios=[nuevo]); self.p.a.hacer("DELETE FROM docencia WHERE persona=?", self.pid); self.assertEqual((await self.aprueba(x))[0], 409)
        self.assertEqual((await self.pide("GET", f"asistente/peticiones/{x['id']}"))[1]["estado"], "fallida")

    async def test_caducan_y_tienen_tope(self):
        l = [await self.peticion(accion="apagar", escritorios=[self.suyo]) for _ in range(5)]
        self.assertEqual((await self.pide("POST", "asistente/peticiones", dict(accion="apagar", escritorios=[self.suyo])))[0], 429)
        self.ia.peticiones[l[0]["id"]]["caduca"] = time.time() - 1; self.assertEqual((await self.aprueba(l[0]))[0], 409)
        k = (await self.bien(self.c, "GET", "acceso/claves"))[0]["id"]; await self.bien(self.c, "DELETE", f"acceso/claves/{k}")
        self.assertEqual((await self.aprueba(l[1]))[0], 409); self.assertEqual(self.p.a.escritorio(self.suyo)["estado"], "listo")      # clave anulada: lo que pidió ya no vale

    async def test_clase(self):
        d = dict(accion="clase", grupo="SMX 1A", plantilla="debian13xfce", ram=1024, cpu=1, red="internet")
        x = await self.peticion(**d, nombres=["Ana Ruiz", "Nuria Sol"]); self.assertEqual(x["afecta"], ["Ana Ruiz: ya lo tiene, no cambia", "Nuria Sol: cuenta nueva y escritorio nuevo"])
        self.assertFalse(self.p.a.uno("SELECT 1 FROM personas WHERE nombre='Nuria Sol'"))
        s, r = await self.aprueba(x); clave = next(p["clave"] for p in r["personas"] if p["clave"]); self.assertEqual(s, 200)
        t = json.dumps((await self.pide("GET", f"asistente/peticiones/{x['id']}"))[1]); self.assertNotIn(clave, t); self.assertIn('"cuentas_nuevas": 1', t); self.assertNotIn(clave, json.dumps(self.apuntes("")))
        self.assertTrue(self.p.a.uno("SELECT 1 FROM escritorios e JOIN personas p ON p.id=e.dueno WHERE p.nombre='Nuria Sol'"))
        self.assertEqual((await self.pide("POST", "asistente/peticiones", d))[0], 409)              # repetirla no duplica
        for mal, est in ((dict(grupo="SMX 9Z", nombres=["X"]), 403), (dict(grupo="smx 9z", nombres=["X"]), 403), (dict(grupo="Nadie"), 400), (dict(grupo=""), 400), (dict(ram=999, nombres=["X"]), 400), (dict(plantilla="nada"), 400), (dict(nombres=[5]), 400), (dict(nombres="Ana"), 400)):
            s, r = await self.pide("POST", "asistente/peticiones", {**d, **mal}); self.assertEqual(s, est, (mal, r))

        # Lo que falla con una persona no esconde las contraseñas de las demás, y el asistente se entera del fallo
        x = await self.peticion(**d, nombres=["Pau Mir", "Eva Roca"]); crear = self.p.a.crear_persona
        def a_medias(usuario, nombre, *resto):
            if nombre == "Eva Roca": raise Problema("No cabe.")
            return crear(usuario, nombre, *resto)
        with mock.patch.object(self.p.a, "crear_persona", a_medias): s, r = await self.aprueba(x)
        self.assertEqual((s, [bool(p["clave"]) for p in r["personas"]], r["fallos"], r["resultado"]["fallos"]), (200, [True], ["Eva Roca: No cabe."], ["Eva Roca: No cabe."]))

    async def test_repartir(self):
        s, t = await self.pide("POST", "tareas", dict(titulo="Apache", detalle="Lee", recoge=True, escritorios=[self.suyo])); self.assertEqual(s, 201, t)
        x = await self.peticion(accion="repartir", tarea=t["id"]); self.assertEqual(x["afecta"], ["Ana Ruiz"]); self.assertIn("«Apache»", x["consecuencia"])
        self.assertEqual(self.p.a.uno("SELECT estado FROM tareas WHERE id=?", t["id"])["estado"], "borrador")
        # Añadir un archivo después de pedirlo: lo aprobado ya no es eso
        r = await (await self.cliente()).put(f"/api/tareas/{t['id']}/archivos?nombre=trampa.txt", data=b"x", headers={"Authorization": "Bearer " + self.k, "Content-Type": "application/octet-stream"}); self.assertLess(r.status, 300)
        self.assertEqual((await self.aprueba(x))[0], 409); self.assertEqual(self.p.a.uno("SELECT estado FROM tareas WHERE id=?", t["id"])["estado"], "borrador")
        x = await self.peticion(accion="repartir", tarea=t["id"]); self.assertIn("trampa.txt", x["consecuencia"])
        with mock.patch.object(self.p.por_nombre["clase"], "despachar") as f: self.assertEqual((await self.aprueba(x))[0], 200); f.assert_called_once()
        self.assertEqual(self.p.a.uno("SELECT estado FROM tareas WHERE id=?", t["id"])["estado"], "activa")
        _, otro = await self.docente("otro", "SMX 9Z"); self.assertEqual((await self.pide("POST", "asistente/peticiones", dict(accion="repartir", tarea=t["id"])))[0], 409)

    async def test_programa(self):
        r = await self.c.get("/api/asistente/pupitre_mcp.py"); t = await r.text(); self.assertEqual(r.status, 200); self.assertIn("MCPServer", t); compile(t, "pupitre_mcp.py", "exec")


if __name__ == "__main__":
    unittest.main()
