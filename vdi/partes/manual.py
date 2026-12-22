"""Ayuda por tareas, bienvenida de la primera vez y lo que falta para dejar listo el portal.

Cada página es un archivo, ayuda/<idioma>/<nombre>.txt: unas líneas «clave: valor», una en blanco, los pasos numerados y, tras
«Si falla», lo que puede ir mal como «- qué pasa: qué hacer». Para traducir se copia la carpeta «es» con las siglas del otro idioma;
la página que falte sale en español. Dentro del texto:
  [Iniciar]     un botón, un campo o un estado, escrito como en la pantalla. «…» hace de cualquier cosa: [Crear … cuentas]
  {personas}    una sección, por su dirección. La web pone su nombre y el enlace
  @entregar     otra página de la ayuda
  `orden`       algo que se teclea tal cual
pruebas/test_manual.py falla si una página nombra algo que ya no está en la interfaz."""
import asyncio, logging, pathlib, re, time
from aiohttp import web
from . import Parte
from .. import permisos
from ..servicio import FABRICA
from ..web import PERSONA, en_persona, solo

log = logging.getLogger("vdi")
AYUDA = pathlib.Path(__file__).resolve().parents[2] / "ayuda"
BASE = "es"
TROZO = re.compile(r"\[([^\]|]+)(?:\|([a-z]+))?\]|\{([a-z]+)\}|@([a-z-]+)|`([^`]+)`")
CABECERA = {"titulo", "para", "orden", "pantallas", "palabras", "consigue"}


def trozos(t):
    """Texto con marcas -> lista de cadenas y de {boton|seccion|pagina|orden: …}. [Mirar|ojo] lleva además el dibujo del botón."""
    res, i = [], 0
    for m in TROZO.finditer(t):
        if m.start() > i:
            res.append(t[i:m.start()])
        res.append({k: v for k, v in zip(("boton", "dibujo", "seccion", "pagina", "orden"), m.groups()) if v})
        i = m.end()
    return res + ([t[i:]] if i < len(t) else [])


def leer(nombre, texto):
    cabeza, _, cuerpo = texto.replace("\r", "").partition("\n\n")
    c = dict((k.strip(), v.strip()) for k, _, v in (x.partition(":") for x in cabeza.splitlines()))
    para, *tambien = c.get("para", "").split() or [""]      # quien la ve, y quien además la tiene entre las suyas
    if set(c) != CABECERA or not {para, *tambien} <= set(permisos.ROLES):
        raise ValueError(f"{nombre}: revisa la cabecera")
    pasos, falla, donde = [], [], None
    for x in cuerpo.splitlines():
        if not x.strip():
            continue
        if x.strip() == "Si falla":
            donde = falla
        elif re.match(r"\d+\. ", x) and donde is not falla:
            donde = pasos
            pasos.append(x.partition(". ")[2])
        elif x.startswith("- ") and donde is falla:
            falla.append(x[2:])
        elif x.startswith("  ") and donde:
            donde[-1] += " " + x.strip()
        else:
            raise ValueError(f"{nombre}: no entiendo «{x}»")
    if not pasos or not falla or any(": " not in x for x in falla):
        raise ValueError(f"{nombre}: faltan los pasos o qué hacer si falla")
    return {"id": nombre, "titulo": c["titulo"], "para": para, "tambien": tambien, "orden": int(c["orden"]), "pantallas": c["pantallas"].split(),
            "palabras": [x.strip() for x in c["palabras"].split(";") if x.strip()], "consigue": trozos(c["consigue"]), "pasos": [trozos(x) for x in pasos],
            "falla": [{"que": trozos(q), "haz": trozos(z)} for q, _, z in (x.partition(": ") for x in falla)]}


