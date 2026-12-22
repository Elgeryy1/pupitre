"""Comprobaciones de una práctica: qué se pregunta a un escritorio y cómo se juzga lo que contesta.
Dentro del escritorio solo se recogen hechos; se comparan aquí, para no llevar hasta allí lo que se espera encontrar.
Quien usa el escritorio es administrador en él: puede leer la orden mientras corre y puede contestar lo que quiera."""
import base64, re, time, uuid
from .almacen import Problema, texto
from .archivos import Mudo
from . import windows
from .windows import preguntas

MAX_CRITERIOS, MAX_TIEMPO, MAX_TOTAL = 30, 60, 300       # segundos: por criterio y entre todos
LEIDO, ENSENADO, LINEAS = 256 * 1024, 1500, 30           # lo que se lee, y lo que se guarda como prueba
RUTA = re.compile(r"(/|~/|[A-Za-z]:[\\/])[^\0-\x1f\x7f]{0,299}")
NOMBRE = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,62}\$?")

# Lo que rellena quien crea la práctica. De aquí salen el formulario, la validación y la ayuda para un agente externo.
# clase: ruta, linea, orden (varias líneas), nombre, entero, si, opcion
def _c(nombre, etiqueta, clase, **x):
    return {"nombre": nombre, "etiqueta": etiqueta, "clase": clase, **x}


TIPOS = {
    "archivo": ("Un archivo existe o contiene algo", [
        _c("ruta", "Archivo o carpeta", "ruta", ejemplo="~/practica/index.html", ayuda="~/ es la carpeta personal de quien usa el escritorio."),
        _c("contiene", "Contiene este texto", "linea", vacio=True, ayuda="Opcional. Da igual cuántos espacios haya entre palabras.")]),
    "paquete": ("Un paquete está instalado", [_c("paquete", "Paquete", "nombre", patron=r"[a-zA-Z0-9][a-zA-Z0-9+._:-]{0,99}", ejemplo="apache2", ayuda="En Windows, parte del nombre de un programa instalado.")]),
    "servicio": ("Un servicio está en marcha", [
        _c("servicio", "Servicio", "nombre", patron=r"[A-Za-z0-9_][A-Za-z0-9@_.:-]{0,99}", ejemplo="apache2"),
        _c("arranque", "También tiene que iniciarse solo con el equipo", "si")]),
    "puerto": ("Un puerto está escuchando", [
        _c("puerto", "Puerto", "entero", minimo=1, maximo=65535, ejemplo="80"),
        _c("protocolo", "Protocolo", "opcion", opciones=[["tcp", "TCP"], ["udp", "UDP"]])]),
    "web": ("Una página web local responde", [
        _c("puerto", "Puerto", "entero", minimo=1, maximo=65535, ejemplo="80"),
        _c("camino", "Página", "linea", patron=r"/[!-~]{0,300}", defecto="/", ejemplo="/"),
        _c("sitio", "Nombre del sitio", "nombre", vacio=True, patron=r"[A-Za-z0-9][A-Za-z0-9.-]{0,252}", ejemplo="tienda.local", ayuda="Opcional: para sitios virtuales."),
        _c("contiene", "La página contiene este texto", "linea", vacio=True)]),
    "usuario": ("Un usuario existe", [
        _c("usuario", "Usuario", "nombre", ejemplo="maria"),
        _c("grupo", "Pertenece al grupo", "nombre", vacio=True, ejemplo="ventas")]),
    "grupo": ("Un grupo existe", [_c("grupo", "Grupo", "nombre", ejemplo="ventas")]),
    "permisos": ("Permisos y dueño de un archivo", [
        _c("ruta", "Archivo o carpeta", "ruta", ejemplo="/srv/ventas"),
        _c("modo", "Permisos", "nombre", vacio=True, patron=r"[0-7]{3,4}", ejemplo="750"),
        _c("dueno", "Dueño", "nombre", vacio=True, ejemplo="root"),
        _c("grupo", "Grupo", "nombre", vacio=True, ejemplo="ventas")]),
    "orden": ("El resultado de una orden", [
        _c("orden", "Orden", "orden", maximo=4000, ejemplo="apache2ctl configtest", ayuda="Se ejecuta dentro del escritorio, con bash en Linux y con PowerShell en Windows."),
        _c("como", "Se ejecuta como", "opcion", opciones=[["admin", "Administración (root)"], ["persona", "Quien usa el escritorio"]]),
        _c("codigo", "Código de salida", "entero", minimo=0, maximo=255, vacio=True, defecto=0, ayuda="0 es que ha ido bien. Vacío: vale cualquiera."),
        _c("salida", "Salida esperada", "linea", vacio=True, ayuda="Opcional."),
        _c("compara", "La salida", "opcion", opciones=[["contiene", "Contiene ese texto"], ["igual", "Es exactamente ese texto"]])]),
}


