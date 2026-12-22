"""Pruebas de la parte «windows» con motor, almacén y agente simulados. Uso: python -m unittest pruebas.test_windows"""
import asyncio, base64, hashlib, json, re, struct, time, unittest
from unittest import mock
from vdi import archivos, iso, windows
from vdi.almacen import Problema
from vdi.archivos import Mudo
from vdi.partes import windows as parte
from pruebas import test_equipos as eq, test_portal as base

EXE = b"MZ controladores de mentira" * 1000


def leer_iso(d, joliet=True):
    """{nombre: contenido} leyendo la imagen como lo haría un sistema: descriptor, raíz y registros."""
    sector = 17 if joliet else 16
    v = d[sector * 2048:(sector + 1) * 2048]
    assert v[1:6] == b"CD001" and v[0] == (2 if joliet else 1)
    donde, largo = struct.unpack("<I", v[158:162])[0], struct.unpack("<I", v[166:170])[0]
    raiz, res, p = d[donde * 2048:donde * 2048 + largo], {}, 0
    while p < len(raiz):
        n = raiz[p]
        if not n:
            p = (p // 2048 + 1) * 2048
            continue
        r = raiz[p:p + n]; p += n
        nombre = r[33:33 + r[32]]
        if nombre in (b"\0", b"\1"): continue
        s, t = struct.unpack("<I", r[2:6])[0], struct.unpack("<I", r[10:14])[0]
        res[nombre.decode("utf-16-be" if joliet else "ascii")] = d[s * 2048:s * 2048 + t]
    return res


class Iso(unittest.TestCase):
    def test_se_lee_lo_escrito(self):
        a = {"Preparar este Windows.cmd": b"hola" * 700, "vacío.txt": b"", **{f"un archivo de nombre largo {i}.txt": bytes([i]) * i for i in range(90)}}
        d = iso.crear("Preparar Windows", a, 1e9)
        self.assertEqual(leer_iso(d), a)
        self.assertEqual(sorted(leer_iso(d, False).values()), sorted(a.values()))
        self.assertEqual(len(leer_iso(d, False)), len(a))                       # nombres cortos sin repetir
        self.assertTrue(all(re.fullmatch(r"[A-Z0-9_]{1,8}\.[A-Z0-9_]{0,3};1", n) for n in leer_iso(d, False)))
        self.assertEqual(struct.unpack("<I", d[16 * 2048 + 80:16 * 2048 + 84])[0] * 2048, len(d))
        self.assertEqual(d, iso.crear("Preparar Windows", a, 1e9))
        self.assertIsNone(eq.equipos.reconocer("iso", d[:40960], len(d)))

    def test_nombres_imposibles(self):
        for n in ("a/b", "x" * 65, "", "a:b"):
            with self.assertRaises(AssertionError): iso.crear("X", {n: b""})


class Cd(unittest.TestCase):
    def test_contenido(self):
        d = leer_iso(windows.imagen(EXE))
        self.assertEqual(d["virtio-win-guest-tools.exe"], EXE)
        self.assertTrue(d["preparar.ps1"].startswith(b"\xef\xbb\xbf"))           # sin la marca, PowerShell 5 lee mal las tildes
        for n in ("Preparar este Windows.cmd", "Deshacer la preparación.cmd"):
            self.assertNotIn(b"ARGUMENTO", d[n]); self.assertNotIn(b"\n", d[n].replace(b"\r\n", b""))
        self.assertIn(b"-Deshacer", d["Deshacer la preparación.cmd"]); self.assertNotIn(b"-Deshacer", d["Preparar este Windows.cmd"])

    def test_todo_lo_que_se_cambia_se_puede_deshacer(self):
        g = (windows.AQUI / "preparar.ps1").read_text(encoding="utf-8")
        self.assertEqual(g.count("Poner $x[0] $x[1] $x[2]"), 1)
        self.assertEqual(len(re.findall(r"^\s*Poner ", g, re.M)), 0)            # solo se escribe en el registro lo de la lista, que es lo que se guarda


class Agente(windows.Invitado):
    """Sin máquina: guarda lo que se le pide."""
    def __init__(self, *r): self.pide, self.r, self.fin, self.sigue = [], list(r), float("inf"), lambda: True
    def ga(self, o, espera=15, **a):
        if o == "guest-exec": self.pide.append(a); return {"pid": 1}
        c, s = self.r.pop(0); return {"exited": True, "exitcode": c, "out-data": base64.b64encode(s).decode()}


def guion_de(a): return base64.b64decode(a["arg"][-1]).decode("utf-16-le")
def datos_de(a): return json.loads(base64.b64decode(a["input-data"]))


class Dentro(unittest.TestCase):
    def test_los_datos_no_se_pegan_al_guion(self):
        malo = "x'; Remove-Item C:\\ -Recurse #"
        a = Agente((0, b"")); a.guion(archivos.CARPETAS, "/C:/t", malo)
        self.assertNotIn(malo, guion_de(a.pide[0])); self.assertEqual(datos_de(a.pide[0]), ["/C:/t", malo])

    def test_cada_guion_tiene_su_version(self):
        for g in (archivos.PREPARA, archivos.CARPETAS, archivos.COLOCA, archivos.LISTA, archivos.QUITA): self.assertIn(g, windows.IGUAL)
        with self.assertRaisesRegex(Problema, "Windows"): Agente().guion("echo hola")
        for g in (*windows.IGUAL.values(), (windows.AQUI / "generalizar.ps1").read_text(encoding="utf-8")):
            self.assertLess(len(windows._codificado(windows.ENTRADA + g)), 30000)       # una línea de órdenes de Windows no admite más de 32 767

    def test_rutas(self):
        visto = []
        with mock.patch.object(archivos.Invitado, "ga", lambda s, o, e=15, **a: visto.append(a.get("path"))):
            i = Agente(); f = windows.Invitado.ga
            f(i, "guest-file-open", path="/C:/a/b.txt", mode="rb"); f(i, "guest-file-open", path="/home/x", mode="rb")
        self.assertEqual(visto, ["C:/a/b.txt", "/home/x"])

    def test_listo(self):
        def con(sale, cod=0):
            m = mock.Mock(); m.orden = lambda *a: (cod, sale); return windows.listo(m, "u")
        linea = b"    %s    REG_DWORD    0x%d\r\n"
        self.assertTrue(con(linea % (b"SystemSetupInProgress", 0) + linea % (b"OOBEInProgress", 0)))
        self.assertFalse(con(linea % (b"SystemSetupInProgress", 0) + linea % (b"OOBEInProgress", 1)))
        self.assertFalse(con(linea % (b"SystemSetupInProgress", 1)))
        self.assertFalse(con(b"")); self.assertFalse(con(linea % (b"SystemSetupInProgress", 0), 1))

    def test_generalizar(self):
        for r, bien in (((0, b""), True), ((10, b""), "BitLocker"), ((12, b""), "sysprep"), ((77, b""), "sysprep")):
            a = Agente(r)
            with mock.patch.object(windows, "Invitado", lambda *x: a):
                if bien is True: windows.generalizar(None, "u")
                else:
                    with self.assertRaisesRegex(Problema, bien): windows.generalizar(None, "u")
        def mudo(*a): raise Mudo()
        with mock.patch.object(windows, "Invitado", mudo), self.assertRaisesRegex(Problema, "parado|contesta"): windows.generalizar(None, "u")


class Windows(eq.Equipos):
    """Hereda el montaje, no las pruebas."""
    async def abrir(self):
        c = dict(windows.CONTROLADORES, tam=len(EXE), huella=hashlib.sha256(EXE).hexdigest())
        mock.patch.object(windows, "CONTROLADORES", c).start()
        mock.patch.object(parte, "AVISO", 0).start()
        self.dentro = {}                                    # uuid: {marca, listo}
        mock.patch.object(windows, "marca", lambda m, u: self.dentro.get(u, {}).get("marca")).start()
        mock.patch.object(windows, "listo", lambda m, u: self.dentro.get(u, {}).get("listo", False)).start()
        self.teclas = []
        mock.patch.object(windows, "tecla", lambda m, u: self.teclas.append(u)).start()
        mock.patch.object(parte, "CADENCIA", 0.001).start()
        await super().abrir()
        self.w = self.p.por_nombre["windows"]

    async def con_cd(self):
        await self.configurar()
        s, d = await self.put(self.admin, "windows/controladores", EXE)
        self.assertEqual(s, 200, d)
        return await self.medio()

    async def windows(self, **x):
        return await self.nuevo(**{**dict(so="win11", medio=self.iso, ram=4096, cpu=2, encender=True), **x})

    async def preparado(self):
        self.iso = await self.con_cd()
        i = await self.windows(); u = self.p.a.escritorio(i)["uuid"]
        self.dentro[u] = {"marca": {"disco": True, "remoto": True, "cifrado": False, "usuario": "profe"}, "listo": True}
        for _ in range(12):
            await self.w.tarea(); await self.p.s.conciliar(); await asyncio.sleep(0.01)
        e = await self.hasta(i, "listo")
        self.assertEqual(e["windows"], "preparado")
        return i, u

    # Controladores
    async def test_solo_el_archivo_exacto(self):
        await self.configurar()
        for malo in (EXE[:-1], EXE + b"x", b"x" + EXE[1:]):
            s, d = await self.put(self.admin, "windows/controladores", malo)
            self.assertEqual(s, 415, d); self.assertIn("virtio-win-guest-tools.exe", d["error"])
        self.assertEqual(list(self.w.casa.iterdir()), [])
        self.assertIsNone(self.w.cd())

    async def test_cd_montado_y_compartido(self):
        await self.con_cd()
        m = self.w.cd()
        self.assertEqual(leer_iso(bytes(self.t.v[m["volumen"]]))["virtio-win-guest-tools.exe"], EXE)
        self.assertEqual(self.p.a.todos("SELECT con, valor FROM compartido WHERE objeto=?", m["id"]), [{"con": "rol", "valor": "docente"}])
        await self.w.montar()
        self.assertEqual(self.w.cd()["id"], m["id"])                    # sin cambios no se rehace

    async def test_version_nueva_del_cd(self):
        self.iso = await self.con_cd()
        i = await self.windows(encender=False)
        viejo = self.w.cd()
        with mock.patch.object(windows, "imagen", lambda d: iso.crear("Otro", {"a": d}, 0)): await self.w.montar()
        nuevo = self.w.cd()
        self.assertNotEqual(viejo["id"], nuevo["id"])
        self.assertIn(nuevo["id"], [x["medio"] for x in self.p.a.todos("SELECT medio FROM escritorio_medios WHERE escritorio=?", i)])
        self.assertIsNone(self.p.a.uno("SELECT 1 FROM medios WHERE id=?", viejo["id"]))

    async def test_descarga_que_falla_se_dice(self):
        await self.configurar()
        with mock.patch.object(parte.descarga, "abrir", side_effect=Problema("Sin red.")):
            self.assertEqual((await self.ped(self.admin, "POST", "windows/controladores", {}))[0], 202); await self.w.bajando
        self.assertEqual((await self.ped(self.admin, "GET", "estado"))[1]["windows"]["fallo"], "Sin red.")

    async def test_permisos(self):
        await self.configurar()
        c, _ = await self.alumno_listo("ana")
        self.assertEqual((await self.ped(c, "POST", "windows/controladores", {}))[0], 403)
        self.assertEqual((await self.put(c, "windows/controladores", EXE))[0], 403)

    # De recién instalado a preparado
    async def test_el_cd_va_conectado_y_tambien_como_disco(self):
        self.iso = await self.con_cd()
        i = await self.windows()
        d = self.m.ultimo.findall("devices/disk")
        virtio = [x for x in d if x.find("target").get("bus") == "virtio"]
        self.assertEqual(len(virtio), 1); self.assertIsNotNone(virtio[0].find("readonly")); self.assertIn("-medio-", virtio[0].find("source").get("file"))
        self.assertEqual(sum(x.get("device") == "cdrom" for x in d), 2)
        s, d = await self.ped(self.admin, "GET", "windows/" + i); self.assertEqual((s, d), (200, {"paso": "", "cd": True}))
        linux = await self.nuevo(medio=self.iso, so="linux")
        self.assertEqual((await self.ped(self.admin, "GET", "windows/" + linux))[0], 404)
        self.assertFalse(self.w._con_cd(linux))

    async def test_pulsa_la_tecla_solo_con_el_disco_vacio(self):
        self.iso = await self.con_cd()
        i = await self.windows(); u = self.p.a.escritorio(i)["uuid"]
        for _ in range(100):
            await asyncio.sleep(0.005)
        self.assertEqual(self.teclas.count(u), parte.TECLAS)
        await self.ped(self.admin, "POST", f"escritorios/{i}/forzar", {}); await self.hasta(i, "apagado")
        self.teclas.clear(); self.m.dentro[self.p.a.escritorio(i)["volumen"]] = b"x" * 9 * 2**20
        await self.ped(self.admin, "POST", f"escritorios/{i}/encender", {}); await self.hasta(i, "listo"); await asyncio.sleep(0.05)
        self.assertEqual(self.teclas, [])

    async def test_pasa_a_virtio_solo(self):
        i, _ = await self.preparado()
        e = self.p.a.escritorio(i)
        self.assertEqual((e["disco_bus"], e["tarjeta_red"], e["video"]), ("virtio", "virtio", "virtio"))
        v = json.loads(e["visores"]); self.assertEqual((v["rdp"], v["rdp_usuario"]), (True, "profe"))
        self.assertFalse(self.w._con_cd(i))
        self.assertTrue(all(x.find("target").get("dev") != "vdp" for x in self.m.ultimo.findall("devices/disk")))

    async def test_si_no_arranca_con_virtio_vuelve(self):
        self.iso = await self.con_cd()
        i = await self.windows(); u = self.p.a.escritorio(i)["uuid"]
        self.dentro[u] = {"marca": {"disco": True, "remoto": False, "cifrado": False, "usuario": ""}, "listo": False}
        with mock.patch.object(parte, "PRUEBA", 0):
            for _ in range(20):
                await self.w.tarea(); await self.p.s.conciliar(); await asyncio.sleep(0.01)
        e = self.p.a.escritorio(i)
        self.assertEqual((e["disco_bus"], e["windows"]), ("sata", "preparado"))
        self.dentro[u]["listo"] = True
        self.assertIn("no arrancaba", (await self.hasta(i, "listo"))["aviso"])

    async def test_sin_disco_virtio_no_se_cambia_el_disco(self):
        self.iso = await self.con_cd()
        i = await self.windows(); u = self.p.a.escritorio(i)["uuid"]
        self.dentro[u] = {"marca": {"disco": False, "remoto": True, "cifrado": False, "usuario": ""}, "listo": True}
        for _ in range(12):
            await self.w.tarea(); await self.p.s.conciliar(); await asyncio.sleep(0.01)
        e = self.p.a.escritorio(i); self.assertEqual((e["disco_bus"], e["tarjeta_red"], e["windows"]), ("sata", "virtio", "preparado"))

    async def test_un_agente_mudo_no_deja_a_nadie_fuera(self):
        i, u = await self.preparado()
        self.dentro[u]["listo"] = False
        await self.ped(self.admin, "POST", f"escritorios/{i}/forzar", {}); await self.hasta(i, "apagado")
        await self.ped(self.admin, "POST", f"escritorios/{i}/encender", {})
        for _ in range(5): await self.p.s.conciliar(); await asyncio.sleep(0.01)
        self.assertEqual(self.p.a.escritorio(i)["estado"], "arrancando")
        self.p.s.desde[i] = time.monotonic() - parte.RENDIRSE - 1
        await self.hasta(i, "listo")

    # Plantillas
    async def test_sin_preparar_no_hay_plantilla(self):
        self.iso = await self.con_cd()
        i = await self.windows()
        s, d = await self.ped(self.admin, "POST", "plantillas", dict(escritorio=i, nombre="W"))
        self.assertEqual(s, 409); self.assertIn("preparar este Windows", d["error"])

    async def test_plantilla_y_copia(self):
        i, u = await self.preparado()
        hecho = []
        with mock.patch.object(windows, "generalizar", lambda m, x: hecho.append(x)):
            s, d = await self.ped(self.admin, "POST", "plantillas", dict(escritorio=i, nombre="Windows del aula")); self.assertEqual(s, 202, d)
            await self.hasta(i, "apagado")
        self.assertEqual(hecho, [u])
        t = self.p.a.uno("SELECT id FROM plantillas WHERE nombre='Windows del aula'")["id"]
        j = await self.nuevo(plantilla=t, so=None, ram=4096, cpu=2); e = self.p.a.escritorio(j)
        self.assertEqual((e["windows"], e["disco_bus"], e["so"]), ("preparado", "virtio", "win11"))
        self.assertEqual(json.loads(e["visores"])["rdp_usuario"], "profe")

    async def test_si_sysprep_falla_se_dice_y_no_hay_plantilla(self):
        i, _ = await self.preparado()
        with mock.patch.object(windows, "generalizar", side_effect=Problema("El disco está cifrado.")), self.assertLogs("vdi", "ERROR"):
            await self.ped(self.admin, "POST", "plantillas", dict(escritorio=i, nombre="W"))
            for _ in range(30): await self.p.s.conciliar(); await asyncio.sleep(0.01)
        e = await self.hasta(i, "listo")
        self.assertEqual(e["aviso"], "El disco está cifrado.")
        self.assertIsNone(self.p.a.uno("SELECT 1 FROM plantillas WHERE nombre='W'"))

    async def test_archivos_por_el_agente_de_windows(self):
        i, u = await self.preparado()
        with mock.patch.object(windows, "Invitado", lambda *a: "windows"), mock.patch.object(archivos, "Invitado", lambda *a: "linux"):
            self.assertEqual(windows.invitado(self.p.a, self.m, u), "windows")
            j = await self.nuevo(medio=self.iso, so="linux")
            self.assertEqual(windows.invitado(self.p.a, self.m, self.p.a.escritorio(j)["uuid"]), "linux")


for n in [n for n in dir(eq.Equipos) if n.startswith("test_")]:      # el montaje se hereda; sus pruebas ya se pasan allí
    setattr(Windows, n, None)
del base
if __name__ == "__main__":
    unittest.main()
