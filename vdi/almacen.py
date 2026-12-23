"""Datos del portal: personas, sesiones, plantillas, escritorios y registro. SQLite, un solo proceso."""
import hashlib, hmac, json, os, re, secrets, sqlite3, threading, time, uuid
from .version import ESQUEMA as NUMERO, VERSION

ESQUEMA = """
CREATE TABLE IF NOT EXISTS personas(
  id INTEGER PRIMARY KEY, usuario TEXT UNIQUE NOT NULL COLLATE NOCASE, nombre TEXT NOT NULL,
  grupo TEXT NOT NULL DEFAULT '', rol TEXT NOT NULL CHECK(rol IN('admin','gestor','docente','alumno')),
  clave TEXT NOT NULL, cambiar INTEGER NOT NULL DEFAULT 0, creado REAL NOT NULL, categoria TEXT NOT NULL DEFAULT 'general',
  activa INTEGER NOT NULL DEFAULT 1, clave_desde REAL);
CREATE TABLE IF NOT EXISTS sesiones(
  huella TEXT PRIMARY KEY, persona INTEGER NOT NULL REFERENCES personas(id) ON DELETE CASCADE, caduca REAL NOT NULL);
CREATE TABLE IF NOT EXISTS suplencias(
  huella TEXT PRIMARY KEY REFERENCES sesiones(huella) ON DELETE CASCADE, admin INTEGER NOT NULL REFERENCES personas(id) ON DELETE CASCADE, volver TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS plazos(
  huella TEXT PRIMARY KEY REFERENCES sesiones(huella) ON DELETE CASCADE, fin REAL NOT NULL, proveedor TEXT, salida TEXT);
CREATE TABLE IF NOT EXISTS plantillas(
  id TEXT PRIMARY KEY, nombre TEXT NOT NULL, detalle TEXT NOT NULL DEFAULT '', volumen TEXT NOT NULL,
  estado TEXT NOT NULL, creado REAL NOT NULL, dueno INTEGER, activa INTEGER NOT NULL DEFAULT 1);
CREATE TABLE IF NOT EXISTS escritorios(
  id TEXT PRIMARY KEY, nombre TEXT NOT NULL, dueno INTEGER NOT NULL REFERENCES personas(id),
  plantilla TEXT NOT NULL REFERENCES plantillas(id), uuid TEXT UNIQUE NOT NULL, volumen TEXT NOT NULL,
  ram INTEGER NOT NULL, cpu INTEGER NOT NULL, red TEXT NOT NULL,
  estado TEXT NOT NULL, aviso TEXT NOT NULL DEFAULT '', generacion INTEGER NOT NULL DEFAULT 1, creado REAL NOT NULL, visto REAL, creador INTEGER);
CREATE TABLE IF NOT EXISTS categorias(id TEXT PRIMARY KEY, nombre TEXT NOT NULL, detalle TEXT NOT NULL DEFAULT '');
INSERT OR IGNORE INTO categorias VALUES('general','General','');
CREATE TABLE IF NOT EXISTS docencia(persona INTEGER NOT NULL REFERENCES personas(id) ON DELETE CASCADE, grupo TEXT NOT NULL, PRIMARY KEY(persona,grupo));
CREATE TABLE IF NOT EXISTS secundarios(persona INTEGER NOT NULL REFERENCES personas(id) ON DELETE CASCADE, grupo TEXT NOT NULL, PRIMARY KEY(persona,grupo));
CREATE TABLE IF NOT EXISTS compartido(tipo TEXT NOT NULL, objeto TEXT NOT NULL, con TEXT NOT NULL, valor TEXT NOT NULL DEFAULT '', PRIMARY KEY(tipo,objeto,con,valor));
CREATE TABLE IF NOT EXISTS ajustes(clave TEXT PRIMARY KEY, valor TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS sobrantes(volumen TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS registro(id INTEGER PRIMARY KEY, cuando REAL NOT NULL, quien TEXT NOT NULL, que TEXT NOT NULL,
  persona INTEGER, rol TEXT, categoria TEXT);
"""
DURACION = 12 * 3600
DESACTIVADA = "Tu cuenta está desactivada. Pregunta a tu docente o a quien gestiona las cuentas."


class Problema(Exception):
    """Error que se puede mostrar tal cual a la persona."""
    def __init__(self, texto, codigo=400):
        super().__init__(texto)
        self.codigo = codigo


class NoArranca(Exception):
    """El portal no debe ponerse en marcha con estos datos. El texto dice qué hacer. codigo: con 78 el servicio no lo reintenta."""
    codigo = 78


def cifrar(clave):
    sal = secrets.token_bytes(16)
    return "scrypt$" + sal.hex() + "$" + hashlib.scrypt(clave.encode(), salt=sal, n=2**15, r=8, p=1, maxmem=2**26).hex()


