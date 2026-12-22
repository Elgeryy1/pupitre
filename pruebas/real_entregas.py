"""Entregar la máquina entera con escritorios de verdad: dos alumnos, plazo real, caídas del portal y espacio medido.
Arranca su propio portal en 127.0.0.1:$PUERTO con el prefijo vdientregas y lo borra todo al acabar. Uso: PUERTO=8142 python pruebas/real_entregas.py"""
import http.cookiejar, secrets, subprocess, sys, time, urllib.request
from real_almacenaje import AQUI, CASA, Portal, cuando
import real_almacenaje as base
from vdi.motor import Motor
INST, ok, MB, CLAVE = "entregas", base.ok, 2**20, secrets.token_hex(10)     # en hexadecimal no puede salir el nombre de nadie


class Persona:
    """La misma API, con la sesión de otra persona."""
    def __init__(self, P): self.P, self.abridor = P, urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
    def __call__(self, *a, **k):
        antes, self.P.abridor = self.P.abridor, self.abridor
        try: return self.P(*a, **k)
        finally: self.P.abridor = antes


def alta(P, usuario, nombre, rol, grupo="G"):
    x, s = P("POST", "personas", dict(usuario=usuario, nombre=nombre, grupo=grupo, rol=rol)), Persona(P)
    s("POST", "entrar", dict(usuario=usuario, clave=x["clave"])); s("POST", "clave", dict(actual=x["clave"], nueva=CLAVE)); return s, x["id"]


