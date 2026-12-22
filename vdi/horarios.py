"""Encendido y apagado por días y horas. Un horario es de un grupo, de un escritorio o de un despliegue (los pone la parte «clase», si está)."""
import datetime, logging, re, time
from . import permisos
from .almacen import Problema, texto

log = logging.getLogger("vdi")
ESQUEMA = """
CREATE TABLE IF NOT EXISTS horarios(
  id INTEGER PRIMARY KEY AUTOINCREMENT, nombre TEXT NOT NULL, persona INTEGER NOT NULL, ambito TEXT NOT NULL, objeto TEXT NOT NULL,
  dias TEXT NOT NULL, encender TEXT NOT NULL DEFAULT '', apagar TEXT NOT NULL DEFAULT '', activo INTEGER NOT NULL DEFAULT 1, saltar TEXT NOT NULL DEFAULT '',
  hecho_encender TEXT NOT NULL DEFAULT '', hecho_apagar TEXT NOT NULL DEFAULT '', resultado TEXT NOT NULL DEFAULT '', creado REAL NOT NULL);
"""
TARDE = 30          # minutos: si el portal estaba caído a la hora, aún lo hace; más tarde, ya no
AVISO = 10 * 60


class Horarios:
    def __init__(self, almacen, servicio, reservas):
        self.a, self.s, self.r = almacen, servicio, reservas
        self.ahora, self.alcance = datetime.datetime.now, permisos.alcance       # alcance: el portal pone el suyo, que cuenta también los despliegues

    def gobierna(self, persona, x):
        return (permisos.alcanza(self.a, persona, x["persona"]) or x["ambito"] == "grupo" and self.r.lleva(persona, x["objeto"])
                or x["ambito"] == "despliegue" and self.lleva_despliegue(persona, x["objeto"]))

    def hay_despliegues(self):
        return bool(self.a.uno("SELECT 1 FROM sqlite_master WHERE type='table' AND name='despliegues'"))

    def lleva_despliegue(self, persona, i):
        d = self.a.uno("SELECT * FROM despliegues WHERE id=?", i) if isinstance(i, str) and self.hay_despliegues() else None
        return bool(d) and permisos.al_menos(persona, "docente") and (persona["rol"] == "admin" or persona["rol"] == "gestor" and d["categoria"] == persona["categoria"] or d["dueno"] == persona["id"]
                or bool(self.a.uno("SELECT 1 FROM codocentes WHERE despliegue=? AND persona=?", i, persona["id"])))

    def ver(self, persona, i):
        x = self.a.uno("SELECT * FROM horarios WHERE id=?", i)
        if not x or not self.gobierna(persona, x):
            raise Problema("Ese horario no existe.", 404)
        return x

    def lista(self, persona):
        return [x for x in self.a.todos("SELECT * FROM horarios ORDER BY nombre, id") if self.gobierna(persona, x)]

    def poner(self, persona, d, i=None):
        nombre, ambito, objeto = texto(d.get("nombre"), "el nombre", 40), d.get("ambito"), d.get("objeto")
        if ambito == "grupo":
            if not self.r.lleva(persona, objeto):
                raise Problema("Elige uno de tus grupos.")
        elif ambito == "despliegue":
            if not self.lleva_despliegue(persona, objeto):
                raise Problema("Ese despliegue no existe.", 404)
        elif ambito == "escritorio":
            e = self.a.escritorio(objeto if isinstance(objeto, str) else "")
            if not e or not permisos.alcanza(self.a, persona, e["dueno"]):
                raise Problema("Ese escritorio no existe.", 404)
        else:
            raise Problema("Elige un grupo o un escritorio.")
        dias = d.get("dias")
        if not isinstance(dias, list) or not dias or not all(type(x) is int and 0 <= x <= 6 for x in dias):
            raise Problema("Marca al menos un día.")
        horas = [str(d.get(k) or "") for k in ("encender", "apagar")]
        if not any(horas) or not all(re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d|", h) for h in horas):
            raise Problema("Pon la hora de inicio, la de parada o las dos.")
        if horas[0] == horas[1]:
            raise Problema("Las dos horas no pueden ser iguales.")
        v = (nombre, ambito, objeto, "".join(str(x) for x in sorted(set(dias))), *horas, int(d.get("activo") is not False))
        hoy, reloj = f"{self.ahora():%Y-%m-%d}", f"{self.ahora():%H:%M}"
        hecho = [hoy if h and h <= reloj else "" for h in horas]        # lo de hoy que ya ha pasado no se hace al guardar
        if i is None:
            return self.a.hacer("INSERT INTO horarios(nombre,ambito,objeto,dias,encender,apagar,activo,hecho_encender,hecho_apagar,persona,creado) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                                *v, *hecho, persona["id"], time.time()).lastrowid
        self.a.hacer("UPDATE horarios SET nombre=?, ambito=?, objeto=?, dias=?, encender=?, apagar=?, activo=?, hecho_encender=?, hecho_apagar=? WHERE id=?", *v, *hecho, i)
        return i

    def escritorios(self, x):
        if x["ambito"] == "escritorio":
            return self.a.todos("SELECT e.*, p.nombre dueno_nombre FROM escritorios e JOIN personas p ON p.id=e.dueno WHERE e.id=? AND e.estado NOT IN('papelera','desechando')", x["objeto"])
        if x["ambito"] == "despliegue":
            return self.a.todos("SELECT e.*, p.nombre dueno_nombre FROM escritorios e JOIN personas p ON p.id=e.dueno WHERE e.despliegue=? AND e.estado NOT IN('papelera','desechando') ORDER BY p.nombre", x["objeto"]) if self.hay_despliegues() else []
        return self.del_grupo(self.a.uno("SELECT * FROM personas WHERE id=?", x["persona"]), x["objeto"])

    def del_grupo(self, persona, objeto):
        """Los del alumnado de un grupo a los que llega esa persona: de quien lo tiene como secundario, un docente solo lleva lo que le ha dado."""
        if not persona:
            return []
        donde, args = self.alcance(persona)
        return self.a.todos("SELECT e.*, p.nombre dueno_nombre FROM escritorios e JOIN personas p ON p.id=e.dueno WHERE p.rol='alumno' AND " + permisos.en_grupo()
                            + f" AND e.estado NOT IN('papelera','desechando') AND {donde} ORDER BY p.nombre", objeto, *args)

    def toca(self, x, hoy):
        return x["activo"] and str(hoy.weekday()) in x["dias"] and x["saltar"] != f"{hoy:%Y-%m-%d}" and f"{hoy:%Y-%m-%d}" not in self.festivos()

    def festivos(self):
        return self.a.ajuste("festivos", [])

    def poner_festivos(self, l):
        if not isinstance(l, list) or len(l) > 200:
            raise Problema("Revisa las fechas.")
        try:
            self.a.ajustar("festivos", sorted({f"{datetime.date.fromisoformat(x)}" for x in l}))
        except (ValueError, TypeError):
            raise Problema("Escribe cada fecha como 2026-12-24.")

    def pasar(self):
        """Hace lo que toca. Cada orden se apunta antes de darla: si el portal cae, no se repite."""
        hoy = self.ahora()
        dia, minuto = f"{hoy:%Y-%m-%d}", hoy.hour * 60 + hoy.minute
        for x in self.a.todos("SELECT * FROM horarios WHERE activo=1"):
            if not self.toca(x, hoy):
                continue
            for que in ("encender", "apagar"):
                if x[que] and x["hecho_" + que] != dia and 0 <= minuto - (int(x[que][:2]) * 60 + int(x[que][3:])) <= TARDE:
                    self.a.hacer(f"UPDATE horarios SET hecho_{que}=? WHERE id=?", dia, x["id"])
                    self.orden(x, que, hoy)

    def orden(self, x, que, hoy):
        bien, mal = 0, []
        for e in self.escritorios(x):
            if que == "encender" and e["estado"] in ("listo", "arrancando") or que == "apagar" and e["estado"] not in ("listo", "arrancando"):
                continue
            try:
                getattr(self.s, que)(e["id"])
                bien += 1
            except Problema as err:
                mal.append(str(err))
                self.a.hacer("UPDATE escritorios SET aviso=? WHERE id=? AND estado IN('apagado','error')", str(err), e["id"])
        res = f"{hoy.day}/{hoy.month} {hoy:%H:%M}: {bien} {'iniciados' if que == 'encender' else 'parados'}" + (f", {len(mal)} no. {mal[0]}" if mal else "")
        self.a.hacer("UPDATE horarios SET resultado=? WHERE id=?", res, x["id"])
        self.a.anotar("horario", f"«{x['nombre']}», {res}"[:400])

    def por_parar(self):
        """{escritorio: (hora, horario)} de lo que se para en los próximos minutos."""
        hoy, res = self.ahora(), {}
        for x in self.a.todos("SELECT * FROM horarios WHERE activo=1 AND apagar<>''"):
            t = hoy.replace(hour=int(x["apagar"][:2]), minute=int(x["apagar"][3:]), second=0, microsecond=0)
            if 0 < (t - hoy).total_seconds() <= AVISO and x["hecho_apagar"] != f"{hoy:%Y-%m-%d}" and self.toca(x, hoy):
                for e in self.escritorios(x):
                    res[e["id"]] = (t.timestamp(), x["id"])
        return res

    def limpiar(self):
        self.a.hacer("DELETE FROM horarios WHERE NOT EXISTS(SELECT 1 FROM personas p WHERE p.id=horarios.persona) "
                     "OR ambito='escritorio' AND objeto NOT IN(SELECT id FROM escritorios)")
        if self.hay_despliegues():
            self.a.hacer("DELETE FROM horarios WHERE ambito='despliegue' AND objeto NOT IN(SELECT id FROM despliegues)")