def coincide(clave, guardada):
    _, sal, valor = guardada.split("$")
    calc = hashlib.scrypt(clave.encode(), salt=bytes.fromhex(sal), n=2**15, r=8, p=1, maxmem=2**26)
    return hmac.compare_digest(calc.hex(), valor)


def validar_clave(clave):
    if not isinstance(clave, str) or not 10 <= len(clave) <= 200:
        raise Problema("La contraseña debe tener al menos 10 caracteres.")


def texto(valor, campo, maximo=60, vacio=False):
    if not isinstance(valor, str):
        raise Problema(f"Falta {campo}.")
    valor = " ".join(valor.split())
    if (not valor and not vacio) or len(valor) > maximo or not valor.isprintable():
        raise Problema(f"Revisa {campo}: entre 1 y {maximo} caracteres.")
    return valor


EXTERNA = "externa$$"       # cuenta sin contraseña propia: entra con un proveedor. No coincide con ninguna
SENUELO = cifrar(secrets.token_hex(8))
SILABAS = [c + v for c in "bdfglmnprstz" for v in "aeiou"]


def clave_temporal():
    return "-".join("".join(secrets.choice(SILABAS) for _ in range(3)) for _ in range(3)) + str(secrets.randbelow(90) + 10)


class Almacen:
    def __init__(self, ruta):
        self.db = sqlite3.connect(ruta, check_same_thread=False, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        if (n := self.db.execute("PRAGMA user_version").fetchone()[0]) > NUMERO:       # antes de escribir nada
            self.db.close()
            raise NoArranca(f"Los datos son de una versión más nueva de Pupitre (número {n}) y esta es la {VERSION} (número {NUMERO}). No se ha tocado nada. "
                            "Instala la versión nueva, o vuelve a la anterior con sus datos: bash actualizar.sh --volver")
        self.cerrojo = threading.RLock()
        self.exigir = lambda persona, clave: None       # la política de contraseñas se engancha aquí
        for orden in ("journal_mode=WAL", "synchronous=FULL", "foreign_keys=ON"):
            self.db.execute("PRAGMA " + orden)
        self._migrar()
        self.db.executescript(ESQUEMA)
        self.db.execute(f"PRAGMA user_version={NUMERO}")
        if ruta != ":memory:":
            os.chmod(ruta, 0o600)

    def _migrar(self):
        """De la versión 1 (dos roles) a la 2. SQLite no cambia un CHECK: se rehacen las tablas dentro de una transacción."""
        if self.db.execute("PRAGMA user_version").fetchone()[0] >= 2 or not self.db.execute(
                "SELECT 1 FROM sqlite_master WHERE name='personas'").fetchone():
            return
        self.db.execute("PRAGMA foreign_keys=OFF")
        self.db.execute("PRAGMA legacy_alter_table=ON")
        self.db.execute("BEGIN IMMEDIATE")
        try:
            for t in ("personas", "plantillas", "escritorios"):
                cols = ",".join(c[1] for c in self.db.execute(f"PRAGMA table_info({t})"))
                crear = re.search(rf"CREATE TABLE IF NOT EXISTS {t}\(.*?\);", ESQUEMA, re.S)[0]
                self.db.execute(f"ALTER TABLE {t} RENAME TO vieja_{t}")
                self.db.execute(crear)
                self.db.execute(f"INSERT INTO {t}({cols}) SELECT {cols} FROM vieja_{t}")
                self.db.execute(f"DROP TABLE vieja_{t}")
            if self.db.execute("PRAGMA foreign_key_check").fetchone():
                raise RuntimeError("la base de datos no ha quedado coherente")
            self.db.execute("PRAGMA user_version=2")
            self.db.execute("COMMIT")
        except BaseException:
            self.db.execute("ROLLBACK")
            raise
        self.db.execute("PRAGMA legacy_alter_table=OFF")
        self.db.execute("PRAGMA foreign_keys=ON")

    def ampliar(self, esquema, columnas):
        with self.cerrojo:
            self.db.executescript(esquema)
            for tabla, nuevas in columnas.items():
                hay = {c[1] for c in self.db.execute(f"PRAGMA table_info({tabla})")}
                for nombre, tipo in nuevas.items():
                    if nombre not in hay:       # (tipo, orden): qué valor toma en las filas que ya había
                        tipo, *orden = (tipo,) if isinstance(tipo, str) else tipo
                        self.a_la_vez((f"ALTER TABLE {tabla} ADD COLUMN {nombre} {tipo}",), *((x,) for x in orden))

    def ajuste(self, clave, defecto=None):
        f = self.uno("SELECT valor FROM ajustes WHERE clave=?", clave)
        return json.loads(f["valor"]) if f else defecto

    def ajustar(self, clave, valor):
        self.hacer("INSERT INTO ajustes VALUES(?,?) ON CONFLICT(clave) DO UPDATE SET valor=excluded.valor", clave, json.dumps(valor))

    def todos(self, sql, *args):
        with self.cerrojo:
            return [dict(f) for f in self.db.execute(sql, args)]

    def uno(self, sql, *args):
        with self.cerrojo:
            f = self.db.execute(sql, args).fetchone()
            return dict(f) if f else None

    def hacer(self, sql, *args):
        with self.cerrojo:
            return self.db.execute(sql, args)

    def anotar(self, quien, que, llave=None):
        """llave: nombre de la clave de API con la que se ha hecho, si no ha sido la persona en el portal."""
        # Se apunta el rol y la categoría de entonces: deciden quién podrá leerlo. Lo antiguo lo borra la parte «personas».
        n = self.hacer("INSERT INTO registro(cuando,quien,que,persona,rol,categoria) SELECT ?,?,?,p.id,p.rol,p.categoria "
                       "FROM (SELECT 1) LEFT JOIN personas p ON p.usuario=?", time.time(), quien, que, quien).lastrowid
        if llave:
            self.hacer("UPDATE registro SET llave=? WHERE id=?", llave, n)

    # Personas
    def hay_admin(self):
        return bool(self.uno("SELECT 1 FROM personas WHERE rol='admin'"))

    def crear_persona(self, usuario, nombre, grupo, rol, clave=None, categoria="general", cifrada=None):
        """cifrada: lo que se guarda tal cual, ya calculado por quien llama. Cifrar tarda, y dentro de una transacción pararía a todo el portal."""
        usuario = texto(usuario, "el usuario", 32).lower()
        if not re.fullmatch(r"[a-z0-9][a-z0-9._-]{1,31}", usuario):
            raise Problema("El usuario solo admite letras sin tilde, números, punto, guion y guion bajo (2 a 32).")
        nombre, grupo = texto(nombre, "el nombre"), texto(grupo or "", "el grupo", 30, vacio=True)
        if rol not in ("admin", "gestor", "docente", "alumno") or not isinstance(categoria, str) or not self.uno("SELECT 1 FROM categorias WHERE id=?", categoria):
            raise Problema("Revisa el tipo de cuenta y la categoría.")
        temporal = None
        if cifrada:
            pass
        elif clave is None:
            clave = temporal = clave_temporal()
        else:
            validar_clave(clave)
        cifrada = cifrada or cifrar(clave)
        try:
            # El número de una cuenta borrada no se repite: quien venga después no hereda nada suyo.
            cur = self.hacer("INSERT INTO personas(id,usuario,nombre,grupo,rol,clave,cambiar,creado,categoria) VALUES(1+MAX("
                             "(SELECT COALESCE(MAX(id),0) FROM personas),(SELECT COALESCE(MAX(CAST(valor AS INTEGER)),0) FROM ajustes WHERE clave='ultima_persona')),?,?,?,?,?,?,?,?)",
                             usuario, nombre, grupo, rol, cifrada, int(temporal is not None), time.time(), categoria)
        except sqlite3.IntegrityError:
            raise Problema(f"Ya existe el usuario «{usuario}».", 409)
        return cur.lastrowid, temporal

    def crear_primer_admin(self, usuario, nombre, clave):
        validar_clave(clave)
        with self.cerrojo:
            if self.hay_admin():
                raise Problema("El portal ya está configurado.", 409)
            return self.crear_persona(usuario, nombre, "", "admin", clave)[0]

    def poner_clave(self, persona, clave, cambiar=False):
        validar_clave(clave)
        if not cambiar:
            self.exigir(persona, clave)
        self.hacer("UPDATE personas SET clave=?, cambiar=?, clave_desde=? WHERE id=?", cifrar(clave), int(cambiar), time.time(), persona)
        self.hacer("DELETE FROM sesiones WHERE persona=?", persona)

    def sin_escritorios(self, persona):
        if self.uno("SELECT 1 FROM escritorios WHERE dueno=? AND estado NOT IN('papelera','desechando')", persona):
            raise Problema("Tiene escritorios. Elimínalos antes de borrar a la persona.", 409)
        if self.uno("SELECT 1 FROM escritorios WHERE dueno=?", persona):
            raise Problema("Tiene escritorios en la papelera. Bórralos del todo antes de eliminar la cuenta.", 409)

    def borrar_persona(self, persona, heredero=None):
        with self.cerrojo:
            self.sin_escritorios(persona)
            self.db.execute("BEGIN IMMEDIATE")
            try:
                self.ajustar("ultima_persona", max(persona, self.ajuste("ultima_persona", 0), self.uno("SELECT MAX(id) n FROM personas")["n"]))
                self.hacer("UPDATE plantillas SET dueno=? WHERE dueno=?", heredero, persona)
                self.hacer("UPDATE escritorios SET creador=NULL WHERE creador=?", persona)
                self.hacer("DELETE FROM compartido WHERE con='persona' AND valor=?", str(persona))
                self.hacer("DELETE FROM personas WHERE id=?", persona)
                self.db.execute("COMMIT")
            except BaseException:
                self.db.execute("ROLLBACK")
                raise

    def comprobar(self, usuario, clave):
        p = self.uno("SELECT * FROM personas WHERE usuario=?", usuario if isinstance(usuario, str) else "")
        valida = coincide(clave if isinstance(clave, str) else "", p["clave"] if p else SENUELO)
        if p and valida and not p["activa"]:
            raise Problema(DESACTIVADA, 401)        # con la contraseña bien no se descubre nada, y así no prueba hasta quedar frenado
        return p if p and valida else None

    # Sesiones: en disco solo queda la huella
    def abrir_sesion(self, persona):
        ficha = secrets.token_urlsafe(32)
        self.hacer("DELETE FROM sesiones WHERE caduca<?", time.time())
        self.hacer("INSERT INTO sesiones VALUES(?,?,?)", hashlib.sha256(ficha.encode()).hexdigest(), persona, time.time() + DURACION)
        return ficha

    def de_sesion(self, ficha):
        if not ficha:
            return None
        p = self.uno("SELECT p.*, s.huella sesion, z.proveedor entra_con, a.usuario suplente FROM sesiones s JOIN personas p ON p.id=s.persona LEFT JOIN plazos z ON z.huella=s.huella LEFT JOIN suplencias x ON x.huella=s.huella "
                     "LEFT JOIN personas a ON a.id=x.admin WHERE s.huella=? AND s.caduca>? AND p.activa=1 AND (x.huella IS NULL OR a.activa=1 AND a.rol='admin')", hashlib.sha256(ficha.encode()).hexdigest(), time.time())
        if p and (p["suplente"] or p["entra_con"]):     # administración viendo como otra persona, o quien entra por su proveedor: esa contraseña no la usan
            p["cambiar"] = 0
        return p

    def cerrar_sesion(self, ficha):
        self.hacer("DELETE FROM sesiones WHERE huella=?", hashlib.sha256((ficha or "").encode()).hexdigest())

    # Escritorios
    def uuid_libre(self):
        """Identificador para una máquina. Sus seis primeras cifras son las de sus direcciones MAC (motor.mac): que no las tenga otra."""
        while self.uno("SELECT 1 FROM escritorios WHERE substr(uuid,1,6)=?", (u := str(uuid.uuid4()))[:6]):
            pass
        return u

    def nuevo_escritorio(self, nombre, dueno, plantilla, ram, cpu, red, prefijo, creador=None):
        i = uuid.uuid4().hex[:12]
        self.hacer("INSERT INTO escritorios(id,nombre,dueno,plantilla,uuid,volumen,ram,cpu,red,estado,creado,creador) "
                   "VALUES(?,?,?,?,?,?,?,?,?,'creando',?,?)",
                   i, nombre, dueno, plantilla, self.uuid_libre(), f"{prefijo}-{i}-g1.qcow2", ram, cpu, red, time.time(), creador)
        return self.escritorio(i)

    def escritorio(self, i):
        return self.uno("SELECT * FROM escritorios WHERE id=?", i)

    def marcar(self, i, estado, aviso=""):
        self.hacer("UPDATE escritorios SET estado=?, aviso=? WHERE id=?", estado, aviso, i)

    def a_la_vez(self, *ordenes):
        """Todas o ninguna, también si el portal se cae en medio. Cada orden: (sql, argumento, …)."""
        with self.cerrojo:
            self.db.execute("BEGIN IMMEDIATE")
            try:
                for sql, *args in ordenes:
                    self.db.execute(sql, args)
                self.db.execute("COMMIT")
            except BaseException:
                self.db.execute("ROLLBACK")
                raise

    def cambiar_disco(self, i, viejo, nuevo, generacion, *ademas, guardar=None):
        """El disco viejo queda apuntado para borrarlo, o guardado con la orden «guardar», aunque el portal caiga aquí."""
        self.a_la_vez(guardar or ("INSERT OR IGNORE INTO sobrantes VALUES(?)", viejo), ("DELETE FROM sobrantes WHERE volumen=?", nuevo),
                      ("UPDATE escritorios SET volumen=?, generacion=? WHERE id=?", nuevo, generacion, i), *ademas)
