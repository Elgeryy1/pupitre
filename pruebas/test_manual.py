"""La ayuda dice la verdad: nombra botones y secciones que existen, cada pantalla tiene su página y el buscador entiende a la gente."""
import json, pathlib, re, shutil, subprocess, tempfile, unittest
from pruebas import test_acceso
from vdi import permisos, web
from vdi.partes import manual

RAIZ = pathlib.Path(__file__).resolve().parents[1]


def literales(texto, html=False):
    """Todo lo que la interfaz puede escribir, sin comentarios. Lo variable de una plantilla de JavaScript queda como «…»."""
    if html:
        return {x.strip() for x in re.findall(r">([^<>]+)<", texto) if x.strip()}
    res, n = set(), len(texto)

    def codigo(i):          # hasta la llave que cierra, o el final
        hondo, antes = 0, ""
        while i < n:
            c = texto[i]
            if texto.startswith("//", i) or texto.startswith("/*", i):
                fin = texto.find("\n" if texto[i + 1] == "/" else "*/", i)
                i = n if fin < 0 else fin + 1 + (texto[i + 1] == "*")
                continue
            if c == '"' or c == "'":
                m = re.compile(c + r"((?:[^\\\n" + c + r"]|\\.)*)" + c).match(texto, i)
                res.add(m[1])
                i = m.end()
                antes = c
                continue
            if c == "`":
                i = plantilla(i + 1)
                antes = c
                continue
            if c == "/" and (antes in "(,=:[!&|?{};>" or texto[:i].rstrip().endswith("return")):       # expresión regular, no división
                i = re.compile(r"/(?:[^\\/\[\n]|\\.|\[(?:[^\]\\]|\\.)*\])+/").match(texto, i).end()
                antes = "/"
                continue
            if c == "{":
                hondo += 1
            elif c == "}":
                if not hondo:
                    return i + 1
                hondo -= 1
            if not c.isspace():
                antes = c
            i += 1
        return i

    def plantilla(i):
        dicho = ""
        while texto[i] != "`":
            if texto.startswith("${", i):
                dicho += "…"
                i = codigo(i + 2)
            else:
                dicho += texto[i]
                i += 1
        res.add(dicho)
        return i + 1
    codigo(0)
    return res


def interfaz():
    res = set()
    for f in [*(RAIZ / "web").glob("*.js"), *(RAIZ / "web/partes").glob("*.js"), *(RAIZ / "web").glob("*.html")]:
        res |= literales(f.read_text("utf-8"), f.suffix == ".html")
    return res


def vistas():
    """Sección -> tipo de cuenta que la ve. Las que se esconden según lo que haya, como alumnado."""
    res = {"inicio": "alumno"}
    for f in [RAIZ / "web/app.js", *(RAIZ / "web/partes").glob("*.js")]:
        t = f.read_text("utf-8")
        for m in re.finditer(r'\{ id: "([a-z-]+)", titulo: "', t):
            rol = re.match(r'[^\n]*?\b(?:rol: "([a-z]+)"|get rol\(\))', t[m.start():])
            res[m[1]] = rol[1] or "alumno"
    return res


def marcas(p, clave, donde=("consigue", "pasos", "falla")):
    l = {"consigue": [p["consigue"]], "pasos": p["pasos"], "falla": [x for f in p["falla"] for x in (f["que"], f["haz"])]}
    return [x[clave] for d in donde for frase in l[d] for x in frase if isinstance(x, dict) and clave in x]


def dibujos():
    return set(re.findall(r"([a-z]+): \"M", (RAIZ / "web/dibujos.js").read_text("utf-8"))) | {"iniciar", "parar"}


def existe(b, hay):
    """[Crear … cuentas] vale si la interfaz escribe algo como «Crear …»: lo de los puntos lo pone el programa."""
    return b in hay or "…" in b and any(re.fullmatch(re.escape(x).replace("…", ".+"), b) for x in hay if "…" in x and len(x.partition("…")[0]) > 4)


