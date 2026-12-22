"""Cuotas de cada persona y límites conjuntos de grupos y categorías.
Cada dato se busca por orden: persona, grupo, categoría, tipo de cuenta. Falta = se hereda; None = sin límite."""
import json
from .almacen import Problema

CAMPOS = {"escritorios": 1000, "marcha": 1000, "cpu": 4000, "ram": 4 * 2**20, "plantillas": 1000, "medios": 1000, "despliegues": 1000, "disco": 200000}
LIMITES = {**CAMPOS, "personas": 10000}
AMBITOS = ("persona", "grupo", "categoria", "rol")
# Alumnado: cualquier escritorio suelto cabe siempre (4 procesadores y 8 GB es el mayor); lo que se frena es acumular.
DEFECTO = {"alumno": {"escritorios": 3, "marcha": 2, "cpu": 4, "ram": 8192, "plantillas": 0, "medios": 0, "despliegues": 0, "disco": 200}}
VIVOS = "('arrancando','listo','apagando','guardando')"
TABLAS = {"plantilla": "plantillas", "medio": "medios", "despliegue": "despliegues"}
GIGAS = "MAX(disco,disco_gb)+disco2_gb"       # lo que ha elegido cada cual; lo que trae la plantilla no cuenta
ESQUEMA = """
CREATE TABLE IF NOT EXISTS cuotas(ambito TEXT NOT NULL, clave TEXT NOT NULL, datos TEXT NOT NULL, PRIMARY KEY(ambito,clave));
"""


def gb(mib):
    return f"{mib / 1024:.1f}".rstrip("0").rstrip(".").replace(".", ",") + " GB"


def plural(n, uno, varios):
    return f"{n} {uno if n == 1 else varios}"