def parrafo(valor, campo, maximo, vacio=True):
    """Texto de varias líneas."""
    if not isinstance(valor, str):
        raise Problema(f"Falta {campo}.")
    valor = valor.replace("\r\n", "\n").replace("\r", "\n").strip()
    if len(valor) > maximo or not valor and not vacio:
        raise Problema(f"Revisa {campo}: entre 1 y {maximo} caracteres.")
    if any(not c.isprintable() and c not in "\n\t" for c in valor):
        raise Problema(f"Hay caracteres no válidos en {campo}.")
    return valor


def _campo(f, d, donde):
    n, clase = f["nombre"], f["clase"]
    v, que = d.get(n, f.get("defecto")), f"«{f['etiqueta']}» en {donde}"
    if clase == "si":
        return v is True
    if clase == "opcion":
        v = v or f["opciones"][0][0]
        if v not in [o[0] for o in f["opciones"]]:
            raise Problema(f"Revisa {que}.")
        return v
    if v is None or v == "":
        if f.get("vacio"):
            return None if clase == "entero" else ""
        raise Problema(f"Falta {que}.")
    if clase == "entero":
        if type(v) is not int or not f["minimo"] <= v <= f["maximo"]:
            raise Problema(f"Revisa {que}: entre {f['minimo']} y {f['maximo']}.")
        return v
    if clase == "orden":
        return parrafo(v, que, f["maximo"], False)
    v = texto(v, que, 300)
    patron = {"ruta": RUTA, "nombre": NOMBRE}.get(clase)
    if f.get("patron"):
        patron = re.compile(f["patron"])
    if patron and not patron.fullmatch(v):
        raise Problema(f"Revisa {que}." + (" Escribe la ruta completa: desde / o ~/ y, en Windows, desde C:\\ o ~/." if clase == "ruta" else ""))
    return v


def revisar(lista):
    """Criterios tal como se guardan. Lo que no se conoce se descarta; lo que está mal se dice."""
    if not isinstance(lista, list) or len(lista) > MAX_CRITERIOS:
        raise Problema(f"El máximo es {MAX_CRITERIOS} criterios.")
    res, usados = [], set()
    for n, x in enumerate(lista, 1):
        donde = f"el criterio {n}"
        c = x.get("comprobacion") if isinstance(x, dict) else None
        if not isinstance(c, dict) or not isinstance(c.get("tipo"), str) or c["tipo"] not in TIPOS:
            raise Problema(f"Elige qué se comprueba en {donde}.")
        puntos, tiempo = x.get("puntos"), x.get("tiempo", 10)
        if type(puntos) not in (int, float) or not 0 < puntos <= 100:
            raise Problema(f"Revisa los puntos en {donde}: más de 0 y hasta 100.")
        if type(tiempo) is not int or not 1 <= tiempo <= MAX_TIEMPO:
            raise Problema(f"Revisa el tiempo máximo en {donde}: entre 1 y {MAX_TIEMPO} segundos.")
        i = x.get("id")
        if not isinstance(i, str) or not re.fullmatch(r"[a-z0-9]{8}", i) or i in usados:
            i = uuid.uuid4().hex[:8]
        usados.add(i)
        res.append({"id": i, "texto": texto(x.get("texto"), f"el texto en {donde}", 200), "puntos": round(puntos, 2) or 0.01, "oculto": x.get("oculto") is True,
                    "pista": texto(x.get("pista") or "", f"la pista en {donde}", 300, vacio=True), "tiempo": tiempo,
                    "comprobacion": {"tipo": c["tipo"], **{f["nombre"]: _campo(f, c, donde) for f in TIPOS[c["tipo"]][1]}}})
        if c["tipo"] == "permisos" and not any(res[-1]["comprobacion"][k] for k in ("modo", "dueno", "grupo")):
            raise Problema(f"Di qué permisos, dueño o grupo tiene que haber en {donde}.")
    if sum(x["tiempo"] for x in res) > MAX_TOTAL:
        raise Problema(f"Entre todos los criterios no se puede pasar de {MAX_TOTAL // 60} minutos de tiempo máximo.")
    return res


