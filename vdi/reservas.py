"""Reservas de lo que no llega para todos: memoria del servidor, aceleración 3D o licencias.

Todo recurso tiene unidades. Una reserva aparta las suyas para un escritorio o para un grupo durante un rato; el resto del portal
solo puede usar lo que sobra. La memoria se cuenta en MiB; lo demás, una unidad por escritorio en marcha."""
import datetime, time, uuid
from . import permisos
from .almacen import Problema, texto

ESQUEMA = """
CREATE TABLE IF NOT EXISTS recursos(id TEXT PRIMARY KEY, nombre TEXT NOT NULL, detalle TEXT NOT NULL DEFAULT '', unidades INTEGER NOT NULL,
  obligatoria INTEGER NOT NULL DEFAULT 1, activo INTEGER NOT NULL DEFAULT 1, creado REAL NOT NULL);
CREATE TABLE IF NOT EXISTS usa(escritorio TEXT NOT NULL, recurso TEXT NOT NULL, hasta REAL NOT NULL DEFAULT 0, PRIMARY KEY(escritorio,recurso));
CREATE TABLE IF NOT EXISTS reglas(id INTEGER PRIMARY KEY AUTOINCREMENT, nombre TEXT NOT NULL, prioridad INTEGER NOT NULL, antelacion INTEGER NOT NULL,
  duracion INTEGER NOT NULL, maximo INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS reservas(
  id INTEGER PRIMARY KEY AUTOINCREMENT, serie TEXT NOT NULL, recurso TEXT NOT NULL, titulo TEXT NOT NULL, persona INTEGER NOT NULL, categoria TEXT NOT NULL,
  ambito TEXT NOT NULL CHECK(ambito IN('escritorio','grupo')), objeto TEXT NOT NULL, unidades INTEGER NOT NULL, inicio REAL NOT NULL, fin REAL NOT NULL,
  prioridad INTEGER NOT NULL, sitio INTEGER NOT NULL DEFAULT 0, creado REAL NOT NULL);
CREATE INDEX IF NOT EXISTS reservas_cuando ON reservas(recurso, fin, inicio);
CREATE TABLE IF NOT EXISTS recados(id INTEGER PRIMARY KEY AUTOINCREMENT, persona INTEGER NOT NULL, cuando REAL NOT NULL, texto TEXT NOT NULL);
"""
VIVOS = "('arrancando','listo','apagando')"
MARGEN = 15 * 60            # la memoria de una clase se aparta un poco antes: así puede ir arrancando
GRACIA = 90
DIAS = ("lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo")
SIN_REGLA = {"nombre": "", "prioridad": 0, "antelacion": 60, "duracion": 60, "maximo": 1}


def hora(t):
    return datetime.datetime.fromtimestamp(t).strftime("%H:%M")


def dia_hora(t):
    d = datetime.datetime.fromtimestamp(t)
    return f"{DIAS[d.weekday()]} {d.day}/{d.month} a las {d:%H:%M}"


def momento(fecha, reloj):
    try:
        return datetime.datetime.strptime(f"{fecha} {reloj}", "%Y-%m-%d %H:%M")
    except (ValueError, TypeError):
        raise Problema("Revisa el día y las horas.")


def entero(v, campo, menor, mayor):
    if type(v) is not int or not menor <= v <= mayor:
        raise Problema(f"Revisa {campo}: un número entre {menor} y {mayor}.")
    return v


def duracion(m):
    return "1 hora" if m == 60 else f"{m // 60} horas" if m and m % 60 == 0 else f"{m} minutos"


def cuanto(r, n):
    return f"{n / 1024:.1f} GB".replace(".0 ", " ").replace(".", ",") if r["id"] == "memoria" else "1 unidad" if n == 1 else f"{n} unidades"


def cubre(x, e):
    """¿Vale esa reserva para ese escritorio? La de un grupo sirve también para los de quien la hizo."""
    return x["objeto"] == e["id"] if x["ambito"] == "escritorio" else x["objeto"] in e["grupos"] or x["persona"] == e["dueno"]