def errores(p, hay, secciones, paginas):
    res = [f"no hay nada que se llame «{b}»" for b in marcas(p, "boton") if not existe(b, hay)]
    res += [f"no hay ningún dibujo «{x}»" for x in marcas(p, "dibujo") if x not in dibujos()]
    res += [f"no existe la sección «{s}»" for s in marcas(p, "seccion") + p["pantallas"] if s not in secciones and s != "consola"]
    res += [f"no existe la página «{x}»" for x in marcas(p, "pagina") if x not in paginas]
    res += [f"manda a «{s}», que no ve" for s in marcas(p, "seccion", ["pasos"]) if s in secciones and permisos.nivel(secciones[s]) > permisos.nivel(p["para"])]
    return res + [f"manda leer «{x}», que no puede" for x in marcas(p, "pagina") if x in paginas and permisos.nivel(paginas[x]["para"]) > permisos.nivel(p["para"])]


class Paginas(unittest.TestCase):
    def setUp(self):
        self.hay, self.secciones = interfaz(), vistas()

    def test_todas_se_leen(self):
        for d in manual.AYUDA.iterdir():
            for f in d.iterdir():
                with self.subTest(f"{d.name}/{f.name}"):
                    self.assertEqual(f.suffix, ".txt")
                    manual.leer(f.stem, f.read_text("utf-8"))
        self.assertGreaterEqual(len(manual.cargar("es")), 16)

    def test_quien_la_tiene_entre_las_suyas(self):
        t = "titulo: T\npara: %s\norden: 1\npantallas: inicio\npalabras: a\nconsigue: b\n\n1. A.\n\nSi falla\n- B: c."
        p = manual.leer("x", t % "docente admin")
        self.assertEqual((p["para"], p["tambien"]), ("docente", ["admin"]))
        for mal in ("", "jefe", "docente jefe"):
            with self.assertRaises(ValueError):
                manual.leer("x", t % mal)

    def test_nombran_lo_que_hay(self):
        for d in manual.AYUDA.iterdir():
            l = {p["id"]: p for p in manual.cargar(d.name)}
            for p in l.values():
                with self.subTest(f"{d.name}/{p['id']}"):
                    self.assertEqual(errores(p, self.hay, self.secciones, l), [])

    def test_se_entera_si_algo_cambia(self):
        p = manual.leer("x", "titulo: T\npara: alumno\norden: 1\npantallas: inicio\npalabras: a\nconsigue: b\n\n1. Pulsa [Teletransportar|cohete] en {marte} y mira @nada. Entra en {copias}.\n\nSi falla\n- No sale [Tampoco]: espera.")
        self.assertEqual(len(errores(p, self.hay, self.secciones, {})), 6)
        # Un botón que solo está en un comentario, o cuyo nombre cambia, deja de valer
        self.assertEqual(literales('// pulsa "Viejo"\nboton("Nuevo"); `Crear ${n === 1 ? "una" : `las ${n}`} ya`; `Suelto`'), {"Nuevo", "una", "las …", "Crear … ya", "Suelto"})
        self.assertNotIn("Teletransportar", self.hay)

    def test_cada_pantalla_tiene_su_pagina(self):
        self.assertGreater(len(self.secciones), 20)
        l = manual.cargar("es")
        for s, rol in {**self.secciones, "consola": "alumno"}.items():
            if s != "ayuda":
                self.assertTrue([p for p in l if s in p["pantallas"] and permisos.nivel(p["para"]) <= permisos.nivel(rol)], f"quien abre «{s}» no tiene ayuda")

    def test_sin_datos_de_nadie(self):
        for f in manual.AYUDA.rglob("*.txt"):
            self.assertNotRegex(f.read_text("utf-8"), r"https?://|\d+\.\d+\.\d+\.\d+|@[a-z]+\.[a-z]", f.name)

    def test_traduccion_a_medias(self):
        with tempfile.TemporaryDirectory() as t:
            t = pathlib.Path(t)
            shutil.copytree(manual.AYUDA / "es", t / "es")
            (t / "ca").mkdir()
            (t / "ca/lento.txt").write_text((t / "es/lento.txt").read_text("utf-8").replace("Se ve lento o no se oye", "Va lent o no se sent"), "utf-8")
            (t / "ca/roto.txt").write_text("titulo: sin nada más", "utf-8")
            with self.assertLogs("vdi", "ERROR"):
                l = {p["id"]: p["titulo"] for p in manual.cargar("ca", t)}
        self.assertEqual((l["lento"], l["roto"]), ("Va lent o no se sent", "He roto algo: volver atrás"))
        self.assertEqual(len(l), len(manual.cargar("es")))


