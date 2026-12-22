"""Qué ha pasado y cuándo: acciones, entradas y salidas, y horas de uso de cada escritorio. Con fecha de borrado."""
import datetime, hashlib, time, unicodedata
from .almacen import Problema
from .permisos import alcance

ESQUEMA = """
CREATE TABLE IF NOT EXISTS accesos(
  n INTEGER PRIMARY KEY, huella TEXT, persona INTEGER NOT NULL, usuario TEXT NOT NULL, nombre TEXT NOT NULL, rol TEXT NOT NULL, grupo TEXT NOT NULL,
  categoria TEXT NOT NULL, desde REAL NOT NULL, hasta REAL, direccion TEXT NOT NULL DEFAULT '', suplente TEXT);
CREATE INDEX IF NOT EXISTS accesos_huella ON accesos(huella);
CREATE INDEX IF NOT EXISTS accesos_persona ON accesos(persona, desde);
CREATE INDEX IF NOT EXISTS accesos_desde ON accesos(desde);
CREATE TRIGGER IF NOT EXISTS sesion_abre AFTER INSERT ON sesiones BEGIN
  INSERT INTO accesos(huella,persona,usuario,nombre,rol,grupo,categoria,desde)
  SELECT NEW.huella,id,usuario,nombre,rol,grupo,categoria,unixepoch('now','subsec') FROM personas WHERE id=NEW.persona; END;
CREATE TRIGGER IF NOT EXISTS sesion_cierra AFTER DELETE ON sesiones BEGIN
  UPDATE accesos SET hasta=MIN(OLD.caduca,unixepoch('now','subsec')), huella=NULL WHERE huella=OLD.huella; END;
CREATE TRIGGER IF NOT EXISTS suplencia_cierra AFTER DELETE ON suplencias BEGIN DELETE FROM sesiones WHERE huella IN(OLD.volver,OLD.huella); END;
CREATE TABLE IF NOT EXISTS usos(
  n INTEGER PRIMARY KEY, escritorio TEXT NOT NULL, titulo TEXT NOT NULL, persona INTEGER NOT NULL, usuario TEXT NOT NULL, nombre TEXT NOT NULL, rol TEXT NOT NULL,
  grupo TEXT NOT NULL, categoria TEXT NOT NULL, ram INTEGER NOT NULL, cpu INTEGER NOT NULL, desde REAL NOT NULL, hasta REAL NOT NULL, abierto INTEGER NOT NULL DEFAULT 1);
CREATE INDEX IF NOT EXISTS usos_abierto ON usos(escritorio) WHERE abierto=1;
CREATE INDEX IF NOT EXISTS usos_hasta ON usos(hasta);
"""
ENCENDIDO = ("arrancando", "listo", "apagando", "guardando")
CONSERVAR = {"acciones": 365, "entradas": 180, "uso": 365}      # días
TOPE = 300_000                                                  # filas por tabla, pase lo que pase
TABLAS = {"acciones": ("registro", "id", "cuando"), "entradas": ("accesos", "n", "desde"), "uso": ("usos", "n", "hasta")}
POR = {"persona": ("u.id", "MAX(u.nombre)", "MAX(u.usuario)"), "grupo": ("u.categoria||'/'||u.grupo", "MAX(u.grupo)", "MAX(u.categoria)"),
       "escritorio": ("u.escritorio", "MAX(u.titulo)", "MAX(u.nombre)")}


def huella(ficha):
    return hashlib.sha256((ficha or "").encode()).hexdigest()


def fechas(d, dias=30, maximo=3660):
    """(desde, hasta) en segundos a partir de «AAAA-MM-DD», ambos días incluidos, en la hora del servidor."""
    try:
        fin = datetime.date.fromisoformat(d["hasta"]) if d.get("hasta") else datetime.date.today()
        ini = datetime.date.fromisoformat(d["desde"]) if d.get("desde") else fin - datetime.timedelta(dias - 1)
        if not (2000 <= ini.year and fin.year <= 2200 and 0 <= (fin - ini).days < maximo):
            raise ValueError
    except (ValueError, TypeError):
        raise Problema("Revisa las fechas.")
    return medianoche(ini), medianoche(fin + datetime.timedelta(1))


def medianoche(d):
    return datetime.datetime(d.year, d.month, d.day).timestamp()