class Reservas:
    def __init__(self, almacen, servicio):
        self.a, self.s, self.reloj = almacen, servicio, time.time

    def con_grupos(self, es):
        """Añade a cada escritorio los grupos de su persona, que es lo que mira cubre()."""
        return [{**e, "grupos": permisos.grupos_de(self.a, e["dueno"])} for e in es]

    def sembrar(self):
        if self.a.ajuste("reservas_sembradas"):
            return
        with self.a.cerrojo:
            ahora = time.time()
            self.a.hacer("INSERT OR IGNORE INTO recursos VALUES('memoria','Memoria del servidor','Aparta sitio para que una clase entera pueda encender.',0,0,1,?)", ahora)
            # Apagado de fábrica: abre la gráfica del servidor a las máquinas, y eso lo decide quien administra.
            self.a.hacer("INSERT OR IGNORE INTO recursos VALUES('grafica','Aceleración 3D','Dibuja en 3D con la gráfica del servidor. Solo para Linux.',4,1,0,?)", ahora + 1)
            for rol in ("docente", "gestor"):
                for r in ("memoria", "grafica"):
                    self.a.hacer("INSERT OR IGNORE INTO compartido VALUES('recurso',?,'rol',?)", r, rol)
            for rol, regla in (("alumno", ("Alumnado", 10, 30, 120, 2)), ("docente", ("Profesorado", 50, 0, 480, 60)),
                               ("gestor", ("Gestión", 80, 0, 1440, 0)), ("admin", ("Administración", 100, 0, 0, 0))):
                i = self.a.hacer("INSERT INTO reglas(nombre,prioridad,antelacion,duracion,maximo) VALUES(?,?,?,?,?)", *regla).lastrowid
                self.a.hacer("INSERT INTO compartido VALUES('regla',?,'rol',?)", str(i), rol)
            self.a.ajustar("reservas_sembradas", True)

    # Recursos
    def recurso(self, i, persona=None):
        r = self.a.uno("SELECT * FROM recursos WHERE id=?", i if isinstance(i, str) else "")
        if not r or persona and not (persona["rol"] == "admin" or r["activo"] and permisos.accesible(self.a, persona, "recurso", r["id"])):
            raise Problema("Ese recurso no existe.", 404)
        return r

    def capacidad(self, r):
        return self.s.ram_max if r["id"] == "memoria" else r["unidades"]

    def disponibles(self, persona):
        return [r["id"] for r in self.a.todos("SELECT id FROM recursos WHERE activo=1 ORDER BY creado") if permisos.accesible(self.a, persona, "recurso", r["id"])]

    def poner_recurso(self, d, i=None):
        nombre, detalle = texto(d.get("nombre"), "el nombre", 40), texto(d.get("detalle") or "", "la descripción", 140, vacio=True)
        unidades = 0 if i == "memoria" else entero(d.get("unidades"), "las unidades", 1, 1000)
        obligatoria, activo = int(i != "memoria" and d.get("obligatoria") is not False), int(d.get("activo") is not False)
        if i:
            t = self.reloj()
            if i != "memoria" and unidades < (n := self.pico(i, t, t + 3 * 366 * 86400)):
                raise Problema(f"Hay {cuanto({'id': i}, n)} con reserva a la vez. Anula antes las que sobren.", 409)
            self.a.hacer("UPDATE recursos SET nombre=?, detalle=?, unidades=?, obligatoria=?, activo=? WHERE id=?", nombre, detalle, unidades, obligatoria, activo, i)
            return i
        i = uuid.uuid4().hex[:8]
        self.a.hacer("INSERT INTO recursos VALUES(?,?,?,?,?,?,?)", i, nombre, detalle, unidades, obligatoria, activo, time.time())
        return i

    def borrar_recurso(self, i):
        if i in ("memoria", "grafica"):
            raise Problema("Este recurso es del portal: puedes desactivarlo, no eliminarlo.", 409)
        self.soltar("el recurso se ha eliminado", "recurso=?", i)
        for t in ("usa", "reservas"):
            self.a.hacer(f"DELETE FROM {t} WHERE recurso=?", i)
        self.a.hacer("DELETE FROM compartido WHERE tipo='recurso' AND objeto=?", i)
        self.a.hacer("DELETE FROM recursos WHERE id=?", i)

    def poner_usos(self, persona, e, ids):
        """Qué recursos con reserva necesita un escritorio."""
        if not isinstance(ids, list) or len(ids) > 20 or not all(isinstance(x, str) for x in ids):
            raise Problema("Revisa los recursos.")
        tenia, quiere = {x["recurso"] for x in self.a.todos("SELECT recurso FROM usa WHERE escritorio=?", e["id"])}, set(ids)
        for i in quiere - tenia:
            if self.recurso(i, persona)["id"] == "memoria":
                raise Problema("La memoria no hace falta marcarla.")
        if tenia - quiere and persona["rol"] == "alumno" and e["creador"] != persona["id"]:       # quitarlo saltaría la reserva
            raise Problema("Este escritorio te lo ha dado tu docente: lo que necesita lo decide su cuenta.", 403)
        with self.a.cerrojo:
            for i in tenia - quiere:
                self.a.hacer("DELETE FROM usa WHERE escritorio=? AND recurso=?", e["id"], i)
            for i in quiere - tenia:
                self.a.hacer("INSERT INTO usa(escritorio,recurso) VALUES(?,?)", e["id"], i)

    # Reglas: persona > grupo > categoría > rol > todos; a igualdad, la de más prioridad
    def regla(self, p):
        return self.a.uno(
            "SELECT g.* FROM reglas g JOIN compartido c ON c.tipo='regla' AND c.objeto=CAST(g.id AS TEXT) WHERE c.con='todos' OR c.con='rol' AND c.valor=? "
            "OR c.con='categoria' AND c.valor=? OR c.con='grupo' AND EXISTS(SELECT 1 FROM personas p WHERE p.id=? AND " + permisos.en_grupo("c.valor") + ") OR c.con='persona' AND c.valor=? "
            "ORDER BY CASE c.con WHEN 'persona' THEN 0 WHEN 'grupo' THEN 1 WHEN 'categoria' THEN 2 WHEN 'rol' THEN 3 ELSE 4 END, g.prioridad DESC LIMIT 1",
            p["rol"], p["categoria"], p["id"], str(p["id"])) or SIN_REGLA

    def poner_regla(self, d, i=None):
        v = (texto(d.get("nombre"), "el nombre", 40), entero(d.get("prioridad"), "la prioridad", 0, 1000), entero(d.get("antelacion"), "la antelación", 0, 43200),
             entero(d.get("duracion"), "la duración", 0, 10080), entero(d.get("maximo"), "el número de reservas", 0, 1000))
        if i is None:
            return self.a.hacer("INSERT INTO reglas(nombre,prioridad,antelacion,duracion,maximo) VALUES(?,?,?,?,?)", *v).lastrowid
        if not self.a.hacer("UPDATE reglas SET nombre=?, prioridad=?, antelacion=?, duracion=?, maximo=? WHERE id=?", *v, i).rowcount:
            raise Problema("Esa regla no existe.", 404)
        return i

    def borrar_regla(self, i):
        self.a.hacer("DELETE FROM reglas WHERE id=?", i)
        self.a.hacer("DELETE FROM compartido WHERE tipo='regla' AND objeto=?", str(i))

    # Reservar
    def destino(self, persona, r, d):
        """Para quién es: (ámbito, objeto, unidades)."""
        ambito, objeto = d.get("ambito"), d.get("objeto")
        if ambito == "escritorio":
            e = self.a.escritorio(objeto if isinstance(objeto, str) else "")
            if not e or not permisos.alcanza(self.a, persona, e["dueno"]):
                raise Problema("Ese escritorio no existe.", 404)
            if r["id"] != "memoria" and not self.a.uno("SELECT 1 FROM usa WHERE escritorio=? AND recurso=?", e["id"], r["id"]):
                raise Problema(f"Ese escritorio no usa «{r['nombre']}». Márcalo antes en su menú, en «Recursos reservables».")
            return ambito, e["id"], e["ram"] if r["id"] == "memoria" else 1
        if ambito == "grupo" and self.lleva(persona, objeto):
            puestos = entero(d.get("puestos"), "el número de escritorios", 1, 500)
            return ambito, objeto, puestos * (entero(d.get("ram"), "la memoria", 256, 65536) if r["id"] == "memoria" else 1)
        raise Problema("Elige para quién es la reserva.")

    def lleva(self, persona, objeto):
        """¿Es «categoría/grupo» uno de los grupos de quien pregunta? Tiene que haber alguien en él."""
        return permisos.lleva_grupo(self.a, persona, objeto) and bool(self.a.uno("SELECT 1 FROM personas p WHERE " + permisos.en_grupo(), objeto))

    def ocupacion(self, recurso, desde, hasta, sin=()):
        return [x for x in self.a.todos("SELECT * FROM reservas WHERE recurso=? AND fin>? AND inicio<? ORDER BY inicio, id", recurso, desde, hasta) if x["id"] not in sin]

    def pico(self, recurso, i, f, sin=()):
        l = self.ocupacion(recurso, i, f, sin)
        return max(sum(x["unidades"] for x in l if x["inicio"] <= t < x["fin"]) for t in [i] + [x["inicio"] for x in l if x["inicio"] > i])

    def apartar(self, r, i, f, unidades, prioridad, ahora):
        """Reservas con menos prioridad que habría que quitar para que quepa; None si no cabe de ninguna manera."""
        quitar, menores = [], sorted((x for x in self.ocupacion(r["id"], i, f) if x["prioridad"] < prioridad and x["inicio"] > ahora), key=lambda x: (x["prioridad"], -x["creado"]))
        while self.pico(r["id"], i, f, {x["id"] for x in quitar}) + unidades > self.capacidad(r):
            if not menores:
                return None
            quitar.append(menores.pop(0))
        return quitar

    def reservar(self, persona, d):
        r, ahora = self.recurso(d.get("recurso"), persona), self.reloj()
        if not r["activo"]:
            raise Problema("Ese recurso está desactivado.", 409)
        titulo = texto(d.get("titulo") or r["nombre"], "el título", 60)
        ambito, objeto, unidades = self.destino(persona, r, d)
        i, f = momento(d.get("fecha"), d.get("desde")), momento(d.get("fecha"), d.get("hasta"))
        if f <= i:
            f += datetime.timedelta(days=1)         # cruza la medianoche
        veces, regla = entero(d.get("semanas", 1), "las semanas", 1, 45), self.regla(persona)
        minutos, falta = (f - i).total_seconds() / 60, (i.timestamp() - ahora) / 60
        if minutos < 5 or minutos > (regla["duracion"] or 10080):
            raise Problema(f"Una reserva dura entre 5 minutos y {duracion(regla['duracion'] or 10080)}.")
        if falta < -5:
            raise Problema("Esa hora ya ha pasado.")
        if regla["antelacion"] and falta < regla["antelacion"]:
            raise Problema(f"Hay que reservar con {duracion(regla['antelacion'])} de antelación.")
        if falta > 366 * 1440:
            raise Problema("Como mucho se reserva con un año de antelación.")
        if regla["maximo"] and self.a.uno("SELECT COUNT(DISTINCT serie) n FROM reservas WHERE persona=? AND fin>?", persona["id"], ahora)["n"] >= regla["maximo"]:
            raise Problema(f"Ya tienes el máximo de reservas pendientes, {regla['maximo']}. Anula una para hacer otra.", 409)
        cap = self.capacidad(r)
        if unidades > cap:
            raise Problema(f"Pides {cuanto(r, unidades)} y el servidor tiene {cuanto(r, cap)}.", 409)
        nuevas, quitar = [], {}
        for k in range(veces):          # la misma hora de reloj cada semana, también con el cambio de hora
            a, b = ((x + datetime.timedelta(weeks=k)).timestamp() for x in (i, f))
            if b - a < 300:
                raise Problema(f"El {i + datetime.timedelta(weeks=k):%d/%m} se adelanta la hora y ese rato no existe. Elige otras horas.")
            if self.a.uno("SELECT 1 FROM reservas WHERE recurso=? AND ambito=? AND objeto=? AND fin>? AND inicio<?", r["id"], ambito, objeto, a, b):
                raise Problema(f"Ya hay una reserva para eso el {dia_hora(a)}.", 409)
            fuera = self.apartar(r, a, b, unidades, regla["prioridad"], ahora)
            if fuera is None:
                raise Problema(f"No cabe el {dia_hora(a)}: hay {cuanto(r, self.pico(r['id'], a, b))} con reserva, de {cuanto(r, cap)}.", 409)
            quitar.update({x["id"]: x for x in fuera})
            nuevas.append((a, b))
        if quitar and d.get("sustituir") is not True:
            return {"sustituye": [f"{x['titulo']}, {dia_hora(x['inicio'])}" if self.gobierna(persona, x) else dia_hora(x["inicio"]) for x in quitar.values()]}
        serie = uuid.uuid4().hex[:12]
        sitio = int(d.get("sitio") is True and r["id"] == "memoria" and permisos.al_menos(persona, "gestor"))
        with self.a.cerrojo:
            for x in quitar.values():
                self.a.hacer("DELETE FROM reservas WHERE id=?", x["id"])
                self.recado(x["persona"], f"Se ha anulado tu reserva «{x['titulo']}» del {dia_hora(x['inicio'])}: otra con más prioridad ocupa su sitio.")
            for a, b in nuevas:
                self.a.hacer("INSERT INTO reservas(serie,recurso,titulo,persona,categoria,ambito,objeto,unidades,inicio,fin,prioridad,sitio,creado) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                             serie, r["id"], titulo, persona["id"], persona["categoria"], ambito, objeto, unidades, a, b, regla["prioridad"], sitio, ahora)
        return {"hechas": len(nuevas), "titulo": titulo, "cuando": dia_hora(nuevas[0][0])}

    def recado(self, persona, t):
        self.a.hacer("INSERT INTO recados(persona,cuando,texto) VALUES(?,?,?)", persona, time.time(), t)

    def soltar(self, motivo, donde, *args):
        """Anula lo que queda por delante y avisa a quien lo había reservado, una vez por serie. Lo ya usado queda anotado."""
        t, series = self.reloj(), {}
        for x in self.a.todos(f"SELECT * FROM reservas WHERE fin>? AND {donde} ORDER BY inicio", t, *args):
            if x["inicio"] < t:
                self.a.hacer("UPDATE reservas SET fin=? WHERE id=?", t, x["id"])
            else:
                self.a.hacer("DELETE FROM reservas WHERE id=?", x["id"])
            series.setdefault(x["serie"], []).append(x)
        for x, *mas in series.values():
            self.recado(x["persona"], f"Se ha anulado tu reserva «{x['titulo']}» del {dia_hora(x['inicio'])}" + (f" y {len(mas)} más" if mas else "") + f": {motivo}.")

    def gobierna(self, persona, x):
        return x["persona"] == persona["id"] or permisos.al_menos(persona, "docente") and permisos.alcanza(self.a, persona, x["persona"])

    def anular(self, persona, i, serie=False):
        x, ahora = self.a.uno("SELECT * FROM reservas WHERE id=?", i), self.reloj()
        if not x or not self.gobierna(persona, x):
            raise Problema("Esa reserva no existe.", 404)
        for y in self.a.todos("SELECT * FROM reservas WHERE serie=? AND fin>? AND inicio>=?", x["serie"], ahora, x["inicio"]) if serie else [x]:
            if y["inicio"] < ahora < y["fin"]:
                self.a.hacer("UPDATE reservas SET fin=? WHERE id=?", ahora, y["id"])      # lo ya usado queda anotado
            else:
                self.a.hacer("DELETE FROM reservas WHERE id=?", y["id"])
        if x["persona"] != persona["id"]:
            self.recado(x["persona"], f"Han anulado tu reserva «{x['titulo']}» del {dia_hora(x['inicio'])}.")
        return x

    def calendario(self, persona, r, desde, hasta):
        res = []
        for x in self.ocupacion(r["id"], desde, hasta):
            y = {"id": x["id"], "inicio": x["inicio"], "fin": x["fin"], "unidades": x["unidades"], "mia": x["persona"] == persona["id"], "puedo": self.gobierna(persona, x),
                 "titulo": "Ocupado", "para": "", "de": "", "serie": 0}
            if y["puedo"] or permisos.al_menos(persona, "docente") and x["categoria"] == persona["categoria"]:
                p, e = self.a.uno("SELECT nombre FROM personas WHERE id=?", x["persona"]), None if x["ambito"] == "grupo" else self.a.escritorio(x["objeto"])
                y.update(titulo=x["titulo"], de=p["nombre"] if p else "", para=x["objeto"].split("/", 1)[1] if x["ambito"] == "grupo" else e["nombre"] if e else "",
                         serie=self.a.uno("SELECT COUNT(*) n FROM reservas WHERE serie=?", x["serie"])["n"])
            res.append(y)
        return res

    # Encendido
    def marcha(self, recurso):
        """Escritorios que ahora mismo gastan ese recurso, con lo que gastan."""
        if recurso == "memoria":
            return [e for e in self.a.todos("SELECT e.id, e.uuid, e.estado, e.ram gasto, e.dueno FROM escritorios e") if self.s.gasta(e)]
        return self.a.todos("SELECT e.id, 1 gasto, e.dueno FROM escritorios e JOIN usa u ON u.escritorio=e.id AND u.recurso=? "
                            f"WHERE e.estado IN {VIVOS}", recurso)

    def reparto(self, recurso, t, sin=None):
        """Reservas activas en ese momento con lo que les queda por usar, y cuánto gasta todo lo que está en marcha."""
        margen = MARGEN if recurso == "memoria" else 0
        activas = [{**x, "queda": x["unidades"]} for x in self.a.todos("SELECT * FROM reservas WHERE recurso=? AND inicio<=? AND fin>? ORDER BY ambito, inicio", recurso, t + margen, t)]
        total = 0
        for e in self.con_grupos(self.marcha(recurso)) if activas else self.marcha(recurso):
            if e["id"] != sin:
                total += e["gasto"]
                x = next((x for x in activas if cubre(x, e) and x["queda"] >= e["gasto"]), None)
                if x:
                    x["queda"] -= e["gasto"]
        return activas, total

    def permitir(self, e):
        t = self.reloj()
        yo, = self.con_grupos([{"id": e["id"], "dueno": e["dueno"]}])
        pide = [{**r, "gasto": 1} for r in self.a.todos("SELECT r.* FROM recursos r JOIN usa u ON u.recurso=r.id WHERE u.escritorio=?", e["id"])]
        pide += [{**r, "gasto": e["ram"]} for r in self.a.todos("SELECT * FROM recursos WHERE id='memoria' AND activo=1")]
        for r in pide:
            if not r["activo"]:
                raise Problema(f"«{r['nombre']}» está desactivado en este servidor. Quítalo del escritorio para poder iniciarlo.", 409)
            activas, total = self.reparto(r["id"], t, e["id"])
            mia = next((x for x in activas if cubre(x, yo) and x["queda"] >= r["gasto"]), None)
            if mia:
                self.a.hacer("UPDATE usa SET hasta=? WHERE escritorio=? AND recurso=?", max(mia["fin"], self.hasta(yo, r["id"], t)), e["id"], r["id"])
                continue
            if r["obligatoria"] and "paradas" not in self.s.sin(e["id"]):      # en pleno examen se puede volver a encender sin reserva, si hay sitio
                sig = [x["inicio"] for x in self.ocupacion(r["id"], t, t + 366 * 86400) if x["inicio"] > t and cubre(x, yo)]
                raise Problema(f"Este escritorio necesita una reserva de «{r['nombre']}». " + (f"La tuya empieza el {dia_hora(min(sig))}." if sig else "Hazla en «Reservas»."), 409)
            apartado = sum(x["queda"] for x in activas)
            libre = max(0, self.capacidad(r) - total - apartado)
            if r["gasto"] > libre:
                if apartado:
                    raise Problema(f"«{r['nombre']}» está con reserva hasta las {hora(max(x['fin'] for x in activas))}. Para lo demás quedan {cuanto(r, libre)}.", 409)
                raise Problema(f"No queda sitio de «{r['nombre']}» ahora mismo.", 409)
            self.a.hacer("UPDATE usa SET hasta=0 WHERE escritorio=? AND recurso=?", e["id"], r["id"])

    def hasta(self, e, recurso, t):
        """Hasta cuándo tiene cubierto el uso, sumando reservas seguidas. 0: no tiene."""
        fin = 0
        for x in self.ocupacion(recurso, t, t + 2 * 86400):
            if cubre(x, e) and x["inicio"] <= max(fin, t) + 60:
                fin = max(fin, x["fin"])
        return fin

    def vencidos(self):
        """Actualiza el plazo de lo que se encendió con reserva y devuelve lo que ya no la tiene."""
        t, res = self.reloj(), []
        for x in self.con_grupos(self.a.todos("SELECT u.recurso, u.hasta, r.nombre, e.id, e.dueno FROM usa u JOIN recursos r ON r.id=u.recurso JOIN escritorios e ON e.id=u.escritorio "
                                              "WHERE u.hasta>0 AND r.obligatoria=1 AND e.estado IN('arrancando','listo')")):
            h = self.hasta(x, x["recurso"], t)
            if h and h != x["hasta"] or not h and x["hasta"] > t:           # la han alargado o anulado
                self.a.hacer("UPDATE usa SET hasta=? WHERE escritorio=? AND recurso=?", h or t, x["id"], x["recurso"])
            elif not h and t > x["hasta"] + GRACIA:
                res.append(x)
        return res

    def estorban(self):
        """Reservas de memoria con «hacer sitio» que están al llegar y no caben: qué escritorios habría que parar, y cuándo."""
        t, res = self.reloj(), []
        if not self.a.uno("SELECT 1 FROM reservas WHERE recurso='memoria' AND sitio=1 AND inicio<=? AND fin>?", t + MARGEN, t):
            return res
        activas, total = self.reparto("memoria", t)
        yendose = sum(e["gasto"] for e in self.marcha("memoria") if e["estado"] not in ("listo", "arrancando"))      # apagándose, o guardando con la máquina aún encendida
        falta, cuando = total - yendose + sum(x["queda"] for x in activas) - self.s.ram_max, max(t, min(x["inicio"] for x in activas if x["sitio"]))
        for e in self.con_grupos(self.a.todos("SELECT id, ram, dueno FROM escritorios WHERE estado IN('listo','arrancando') ORDER BY COALESCE(visto,0)")):
            if falta > 0 and not self.s.mirando.get(e["id"]) and "paradas" not in self.s.sin(e["id"]) and not any(cubre(x, e) for x in activas):
                res.append({"id": e["id"], "cuando": cuando})
                falta -= e["ram"]
        return res

    def limpiar(self):
        t = self.reloj()
        self.a.hacer("DELETE FROM reservas WHERE fin<?", t - 90 * 86400)
        self.a.hacer("DELETE FROM recados WHERE cuando<?", t - 30 * 86400)
        self.a.hacer("DELETE FROM reservas WHERE NOT EXISTS(SELECT 1 FROM personas p WHERE p.id=reservas.persona)")
        self.a.hacer("DELETE FROM reservas WHERE ambito='escritorio' AND fin>? AND objeto NOT IN(SELECT id FROM escritorios)", t)