def main():
    CASA.mkdir(exist_ok=True); quitar()
    P = Portal(INST, base.PUERTO); P.arrancar()
    P("POST", "configurar", dict(codigo=(P.datos / "codigo-instalacion").read_text(), usuario="jefa", nombre="Jefa", clave=CLAVE)); P("POST", "almacenaje/ajustes", dict(horas=0))
    ana, A = alta(P, "ana", "Ana", "alumno"); luis, L = alta(P, "luis", "Luis", "alumno"); doc, D = alta(P, "doc", "Doc", "docente", ""); ajeno, _ = alta(P, "ajeno", "Ajeno", "docente", "")
    toca(P, "INSERT INTO docencia VALUES(?,?)", D, "G")
    a, l = P.crear(dueno=A, nombre="Ana PC"), P.crear(dueno=L, nombre="Luis PC", encender=False)
    ent = lambda q, p: (P.filas("SELECT * FROM maquinas_entregadas WHERE pedida=? AND persona=?", q, p) or [None])[0]
    pide = lambda **x: doc("POST", "entregas", {**dict(titulo="Servidor", ambito=dict(tipo="grupo", valor="general/G"), limite=time.time() + 3600), **x})["id"]
    da = lambda s, q, i, **k: s("POST", f"entregas/{q}/entregar", dict(escritorio=i), **k)
    fila = lambda q, p: next(x for x in doc("GET", f"entregas/{q}")["personas"] if x["persona"] == p)
    def abre(q, p, s=None):
        i = (s or doc)("POST", f"entregas/maquinas/{ent(q, p)['id']}/abrir")["id"]; P.hasta(i, "listo"); return i
    def cierra(i): doc("DELETE", f"escritorios/{i}"); ok("la copia se borra del todo", cuando(lambda: not P.e(i) and not [v for v in P.mios() if i in v], 60))

    print("— Entregar, seguir trabajando y abrir la copia")
    q = pide(); P.vm(a, "echo entregado > /home/alumno/nota; dd if=/dev/urandom of=/home/alumno/datos bs=1M count=300 status=none")   # sin sync: lo escribe el apagado
    t = time.time(); da(ana, q, a); ok("mientras se guarda no se puede encender ni tocar", P("POST", f"escritorios/{a}/encender", espera=409) is not None)
    ok("queda entregada", cuando(lambda: ent(q, A), 180), f"{time.time()-t:.1f} s"); P.hasta(a, "listo"); ok("y el escritorio vuelve solo", True, f"{time.time()-t:.1f} s en total")
    x = ent(q, A); ok("lo escrito antes de entregar está en el escritorio", P.vm(a, "cat /home/alumno/nota") == "entregado")
    P.vm(a, "echo cambiado > /home/alumno/nota; rm /home/alumno/datos; sync")
    c = abre(q, A); ok("el docente ve lo de antes", P.vm(c, "cat /home/alumno/nota; stat -c %s /home/alumno/datos") == f"entregado\n{300*MB}"); ok("el alumno sigue con lo suyo", P.vm(a, "cat /home/alumno/nota") == "cambiado")
    ok("la copia no tiene tarjeta de red", P.vm(c, "ls /sys/class/net") == "lo", P.vm(c, "ls /sys/class/net")); ok("es otra máquina", P.e(c)["uuid"] != P.e(a)["uuid"])
    P.vm(c, "echo trasteado > /home/alumno/nota; sync"); ok("lo que toca el docente no llega a la entrega", doc("POST", f"entregas/maquinas/{x['id']}/comprobar")["igual"])
    for s, n in ((luis, "otro alumno"), (ajeno, "otro docente")): ok(f"{n} no la ve", s("GET", f"entregas/maquinas/{x['id']}", espera=404) and s("POST", f"entregas/maquinas/{x['id']}/abrir", espera=403 if s is luis else 404) is not None)
    cierra(c); P.coherente("tras abrir")

    print("— Volver a entregar, tarde y quien no pulsó")
    da(ana, q, a); cuando(lambda: ent(q, A)["numero"] == 2, 180); P.hasta(a, "listo"); c = abre(q, A); ok("se conserva la última", P.vm(c, "cat /home/alumno/nota") == "cambiado" and not P.m.existe_disco(x["disco"])); cierra(c)
    no, si, coge = pide(titulo="Sin tardías", limite=time.time() + 6), pide(titulo="Con tardías", limite=time.time() + 6, tardias=True), pide(titulo="Recoge sola", limite=time.time() + 6, recoger=True)
    time.sleep(6.5); r = luis("POST", f"escritorios/{l}/encender", espera=409); ok("con el plazo vencido, el escritorio apagado no se enciende hasta guardarlo", "guardando" in r["error"], r["error"])
    ok("se guarda la de los dos sin pulsar", cuando(lambda: ent(coge, A) and ent(coge, L), 240)); f = [fila(coge, p)["entrega"] for p in (A, L)]
    ok("y consta que no la entregaron", [(y["por"], y["como"]) for y in f] == [("limite", "al_acabar")] * 2, " y ".join(f"{y['congelada'] - y['limite']:.0f} s después del plazo" for y in f))
    P.hasta(a, "listo"); ok("tarde y sin admitirlas: no", "tardías" in da(ana, no, a, espera=409)["error"] and ent(no, A) is None)
    da(ana, si, a); cuando(lambda: ent(si, A), 180); ok("tarde y admitiéndolas: consta como tardía", fila(si, A)["entrega"]["como"] == "tarde"); P.hasta(a, "listo")

    print("— Caídas del portal (SIGKILL) a mitad")
    q2 = pide(titulo="Caídas"); P.vm(a, "dd if=/dev/urandom of=/home/alumno/gordo bs=1M count=900 status=none; sync", 120)
    medias = lambda: [v for v in P.mios() if f"-{a}-e" in v and v not in {y["disco"] for y in P.filas("SELECT disco FROM maquinas_entregadas")}]
    da(ana, q2, a); time.sleep(1); P.matar(); ok("muerto mientras apagaba: no hay entrega", ent(q2, A) is None); P.arrancar(); ok("al volver la termina sola", cuando(lambda: ent(q2, A), 240)); P.hasta(a, "listo"); P.coherente("tras la primera caída")
    antes = ent(q2, A)["id"]; da(ana, q2, a); ok("se ha pillado copiando", cuando(medias, 120)); P.matar(); y = ent(q2, A); trozo = medias()
    ok("muerto mientras copiaba: sigue la anterior, entera, y el trozo está apuntado para borrarse", y["id"] == antes and set(trozo) <= {z["volumen"] for z in P.filas("SELECT volumen FROM sobrantes")}, f"{len(trozo)} a medias")
    P.arrancar(); ok("al volver la repite entera", cuando(lambda: ent(q2, A)["id"] != antes, 240)); P.hasta(a, "listo"); ok("sin restos", not P.m.existe_disco(trozo[0])); P.coherente("tras la segunda caída")
    c = abre(q2, A); ok("y se abre bien", P.vm(c, "stat -c %s /home/alumno/gordo") == str(900 * MB))
    P.matar(); P.arrancar(); ok("caída con una copia abierta: la entrega no cambia", doc("POST", f"entregas/maquinas/{ent(q2, A)['id']}/comprobar")["igual"]); P.hasta(c, "listo", "apagado"); cierra(c)

    print("— Segundo disco, UEFI con arranque seguro y TPM")
    toca(P, "UPDATE escritorios SET firmware='segura', nvram=?, tpm=1, disco_bus='sata', disco2=?, disco2_gb=5 WHERE id=?", f"vdi{INST}-{l}-p-vars.fd", f"vdi{INST}-{l}-d2.qcow2", l)
    P.apagar(a); P.encender(l); MARCA = r"printf '\x07\x00\x00\x00hola' > /sys/firmware/efi/efivars/Pupitre-12345678-1234-1234-1234-123456789abc"
    P.vm(l, f"{MARCA}; d=$(lsblk -bndo NAME,SIZE | awk '$2==5368709120{{print $1}}'); mkfs.ext4 -qL SEGUNDO /dev/$d; mount LABEL=SEGUNDO /mnt; echo segundo > /mnt/nota; umount /mnt")
    q3 = pide(titulo="Dos discos"); da(luis, q3, l); ok("entregada con sus tres piezas", cuando(lambda: ent(q3, L), 180) and all(ent(q3, L)[k] for k in ("disco", "disco2", "nvram"))); P.hasta(l, "listo"); P.apagar(l)
    c = abre(q3, L); ok("la copia trae el segundo disco y las variables UEFI", P.vm(c, "mount LABEL=SEGUNDO /mnt; cat /mnt/nota; ls /sys/firmware/efi/efivars | grep -c Pupitre-; mokutil --sb-state") == "segundo\n1\nSecureBoot enabled"); cierra(c)

    print("— Borrar el escritorio, la plantilla y la persona")
    P.encender(a); P("POST", "plantillas", dict(escritorio=a, nombre="Con cosas", detalle="")); P.hasta(a, "apagado", limite=240); T = P.filas("SELECT id FROM plantillas WHERE nombre='Con cosas'")[0]["id"]
    n = P.crear(T, dueno=A, nombre="Sobre plantilla"); P.vm(n, "echo de-ana > /home/alumno/nota; sync"); q4 = pide(titulo="Sobrevive"); da(ana, q4, n); cuando(lambda: ent(q4, A), 180); P.hasta(n, "listo")
    P("DELETE", f"escritorios/{n}"); cuando(lambda: not P.e(n), 60); P("DELETE", f"plantillas/{T}"); cuando(lambda: not P.filas("SELECT 1 FROM plantillas WHERE id=?", T), 60)
    P("DELETE", f"escritorios/{a}"); cuando(lambda: not P.e(a), 60); P("DELETE", f"personas/{A}"); ok("borrados el escritorio, la plantilla y la cuenta", cuando(lambda: not P.filas("SELECT 1 FROM personas WHERE id=?", A), 60))
    c = abre(q4, A); ok("la entrega sigue ahí y se abre", P.vm(c, "cat /home/alumno/nota") == "de-ana"); cierra(c)

    print("— Lo que ocupa")
    for y in P.filas("SELECT e.*, q.titulo FROM maquinas_entregadas e JOIN maquinas_pedidas q ON q.id=e.pedida ORDER BY e.congelada"):
        real = sum(P.m.volumen(y[k])["ocupado"] for k in ("disco", "disco2", "nvram") if y[k]); print(f"     {y['titulo']:<14} {y['nombre']:<5} {real/MB:7.0f} MB en disco, {y['congelada']-y['solicitada']:.0f} s hasta congelarla")
    print("     plantilla Debian:", f"{P.m.volumen('base-debian13xfce.qcow2')['ocupado']/MB:.0f} MB, una vez para todas" if P.m.existe_disco("base-debian13xfce.qcow2") else [n for n in P.m.volumenes() if n.startswith("base-")])
    medido = sum(x["ocupado"] for x in doc("GET", "almacenaje")["entregas"]); ok("cuentan en Almacenamiento", medido > 0, f"{medido/MB:.0f} MB")
    for y in doc("GET", "estado")["entregas"]: doc("DELETE", f"entregas/{y['id']}?maquinas=1")
    ok("al eliminar las entregas se libera todo, también la plantilla retirada", cuando(lambda: set(P.mios()) == {P.e(l)["volumen"], P.e(l)["disco2"], P.e(l)["nvram"]}, 60), str(len(P.mios()))); P.matar(15)


def toca(P, sql, *a):
    import sqlite3
    db = sqlite3.connect(P.datos / "portal.db", timeout=20)
    with db: db.execute(sql, a)
    db.close()


def quitar(): subprocess.run(["bash", str(AQUI / "pruebas/instancia.sh"), "quitar", INST], check=False)


if __name__ == "__main__":
    try: main()
    except BaseException as err: base.malos += 1; print("SE HA CORTADO:", type(err).__name__, err)
    finally:
        for x in Portal.todos:
            if x.p and x.p.poll() is None: x.p.kill(); x.p.wait()
        if not base.malos: (CASA / f"{INST}.log").unlink(missing_ok=True)
        quitar()
        print("discos que quedan:", [n for n in Motor("vdi" + INST).volumenes() if n.startswith("vdi" + INST)])
        print("TODO BIEN" if not base.malos else f"{base.malos} FALLOS"); sys.exit(bool(base.malos))