BUSCA = {
    "alumno": {"se me ha ido la pantalla": "lento", "no va": "entrar", "no se oye": "lento", "NO SE OYÉ NADA": "lento", "he borrado una cosa": "roto", "contrasena": "entrar", "contrseña": "entrar", "entregar deberes": "entregar",
               "levantar la mano": "pedir-ayuda", "va lentisimo": "lento", "como hago la entrega": "entregar", "se ha quedado pillado": "lento", "quiero volver atras": "roto", "mi nota": "practica"},
    "docente": {"alumno no se acuerda de la contraseña": "contrasena", "pasar lista": "ver-clase", "que estan haciendo": "ver-clase", "mandar un pdf": "repartir", "instalar un programa para todos": "plantilla", "corregir examen": "practica-corregida",
                "crear clase": "primera-clase", "no queda memoria": "encendido", "apagar solo": "encendido", "windows": "windows", "no queda sitio": "disco"},
    "admin": {"backup": "copias", "no arranca": "no-arranca", "smtp": "acceso", "excel": "alta-curso", "disco lleno": "disco", "dos pantallas": "visores"}}


@unittest.skipUnless(shutil.which("node"), "hace falta node")
class Busca(unittest.TestCase):
    def test_como_habla_la_gente(self):
        l = manual.cargar("es")
        casos = [[rol, q, bien] for rol, x in BUSCA.items() for q, bien in x.items()]
        guion = """import { readFileSync } from "node:fs"; const { buscar } = await import(process.argv[1]); const { l, casos, roles } = JSON.parse(readFileSync(0, "utf-8"));
            console.log(JSON.stringify(casos.map(([rol, q]) => buscar(l.filter((p) => roles.indexOf(p.para) <= roles.indexOf(rol)).sort((a, b) => roles.indexOf(b.para) - roles.indexOf(a.para) || a.orden - b.orden), q).map((p) => p.id))));"""
        r = subprocess.run(["node", "--input-type=module", "-e", guion, (RAIZ / "web/partes/manual-busca.js").as_uri()], input=json.dumps({"l": l, "casos": [*casos, ["admin", "xyzzy", None], ["admin", "   ", None], ["alumno", "de la", None]], "roles": permisos.ROLES}).encode(), capture_output=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr.decode()[-800:])
        res = json.loads(r.stdout)
        self.assertEqual([(rol, q, x[:3]) for (rol, q, bien), x in zip(casos, res) if x[:1] != [bien]], [])
        self.assertEqual(res[len(casos):], [[], [], []])