def cargar(idioma, carpeta=AYUDA):
    res = {}
    for i in dict.fromkeys((BASE, idioma)):
        for f in sorted((carpeta / i).glob("*.txt")):
            try:
                res[f.stem] = leer(f.stem, f.read_text("utf-8"))
            except ValueError as err:       # una página mal traducida no deja sin ayuda a las demás
                log.error("ayuda %s: %s", i, err)
    return sorted(res.values(), key=lambda x: (permisos.nivel(x["para"]), x["orden"]))


class Modulo(Parte):
    esquema = "CREATE TABLE IF NOT EXISTS bienvenidas(persona INTEGER PRIMARY KEY REFERENCES personas(id) ON DELETE CASCADE, cuando REAL NOT NULL);"

    def __init__(self, portal):
        super().__init__(portal)
        self.paginas = {x.name: cargar(x.name) for x in AYUDA.iterdir() if x.is_dir()}

    def rutas(self):
        return [web.get("/api/manual", solo("alumno", self.ver)), web.get("/api/manual/entrada", self.entrada),
                web.post("/api/manual/bienvenida", solo("alumno", en_persona(self.cerrar_bienvenida))), web.get("/api/manual/pendiente", solo("admin", self.pendiente_admin))]

    async def abrir(self):
        # A quien ya usaba el portal antes de que hubiera bienvenida no se le enseña. A administración sí: le dice qué falta.
        if not self.a.ajuste("bienvenida_desde"):
            self.a.hacer("INSERT OR IGNORE INTO bienvenidas SELECT id,? FROM personas WHERE rol<>'admin' AND id IN(SELECT persona FROM accesos)", time.time())
            self.a.ajustar("bienvenida_desde", time.time())

    def estado(self, persona, res):
        res["bienvenida"] = not persona.get("suplente") and not self.a.uno("SELECT 1 FROM bienvenidas WHERE persona=?", persona["id"])

    def en(self, r):
        return self.paginas.get(r.query.get("idioma", BASE)) or self.paginas[BASE]

    async def ver(self, r):
        """Las páginas de ayuda de tu tipo de cuenta y las de quien puede menos"""
        return web.json_response({"paginas": [x for x in self.en(r) if permisos.al_menos(r[PERSONA], x["para"])]})

    async def entrada(self, r):
        """Qué hacer si no se puede entrar. Sin cuenta: es para quien está en la puerta"""
        return web.json_response({"falla": next((x["falla"] for x in self.en(r) if x["id"] == "entrar"), [])})

    async def cerrar_bienvenida(self, r):
        """No vuelve a enseñar la bienvenida"""
        self.a.hacer("INSERT OR IGNORE INTO bienvenidas VALUES(?,?)", r[PERSONA]["id"], time.time())
        return web.json_response({"ok": True})

    async def pendiente_admin(self, r):
        """Lo que falta para dejar listo el portal, comprobado en el momento"""
        n = {x["rol"]: x["n"] for x in self.a.todos("SELECT rol, COUNT(*) n FROM personas GROUP BY rol")}
        copias, ultima = self.p.por_nombre["almacenaje"].copias, self.a.ajuste("copias_ultima")
        correo = self.a.ajuste("correo") or {}

        def mirar():
            try:
                hecha = any(x.is_dir() for x in copias.carpeta().glob("copia-*"))
            except Exception:           # disco externo sin conectar
                hecha = False
            return hecha, [t for t in self.a.todos("SELECT id,volumen FROM plantillas WHERE estado='lista' AND activa=1") if self.m.existe_disco(t["volumen"])]
        hecha, plantillas = await asyncio.to_thread(mirar)
        return web.json_response({
            "docentes": n.get("docente", 0), "alumnado": n.get("alumno", 0),
            "copias": {"activas": copias.ajustes()["activa"], "hecha": hecha, "fallo": bool(ultima and not ultima["ok"])},
            "correo": {"puesto": bool(correo.get("servidor")), "probado": bool(correo.get("servidor")) and self.a.ajuste("correo_probado") == correo},
            "plantillas": len(plantillas), "propias": sum(t["id"] != FABRICA for t in plantillas)})