def fecha(x):
    return datetime.datetime.fromtimestamp(x).strftime("%Y-%m-%d %H:%M:%S") if x else ""


def llano(t):
    """Para buscar sin mirar tildes ni mayúsculas. El lower() de SQLite no toca «Á» ni «Ñ»."""
    return "".join(c for c in unicodedata.normalize("NFD", t or "") if not unicodedata.combining(c)).lower()


class Historial:
    def __init__(self, almacen):
        self.a = almacen
        almacen.db.create_function("llano", 1, llano, deterministic=True)

    # Horas de uso
    def cambio(self, e):
        abierto = self.a.uno("SELECT n FROM usos WHERE escritorio=? AND abierto=1", e["id"])
        if e["estado"] in ENCENDIDO and not abierto:
            ahora = time.time()
            self.a.hacer("INSERT INTO usos(escritorio,titulo,persona,usuario,nombre,rol,grupo,categoria,ram,cpu,desde,hasta) "
                         "SELECT ?,?,id,usuario,nombre,rol,grupo,categoria,?,?,?,? FROM personas WHERE id=?", e["id"], e["nombre"], e["ram"], e["cpu"], ahora, ahora, e["dueno"])
        elif abierto and e["estado"] not in ENCENDIDO:
            self.a.hacer("UPDATE usos SET hasta=?, abierto=0 WHERE n=?", time.time(), abierto["n"])

    def otro_dueno(self, e):
        self.cambio({**e, "estado": "apagado"})
        self.cambio(e)

    def retomar(self, vivos):
        """Al volver el portal: lo que se apagó mientras tanto acaba en el último latido; lo que sigue vivo, sigue contando."""
        for f in self.a.todos("SELECT u.n, e.uuid FROM usos u LEFT JOIN escritorios e ON e.id=u.escritorio WHERE u.abierto=1"):
            if f["uuid"] not in vivos:
                self.a.hacer("UPDATE usos SET abierto=0 WHERE n=?", f["n"])
        for e in self.a.todos("SELECT * FROM escritorios"):
            if e["uuid"] in vivos and e["estado"] in ENCENDIDO:
                self.cambio(e)
        self.latido()

    def latido(self):
        self.a.hacer("UPDATE usos SET hasta=? WHERE abierto=1", time.time())

    def uso(self, persona, desde, hasta, por="persona", grupo=None):
        if por not in POR:
            raise Problema("Revisa la consulta.")
        donde, args = alcance(persona, "u")
        base = "FROM (SELECT persona id, escritorio, titulo, usuario, nombre, rol, grupo, categoria, ram, desde, hasta FROM usos WHERE hasta>? AND desde<?) u WHERE " + donde
        args = [desde, hasta, *args]
        if grupo is not None:
            base, args = base + " AND u.categoria||'/'||u.grupo=?", [*args, grupo]
        self.latido()
        clave, nombre, detalle = POR[por]
        filas = self.a.todos(f"SELECT {clave} clave, {nombre} nombre, {detalle} detalle, COUNT(*) veces, COUNT(DISTINCT u.id) personas, SUM(MIN(u.hasta,?)-MAX(u.desde,?)) segundos, "
                             f"MAX(u.hasta) ultimo {base} GROUP BY 1 ORDER BY segundos DESC LIMIT 1000", hasta, desde, *args)
        tramos = self.a.todos(f"SELECT u.id, u.desde, u.hasta {base}", *args)
        cortes, d = [], datetime.date.fromtimestamp(desde)
        while (t := medianoche(d)) < hasta:
            cortes.append(t)
            d += datetime.timedelta(1)
        dias, pasos, i0 = [0.0] * len(cortes), [], cortes[0]
        fines = cortes[1:] + [hasta]
        for x in tramos:
            a, b = max(x["desde"], desde), min(x["hasta"], hasta)
            pasos += [(a, 1), (b, -1)]
            i = max(0, min(len(cortes) - 1, int((a - i0) // 86400)))
            while i and cortes[i] > a:          # los días de cambio de hora no duran 24 horas
                i -= 1
            while i < len(cortes) and cortes[i] < b:
                dias[i] += max(0, min(b, fines[i]) - max(a, cortes[i]))
                i += 1
        cuantos = pico = 0
        for _, s in sorted(pasos):
            cuantos += s
            pico = max(pico, cuantos)
        return {"filas": filas, "dias": [[datetime.date.fromtimestamp(c).isoformat(), round(s)] for c, s in zip(cortes, dias)],
                "segundos": round(sum(dias)), "personas": len({x["id"] for x in tramos}), "pico": pico, "arranques": len(tramos)}

    # Acciones y entradas
    def acciones(self, persona, d, limite=200):
        donde, args = alcance(persona, "u")
        sql = ("SELECT u.n, u.cuando, u.quien, u.que, u.llave FROM (SELECT id n, cuando, quien, que, llave, COALESCE(persona,0) id, COALESCE(rol,'admin') rol, COALESCE(categoria,'') categoria, '' grupo "
               f"FROM registro) u WHERE {donde}")
        if d.get("quien"):
            sql += " AND instr(llano(u.quien),llano(?))>0"; args.append(d["quien"].strip())
        if d.get("accion"):
            sql += " AND substr(u.que||' ',1,instr(u.que||' ',' ')-1)=?"; args.append(d["accion"])
        if d.get("texto"):
            sql += " AND instr(llano(u.que||' '||COALESCE(u.llave,'')),llano(?))>0"; args.append(d["texto"].strip())
        return self._pagina(sql, args, d, "u.cuando", "u.n", limite)

    def verbos(self, persona):
        donde, args = alcance(persona, "u")
        return [x["v"] for x in self.a.todos("SELECT DISTINCT substr(que||' ',1,instr(que||' ',' ')-1) v FROM (SELECT que, COALESCE(persona,0) id, COALESCE(rol,'admin') rol, "
                                             f"COALESCE(categoria,'') categoria, '' grupo FROM registro ORDER BY id DESC LIMIT 20000) u WHERE {donde} ORDER BY 1", *args)]

    def entradas(self, persona, d, limite=200):
        donde, args = alcance(persona, "u")
        sql = ("SELECT u.n, u.usuario, u.nombre, u.grupo, u.categoria, u.desde, COALESCE(u.hasta, CASE WHEN u.viva THEN NULL ELSE u.desde END) hasta, u.viva, u.direccion, u.suplente FROM "
               "(SELECT a.*, a.persona id, EXISTS(SELECT 1 FROM sesiones s WHERE s.huella=a.huella AND s.caduca>unixepoch()) viva FROM accesos a) u WHERE " + donde.replace("u.id", "u.persona"))
        if d.get("quien"):
            sql += " AND (instr(llano(u.usuario),llano(?))>0 OR instr(llano(u.nombre),llano(?))>0)"; args += [d["quien"].strip()] * 2
        if d.get("grupo"):
            sql += " AND u.grupo=?"; args.append(d["grupo"])
        return self._pagina(sql, args, d, "u.desde", "u.n", limite)

    def _pagina(self, sql, args, d, cuando, orden, limite):
        if d.get("desde") or d.get("hasta"):
            a, b = fechas(d, 3000)
            sql += f" AND {cuando}>=? AND {cuando}<?"; args += [a, b]
        if str(d.get("antes") or "").isdigit():
            sql += f" AND {orden}<?"; args.append(int(d["antes"][:15]))
        return self.a.todos(f"{sql} ORDER BY {orden} DESC LIMIT {int(limite)}", *args)

    # Conservación
    def conservar(self):
        return {**CONSERVAR, **self.a.ajuste("conservacion", {})}

    def poner_conservar(self, d):
        if not isinstance(d, dict) or set(d) != set(CONSERVAR) or any(type(v) is not int or not 7 <= v <= 3650 for v in d.values()):
            raise Problema("Pon entre 7 y 3650 días en cada apartado.")
        self.a.ajustar("conservacion", d)
        self.limpiar()

    def limpiar(self):
        self.a.hacer("DELETE FROM sesiones WHERE caduca<?", time.time())
        for que, dias in self.conservar().items():
            tabla, n, cuando = TABLAS[que]
            viva = " AND abierto=0" if que == "uso" else " AND huella IS NULL" if que == "entradas" else ""
            self.a.hacer(f"DELETE FROM {tabla} WHERE {cuando}<?{viva}", time.time() - dias * 86400)
            self.a.hacer(f"DELETE FROM {tabla} WHERE {n}<=(SELECT MAX({n}) FROM {tabla})-?", TOPE)