class Cuotas:
    def __init__(self, almacen):
        self.a, self.columnas = almacen, {}

    def leer(self, ambito, clave):
        f = self.a.uno("SELECT datos FROM cuotas WHERE ambito=? AND clave=?", ambito, clave)
        return json.loads(f["datos"]) if f else dict(DEFECTO.get(clave, {})) if ambito == "rol" else {}

    def guardar(self, ambito, clave, datos, limites=False):
        campos = LIMITES if limites else CAMPOS
        if not isinstance(datos, dict) or any(k not in campos for k in datos):
            raise Problema("Revisa la cuota.")
        for k, v in datos.items():
            if v is not None and (type(v) is not int or not 0 <= v <= campos[k]):
                raise Problema("Cada máximo debe ser un número entero, sin pasarse.")
        ambito = ("limite-" if limites else "") + ambito
        if datos or ambito == "rol":
            self.a.hacer("INSERT INTO cuotas VALUES(?,?,?) ON CONFLICT(ambito,clave) DO UPDATE SET datos=excluded.datos", ambito, clave, json.dumps(datos))
        else:
            self.a.hacer("DELETE FROM cuotas WHERE ambito=? AND clave=?", ambito, clave)

    def cadena(self, p):
        return [("persona", str(p["id"]))] + ([("grupo", f"{p['categoria']}/{p['grupo']}")] if p["grupo"] else []) + [("categoria", p["categoria"]), ("rol", p["rol"])]

    def heredada(self, cadena):
        """{campo: (valor, ámbito de donde sale)}"""
        res = {k: (None, "") for k in CAMPOS}
        for ambito, clave in reversed(cadena):
            for k, v in self.leer(ambito, clave).items():
                res[k] = (v, ambito)
        return res

    def de(self, p):
        return {k: (None, "rol") for k in CAMPOS} if p["rol"] == "admin" else self.heredada(self.cadena(p))

    def _columna(self, tabla):
        """Medios y despliegues los pone otra parte: se cuentan si su tabla existe y dice de quién es cada uno."""
        if not self.columnas.get(tabla):
            hay = {c["name"] for c in self.a.todos("SELECT name FROM pragma_table_info(?)", tabla)}
            self.columnas[tabla] = next((c for c in ("dueno", "creador", "persona") if c in hay), None)
        return self.columnas[tabla]

    def contar(self, tabla, donde, args):
        c = self._columna(tabla)
        return self.a.uno(f"SELECT COUNT(*) n FROM {tabla} t JOIN personas p ON p.id=t.{c} WHERE {donde}", *args)["n"] if c else 0

    def tirados(self, tabla, persona):
        """Lo que hay en la papelera sigue ocupando disco y se puede recuperar: gasta cuota hasta que se borra del todo."""
        return self.a.uno(f"SELECT COUNT(*) n FROM {tabla} WHERE dueno=? AND estado IN('papelera','desechando'){' AND creador IS dueno' if tabla == 'escritorios' else ''}", persona)["n"]

    def _uso(self, donde, args, propios="1", menos=""):
        f = self.a.uno(f"SELECT COALESCE(SUM({propios}),0) escritorios, COALESCE(SUM(v),0) marcha, COALESCE(SUM(v*cpu),0) cpu, COALESCE(SUM(v*ram),0) ram, "
                       f"COALESCE(SUM(({propios})*({GIGAS})),0) disco FROM "
                       f"(SELECT e.*, e.estado IN {VIVOS} AND e.id<>? v FROM escritorios e JOIN personas p ON p.id=e.dueno WHERE {donde})", menos, *args)
        return {**f, **{t: self.contar(t, donde, args) for t in TABLAS.values()}}

    def uso(self, p, menos=""):
        """Los escritorios que le ha dado su docente no gastan su cuota; en marcha cuentan todos."""
        return self._uso("p.id=?", [p["id"]], "creador IS dueno", menos)

    def uso_conjunto(self, ambito, categoria, grupo="", menos=""):
        donde, args = ("p.categoria=? AND p.grupo=?", [categoria, grupo]) if ambito == "grupo" else ("p.categoria=?", [categoria])
        return {**self._uso(donde, args, "1", menos), "personas": self.a.uno(f"SELECT COUNT(*) n FROM personas p WHERE {donde}", *args)["n"]}

    def conjuntos(self, categoria, grupo, menos="", de=None):
        """(a quién nombra, límites, uso) de su grupo y su categoría, solo si tienen límites. de: sin los que ya son también de esa persona."""
        for ambito, clave, nombre in (("grupo", f"{categoria}/{grupo}", f"el grupo {grupo}"), ("categoria", categoria, "la categoría")):
            if de and de["categoria"] == categoria and (ambito == "categoria" or de["grupo"] == grupo):
                continue
            if (ambito == "categoria" or grupo) and (lim := self.leer("limite-" + ambito, clave)):
                yield nombre, lim, self.uso_conjunto(ambito, categoria, grupo, menos)

    # Comprobaciones
    def crear(self, tabla, persona, dueno=None):
        """tabla: escritorios, plantillas, medios o despliegues."""
        p = dueno or persona
        if p["rol"] == "admin":
            return
        que = {"escritorios": ("escritorio", "escritorios"), "plantillas": ("plantilla", "plantillas"), "medios": ("medio", "medios"), "despliegues": ("despliegue", "despliegues")}[tabla]
        if persona["id"] == p["id"]:
            tope = self.de(p)[tabla][0]
            tirados = self.tirados(tabla, p["id"]) if tabla in ("escritorios", "plantillas") else 0
            if tope == 0:
                raise Problema(f"Tu cuenta no puede crear {que[1]}. Si lo necesitas, pídelo a quien gestiona las cuentas.", 409)
            if tope is not None and self.uso(p)[tabla] >= tope:
                raise Problema(f"Has llegado a tu máximo de {plural(tope, *que)}. " + (
                    f"{'Uno está' if tirados == 1 else f'{tirados} están'} en la papelera, que también cuenta: vacíala." if tirados else "Elimina alguno o pide más a quien gestiona las cuentas."), 409)
        for nombre, lim, uso in self.conjuntos(p["categoria"], p["grupo"]):
            if lim.get(tabla) is not None and uso[tabla] >= lim[tabla]:
                raise Problema(f"No caben más {que[1]}: {nombre} ha llegado a su máximo de {lim[tabla]}.", 409)

    def disco(self, dueno, mas, suyo=True):
        """mas: gigas que se añaden a un escritorio, nuevo o no."""
        if dueno["rol"] == "admin" or mas <= 0:
            return
        tope = self.de(dueno)["disco"][0]
        if suyo and tope is not None and self.uso(dueno)["disco"] + mas > tope:
            raise Problema(f"El máximo de disco para {dueno['nombre']} es de {tope} GB entre todos sus escritorios.", 409)
        for nombre, lim, uso in self.conjuntos(dueno["categoria"], dueno["grupo"]):
            if lim.get("disco") is not None and uso["disco"] + mas > lim["disco"]:
                raise Problema(f"No cabe más disco: {nombre} tiene un máximo de {lim['disco']} GB.", 409)

    def recibir(self, dueno, es, propios, de):
        """Escritorios de «de» que pasan a otra persona, todos o ninguno. Los que no son «propios» se los da alguien y no gastan su cuota."""
        if dueno["rol"] == "admin":
            return
        suya = {k: v for k, (v, _) in self.de(dueno).items()}
        for nombre, lim, uso, l in ((dueno["nombre"], suya, self.uso(dueno), propios), *((*x, es) for x in self.conjuntos(dueno["categoria"], dueno["grupo"], de=de))):
            gigas = sum(max(e["disco"], e["disco_gb"]) + e["disco2_gb"] for e in l)       # como GIGAS
            if l and lim.get("escritorios") is not None and uso["escritorios"] + len(l) > lim["escritorios"]:
                raise Problema(f"No {'cabe' if len(l) == 1 else 'caben'}: el máximo para {nombre} es de {plural(lim['escritorios'], 'escritorio', 'escritorios')} y ya tiene {uso['escritorios']}.", 409)
            if gigas and lim.get("disco") is not None and uso["disco"] + gigas > lim["disco"]:
                raise Problema(f"No cabe tanto disco: el máximo para {nombre} es de {lim['disco']} GB, ya usa {uso['disco']} y se añadirían {gigas}.", 409)

    def encender(self, e):
        p = self.a.uno("SELECT * FROM personas WHERE id=?", e["dueno"])
        if p["rol"] == "admin":
            return
        propia = {k: v for k, (v, _) in self.de(p).items()}
        for nombre, lim, uso in ((p["nombre"], propia, None), *self.conjuntos(p["categoria"], p["grupo"], e["id"])):
            if all(lim.get(k) is None for k in ("marcha", "cpu", "ram")):
                continue
            uso = uso or self.uso(p, e["id"])
            if lim.get("marcha") is not None and uso["marcha"] + 1 > lim["marcha"]:
                raise Problema(f"El máximo para {nombre} es de {plural(lim['marcha'], 'escritorio', 'escritorios')} en marcha a la vez. Para alguno e inténtalo de nuevo.", 409)
            if lim.get("cpu") is not None and uso["cpu"] + e["cpu"] > lim["cpu"]:
                raise Problema(f"El máximo para {nombre} es de {plural(lim['cpu'], 'procesador', 'procesadores')} en marcha. Para algún escritorio e inténtalo de nuevo.", 409)
            if lim.get("ram") is not None and uso["ram"] + e["ram"] > lim["ram"]:
                raise Problema(f"El máximo para {nombre} es de {gb(lim['ram'])} de memoria en marcha. Para algún escritorio e inténtalo de nuevo.", 409)

    def personas(self, categoria, grupo, cuantas=1, solo_grupo=False):
        for nombre, lim, uso in self.conjuntos(categoria, grupo):
            if lim.get("personas") is not None and uso["personas"] + cuantas > lim["personas"] and not (solo_grupo and nombre == "la categoría"):
                raise Problema(f"No caben más cuentas: {nombre} tiene un máximo de {lim['personas']}.", 409)
