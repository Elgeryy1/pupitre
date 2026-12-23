"""Comprueba que un Pupitre, o el doble, cumple PUPITRE.md. Solo biblioteca estándar.
Uso: PUPITRE_CONEXION=… PUPITRE_SECRETO=… python contrato.py http://127.0.0.1:8147 [entregas]
Crea una cuenta de alumno de prueba y un escritorio: solo contra una instalación de pruebas. Con «entregas» guarda, abre y suelta una máquina."""
import hashlib, hmac, json, os, secrets, ssl, sys, time, urllib.error, urllib.parse, urllib.request, uuid

URL, CONEXION, SECRETO = sys.argv[1].rstrip("/"), os.environ["PUPITRE_CONEXION"], os.environ["PUPITRE_SECRETO"]
ALUMNO, DOCENTE = {"id": "900001", "rol": "alumno", "nombre": "Prueba Contrato"}, {"id": "900002", "rol": "docente"}
SIN_CERTIFICADO = ssl._create_unverified_context() if os.environ.get("SIN_CERTIFICADO") else None      # una instancia de pruebas con el suyo
malos = 0


def ok(que, v, dato=""):
    global malos
    malos += not v
    print("OK   " if v else "FALLO", que, "" if v else dato)


def firma(*l): return hmac.new(SECRETO.encode(), "\n".join(["PUPITRE-MOODLE-1", *map(str, l)]).encode(), "sha256").hexdigest()


def manda(ruta, cabeceras, cuerpo):
    try:
        with urllib.request.urlopen(urllib.request.Request(URL + ruta, cuerpo, {"Content-Type": "application/json", **cabeceras}), timeout=20, context=SIN_CERTIFICADO) as r:
            return r.status, r.headers, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.headers, e.read()


def cabeceras(ruta, cuerpo, fecha=None, unica=None):
    fecha, unica = fecha or int(time.time()), unica or secrets.token_hex(16)
    return {"X-Pupitre-Conexion": CONEXION, "X-Pupitre-Fecha": str(fecha), "X-Pupitre-Unica": unica, "X-Pupitre-Firma": firma("peticion", CONEXION, "POST", ruta, fecha, unica, hashlib.sha256(cuerpo).hexdigest())}


def pide(que, **d):
    ruta, cuerpo = "/api/moodle/v1/" + que, json.dumps(d).encode()
    h = cabeceras(ruta, cuerpo)
    codigo, r, res = manda(ruta, h, cuerpo)
    if r.get("X-Pupitre-Firma") != firma("respuesta", CONEXION, h["X-Pupitre-Unica"], codigo, hashlib.sha256(res).hexdigest()):
        ok(f"{que}: respuesta firmada", False, codigo)
    return codigo, json.loads(res)


codigo, d = pide("estado")
ok("estado", codigo == 200 and {"nombre", "categoria", "version"} <= d.keys(), d)
ruta, cuerpo = "/api/moodle/v1/estado", b"{}"
h = cabeceras(ruta, cuerpo)
ok("la primera vez vale", manda(ruta, h, cuerpo)[0] == 200)
ok("la misma petición otra vez, no", manda(ruta, h, cuerpo)[0] == 401)
ok("una petición vieja, no", manda(ruta, cabeceras(ruta, cuerpo, int(time.time()) - 120), cuerpo)[0] == 401)
codigo, r, _ = manda(ruta, cabeceras(ruta, cuerpo), b'{"a":1}')
ok("otro cuerpo con la misma firma, no, y sin firmar la respuesta", codigo == 401 and not r.get("X-Pupitre-Firma"), codigo)
ok("la firma de otra operación, no", manda("/api/moodle/v1/plantillas", cabeceras(ruta, cuerpo), cuerpo)[0] == 401)
ok("lo que no existe da 404", pide("borrarlo-todo")[0] == 404)
for rol in ("admin", "gestor", "", None):
    ok(f"nadie entra como {rol!r}", pide("escritorios", persona={"id": "900003", "rol": rol}, plantilla="")[0] == 403)
ok("un alumno no pide como docente", pide("entrada", persona=ALUMNO, peticion=str(uuid.uuid4()), rotulo="x")[0] in (403, 404))

codigo, d = pide("plantillas")
ok("plantillas", codigo == 200 and all({"id", "nombre"} <= x.keys() for x in d["plantillas"]), d)
if d.get("plantillas"):
    plantilla = d["plantillas"][0]["id"]
    ok("preparar un escritorio", pide("preparar", persona=ALUMNO, plantilla=plantilla)[0] == 200)
    ok("repetirlo no crea otro", pide("preparar", persona=ALUMNO, plantilla=plantilla)[0] == 200)
    codigo, d = pide("escritorios", persona=ALUMNO, plantilla=plantilla)
    ok("escritorios", codigo == 200 and len(d["escritorios"]) == 1 and {"id", "nombre", "encendido", "bytes", "pega", "aviso"} <= d["escritorios"][0].keys(), d)
    mio = d["escritorios"][0]["id"]
    fin = time.time() + 300
    while d["escritorios"][0]["pega"] and time.time() < fin:        # recién creado, todavía se está preparando
        time.sleep(2)
        d = pide("escritorios", persona=ALUMNO, plantilla=plantilla)[1]
    ok("el escritorio se puede entregar", d["escritorios"][0]["pega"] == "", d)
    codigo, d = pide("entrada", persona=ALUMNO, escritorio=mio)
    ok("pase para entrar", codigo == 200 and 32 <= len(d["pase"]) <= 128, codigo)
    ok("nadie entra en el de otro", pide("entrada", persona={"id": "900004", "rol": "alumno"}, escritorio=mio)[0] in (403, 404))
    if "entregas" in sys.argv:
        i, x = str(uuid.uuid4()), dict(persona=ALUMNO, escritorio=mio, titulo="Contrato", solicitada=int(time.time()), tarea="900001", intento=1)
        codigo, d = pide("entregar", peticion=i, **x)
        ok("entregar", codigo == 200 and d["estado"] in ("guardando", "guardada"), d)
        ok("repetir la petición no guarda otra", pide("entregar", peticion=i, **x)[0] == 200)
        fin = time.time() + 600
        while d.get("estado") == "guardando" and time.time() < fin:
            time.sleep(2)
            d = pide("entrega", peticion=i)[1]
        ok("recibo", d.get("estado") == "guardada" and len(d["huella"]) == 64 and d["bytes"] > 0 and d["congelada"] > 0, d)
        codigo, d = pide("entrada", persona=DOCENTE, peticion=i, rotulo="Participante 1")
        ok("copia para quien corrige", codigo == 200 and "pase" in d, codigo)
        ok("soltar", pide("soltar", peticiones=[i])[0] == 200)
        codigo, d = pide("entrega", peticion=i)
        ok("ya no está", codigo == 404 or d.get("estado") == "borrada", codigo)
print("Todo bien" if not malos else f"{malos} fallos")
sys.exit(bool(malos))