# ---- Dentro del escritorio. Los datos llegan siempre como argumentos, nunca pegados al guion.
BASE = r"""PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin; LC_ALL=C.UTF-8; export PATH LC_ALL
u=$(getent passwd 1000); n=${u%%:*}; h=$(echo "$u" | cut -d: -f6)
ruta() { case "$1" in "~/"*) printf %s "${h:-/root}/${1#??}";; *) printf %s "$1";; esac; }
"""
GUIONES = {
    "archivo": 'r=$(ruta "$1"); [ -e "$r" ] || exit 3; [ -n "$2" ] || { ls -ld -- "$r"; exit 0; }; [ -d "$r" ] && exit 4; [ -r "$r" ] || exit 5; head -c "$3" -- "$r"',
    "paquete": "if command -v dpkg-query >/dev/null; then dpkg-query -W -f '${Status} ${Version}' \"$1\" 2>&1; elif command -v rpm >/dev/null; then rpm -q \"$1\" && echo ' ok installed '; else exit 127; fi",
    "servicio": 'command -v systemctl >/dev/null || exit 127; systemctl is-active "$1"; systemctl is-enabled "$1" 2>&1; exit 0',
    "puerto": 'command -v ss >/dev/null || exit 127; ss -Hln"$2" "sport = :$1"',
    "web": 'command -v curl >/dev/null || exit 127; [ -z "$3" ] || set -- "$1" "$2" "$3" "$4" "$5" -H "Host: $3"; p=$1; c=$2; t=$4; k=$5; shift 5; '
           '{ curl -sS -g -i -m "$t" --noproxy "*" "$@" -- "http://127.0.0.1:$p$c" 2>&1; } | head -c "$k"',
    "usuario": 'getent passwd "$1" || exit 3; id -nG "$1"',
    "grupo": 'getent group "$1" || exit 3',
    "permisos": 'r=$(ruta "$1"); [ -e "$r" ] || [ -L "$r" ] || exit 3; stat -c "%a %U %G" -- "$r"',
    # «timeout» abre su propio grupo de procesos: al acabar se mata entero, también lo que la orden haya dejado detrás.
    "orden": r"""b=$(command -v bash || echo /bin/sh); exec 4>&1
if [ "$2" = persona ]; then [ -n "$n" ] || exit 126; cd "$h" 2>/dev/null; set -- "$1" "$3" "$4" runuser -u "$n" -- env HOME="$h" USER="$n" LOGNAME="$n" "$b" -c "$1"
else cd /root; set -- "$1" "$3" "$4" env HOME=/root USER=root LOGNAME=root "$b" -c "$1"; fi
t=$2; k=$3; shift 3
c=$({ { timeout -k 2 "$t" "$@" 2>&1 </dev/null 3>&- 4>&- & p=$!; wait $p; echo $? >&3; kill -KILL -$p 2>/dev/null; } | { head -c "$k"; cat >/dev/null; } >&4; } 3>&1)
exit "$c" """,
}


def _args(x):
    c, tope = x["comprobacion"], str(LEIDO + 1)
    return {"archivo": lambda: [c["ruta"], "1" if c["contiene"] else "", tope], "paquete": lambda: [c["paquete"]], "servicio": lambda: [c["servicio"]],
            "puerto": lambda: [str(c["puerto"]), c["protocolo"][0]], "web": lambda: [str(c["puerto"]), c["camino"], c["sitio"], str(x["tiempo"]), tope],
            "usuario": lambda: [c["usuario"]], "grupo": lambda: [c["grupo"]], "permisos": lambda: [c["ruta"]],
            "orden": lambda: [c["orden"], c["como"], str(x["tiempo"]), tope]}[c["tipo"]]()


class Tarda(Exception):
    """Lleva lo que haya llegado a escribir."""