class Servidor(test_acceso.Caso):
    async def estado_de(self, c):
        return (await self.bien(c, "GET", "estado"))["bienvenida"]

    async def test_cada_cual_lo_suyo(self):
        pr, _ = await self.docente()
        al, _ = await self.alumno_listo("ana")
        l = {n: (await self.bien(c, "GET", "manual"))["paginas"] for n, c in (("alumno", al), ("docente", pr), ("admin", self.admin))}
        self.assertEqual({p["para"] for p in l["alumno"]}, {"alumno"})
        self.assertEqual({p["para"] for p in l["docente"]}, {"alumno", "docente"})
        self.assertEqual(len(l["admin"]), len(manual.cargar("es")))
        for malo in ("../../vdi", "xx", "es%00", ""):
            self.assertEqual(len((await self.bien(al, "GET", "manual?idioma=" + malo))["paginas"]), len(l["alumno"]))
        nadie = await self.cliente()
        await self.mal(401, nadie, "GET", "manual")
        d = await self.bien(nadie, "GET", "manual/entrada")
        self.assertEqual(list(d), ["falla"])
        self.assertTrue(d["falla"])

    async def test_bienvenida_una_vez(self):
        al, pid = await self.alumno_listo("ana")
        self.assertTrue(await self.estado_de(al))
        self.assertTrue(await self.estado_de(self.admin))
        # Viendo como otra persona ni sale ni se puede cerrar por ella
        await self.bien(self.admin, "POST", f"personas/{pid}/ver-como")
        self.assertFalse(await self.estado_de(self.admin))
        await self.mal(403, self.admin, "POST", "manual/bienvenida", {})
        await self.bien(self.admin, "POST", "volver")
        for _ in range(2):
            await self.bien(al, "POST", "manual/bienvenida")
        self.assertFalse(await self.estado_de(al))
        self.assertTrue(await self.estado_de(self.admin))
        await self.mal(401, await self.cliente(), "POST", "manual/bienvenida", {})
        await self.bien(self.admin, "DELETE", f"personas/{pid}")
        await self.hasta_que(lambda: not self.p.a.uno("SELECT 1 FROM bienvenidas WHERE persona=?", pid))

    async def hasta_que(self, f):
        import asyncio
        for _ in range(200):
            if f():
                return
            await asyncio.sleep(.02)
        self.fail("no ha llegado a pasar")

    async def test_quien_ya_estaba(self):
        _, ana = await self.alumno_listo("ana")
        pep = (await self.bien(self.admin, "POST", "personas", dict(usuario="pep", nombre="Pep", grupo="", rol="docente")))["id"]
        self.p.a.hacer("DELETE FROM ajustes WHERE clave='bienvenida_desde'")
        await self.p.por_nombre["manual"].abrir()
        self.assertEqual([x["persona"] for x in self.p.a.todos("SELECT persona FROM bienvenidas")], [ana])       # pep no ha entrado nunca, y administración la necesita
        self.p.a.hacer("DELETE FROM bienvenidas")
        await self.p.por_nombre["manual"].abrir()
        self.assertFalse(self.p.a.todos("SELECT 1 FROM bienvenidas"))
        self.assertTrue(pep)

    async def test_pendiente(self):
        pr, _ = await self.docente()
        await self.mal(403, pr, "GET", "manual/pendiente")
        ver = lambda: self.bien(self.admin, "GET", "manual/pendiente")
        d = await ver()
        self.assertEqual(d, {"docentes": 1, "alumnado": 0, "copias": {"activas": False, "hecha": False, "fallo": False}, "correo": {"puesto": False, "probado": False}, "plantillas": 1, "propias": 0})
        await self.alumno_listo("ana")
        # Plantilla sin disco: no cuenta, aunque la base de datos diga que está lista
        self.m.discos.discard(web.BASE)
        d = await ver()
        self.assertEqual((d["alumnado"], d["plantillas"]), (1, 0))
        # Un correo de prueba que llega; si después se cambia el servidor, vuelve a estar sin probar
        await self.smtp()
        self.assertEqual((await ver())["correo"], {"puesto": True, "probado": False})
        await self.bien(self.admin, "POST", "acceso/correo/probar", dict(para="ana@centro.test"))
        self.assertEqual((await ver())["correo"], {"puesto": True, "probado": True})
        self.p.a.ajustar("correo", {**self.p.a.ajuste("correo"), "servidor": "otro.test"})
        self.assertFalse((await ver())["correo"]["probado"])
        # Las copias se miran en la carpeta, no en lo que se apuntó
        copias = self.p.por_nombre["almacenaje"].copias
        self.p.a.ajustar("copias_ultima", {"ok": True, "cuando": 1, "copia": "copia-x", "texto": ""})
        self.assertFalse((await ver())["copias"]["hecha"])
        (copias.carpeta() / "copia-x").mkdir()
        self.assertTrue((await ver())["copias"]["hecha"])
        self.p.a.ajustar("copias", {"carpeta": "/no/existe"})
        self.assertFalse((await ver())["copias"]["hecha"])

    smtp = test_acceso.Cuentas.smtp


if __name__ == "__main__":
    unittest.main()