def preguntar(inv, x):
    """(código, salida) de una comprobación. Lo que se pase de tiempo se mata dentro, y aquí tampoco se espera más."""
    if isinstance(inv, windows.Invitado):
        return preguntas.preguntar(inv, x, _args(x), Tarda)
    libre = x["comprobacion"]["tipo"] == "orden"
    fuera = x["tiempo"] + (4 if libre else 0)           # una orden libre ya trae dentro su límite: este es por si se escapa
    r = inv.ga("guest-exec", path="/bin/sh", arg=["-c", 'exec timeout -k 2 "$@"', "sh", str(fuera), "/bin/sh", "-c", BASE + GUIONES[x["comprobacion"]["tipo"]], "sh", *_args(x)], **{"capture-output": True})
    t, pausa = time.monotonic(), 0.03
    fin = t + fuera + 5
    while time.monotonic() < fin:
        s = inv.ga("guest-exec-status", pid=r["pid"])
        if s.get("exited"):
            codigo = int(s.get("exitcode", 128 + int(s.get("signal", 0))))
            if not 0 <= codigo <= 255:
                raise ValueError(codigo)
            salida = base64.b64decode(s.get("out-data") or "")[:LEIDO + 1]
            if codigo in (124, 137) and time.monotonic() - t > x["tiempo"] - 0.5:
                raise Tarda(salida)
            return codigo, salida
        time.sleep(pausa)
        pausa = min(0.3, pausa * 1.5)
    raise Tarda(b"")


# ---- Aquí se juzga. Todo lo que sigue lee texto que ha escrito el escritorio.
def ensenar(b):
    """Prueba para personas: sin secuencias de terminal ni caracteres invisibles, y corta. Dice siempre si falta algo."""
    t = re.sub(r"\x1b\[[0-9;?]{0,20}[A-Za-z]", "", b[:12000].decode(errors="replace")).replace("\r\n", "\n").rstrip()
    t = "".join(c if c in "\n\t" or c.isprintable() else "·" for c in t)
    l = t.split("\n")
    corto = "\n".join(l[:LINEAS])[:ENSENADO]
    return corto + ("\n… (recortado)" if len(corto) < len(t) or len(b) > 12000 else "")


llano = lambda t: " ".join(t.split())


def _lineas(b, busca):
    """La primera línea donde aparece lo buscado, si cabe en una."""
    for l in b.split(b"\n"):
        if busca in llano(l.decode(errors="replace")):
            return l[:2000]
    return b


def _contiene(b, busca, que):
    if busca in llano(b.decode(errors="replace")):
        return True, f"{que} contiene el texto.", _lineas(b, busca)
    if len(b) > LEIDO:
        return None, f"{que} es muy grande: el texto no está en los primeros {LEIDO // 1024} KB y el resto no se ha mirado.", b
    return False, f"{que} no contiene el texto.", b


def juzgar(x, codigo, b):
    """(pasa, frase, prueba). pasa: True, False o None si no se ha podido comprobar. La frase es nuestra; la prueba, del escritorio."""
    c = x["comprobacion"]
    tipo = c["tipo"]
    if codigo == 127 and tipo != "orden":
        return None, "A este sistema le falta el programa con el que se comprueba.", b
    t = b.decode(errors="replace")
    if tipo == "archivo":
        if codigo in (3, 4, 5):
            return {3: (False, "No existe.", b""), 4: (False, "Es una carpeta, no un archivo.", b""), 5: (None, "No se puede leer.", b"")}[codigo]
        if codigo:
            return None, "No se ha podido leer.", b
        return _contiene(b, c["contiene"], "El archivo") if c["contiene"] else (True, "Existe.", b)
    if tipo == "paquete":
        si = codigo == 0 and " ok installed" in t
        return si, "Está instalado." if si else "No está instalado.", b
    if tipo == "servicio":
        l = (t.split("\n") + ["", ""])[:2]
        marcha, solo = l[0].strip() == "active", l[1].strip() in ("enabled", "alias", "generated")
        if not marcha:
            return False, "No está en marcha.", b
        if c["arranque"] and not solo:
            return False, "Está en marcha, pero no se inicia solo con el equipo.", b
        return True, "Está en marcha" + (" y se inicia solo." if c["arranque"] else "."), b
    if tipo == "puerto":
        if codigo:
            return None, "No se han podido mirar los puertos.", b
        return bool(t.strip()), "Hay algo escuchando." if t.strip() else "Nadie escucha en ese puerto.", b
    if tipo == "web":
        m = re.match(r"HTTP/[0-9.]{1,4} ([0-9]{3})", t)
        if not m:
            return False, "No responde ninguna página.", b
        if m[1][0] != "2":
            return False, f"Responde con el código {m[1]}.", b
        cuerpo = b.partition(b"\r\n\r\n")[2]
        return _contiene(cuerpo, c["contiene"], "La página") if c["contiene"] else (True, "La página responde.", cuerpo)
    if tipo == "usuario":
        if codigo:
            return False, "No existe.", b""
        grupos = (t.strip().split("\n") or [""])[-1].split()
        if c["grupo"] and c["grupo"] not in grupos:
            return False, "Existe, pero no pertenece al grupo.", b
        return True, "Existe" + (" y pertenece al grupo." if c["grupo"] else "."), b
    if tipo == "grupo":
        return (True, "Existe.", b) if codigo == 0 else (False, "No existe.", b"")
    if tipo == "permisos":
        if codigo == 3:
            return False, "No existe.", b""
        l = t.split()
        if codigo or len(l) != 3 or not re.fullmatch(r"[0-7]{1,4}", l[0]):
            return None, "No se han podido leer los permisos.", b
        mal = [n for n, v, hay in (("los permisos", c["modo"] and int(c["modo"], 8), int(l[0], 8)), ("el dueño", c["dueno"], l[1]), ("el grupo", c["grupo"], l[2])) if v not in ("", hay)]
        return not mal, "No coinciden: " + ", ".join(mal) + "." if mal else "Coincide.", b
    if codigo == 126 and not b and c["como"] == "persona":
        return None, "No se ha encontrado la cuenta de quien usa el escritorio.", b
    if c["codigo"] is not None and codigo != c["codigo"]:
        return False, f"Ha salido con el código {codigo} y se esperaba {c['codigo']}.", b
    if not c["salida"]:
        return True, f"Ha salido con el código {codigo}.", b
    if c["compara"] == "igual":
        si = llano(t) == llano(c["salida"]) and len(b) <= LEIDO
        return si, "La salida es la esperada." if si else "La salida no es la esperada.", b
    return _contiene(b, c["salida"], "La salida")


def ejecutar(abrir, criterios):
    """Corrige un escritorio: [{id, pasa, dice, salida, ms}]. Un criterio que falla no para a los demás. Bloquea: va en un hilo."""
    res, mudo, inv, fin = [], 0, None, time.monotonic() + sum(x["tiempo"] for x in criterios) + 30
    for x in criterios:
        t, b = time.monotonic(), b""
        try:
            if mudo >= 2 or t > fin:                    # no se insiste con una máquina que no contesta: hay una clase esperando
                raise Mudo("El escritorio ha dejado de responder.")
            inv = inv or abrir()
            pasa, dice, b = juzgar(x, *preguntar(inv, x))
            mudo = 0
        except Tarda as err:
            b, pasa, dice = err.args[0], None, f"Ha tardado más de {x['tiempo']} segundos y se ha parado."
        except Problema as err:
            pasa, dice, mudo = None, str(err), mudo + 1
        except Exception:                               # el agente puede contestar cualquier cosa
            pasa, dice = None, "El escritorio ha contestado algo que no se entiende."
        res.append({"id": x["id"], "pasa": pasa, "dice": dice, "salida": ensenar(b), "ms": round((time.monotonic() - t) * 1000)})
    return res


def puntuar(criterios, resultados):
    """La nota es solo una propuesta. Lo que no se ha podido comprobar no suma, pero se cuenta aparte: no es un cero."""
    por = {r["id"]: r["pasa"] for r in resultados}
    maximo = sum(x["puntos"] for x in criterios)
    puntos = sum(x["puntos"] for x in criterios if por.get(x["id"]) is True)
    return {"puntos": round(puntos, 2), "maximo": round(maximo, 2), "propuesta": round(10 * puntos / maximo, 2) if maximo else 0, "dudas": sum(por.get(x["id"]) is None for x in criterios)}
