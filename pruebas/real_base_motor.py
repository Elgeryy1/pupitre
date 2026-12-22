"""Órdenes cruzadas, apagados que no llegan, restos a medias y servidores que se caen, con máquinas reales y de una en una.
Arranca su propio portal en 127.0.0.1:$PUERTO con el prefijo vdi$INSTANCIA y lo borra todo al acabar. Uso: python pruebas/real_base_motor.py"""
import os, shutil, sqlite3, subprocess, sys, time
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from pruebas import real_almacenaje as ra
from vdi.motor import Motor, mac
INST, PUERTO, ok = os.environ.get("INSTANCIA", "basemotor"), int(os.environ.get("PUERTO", "8156")), ra.ok


def limpiar():
    subprocess.run(["bash", str(ra.AQUI / "pruebas/instancia.sh"), "quitar", INST], check=False)
    shutil.rmtree(ra.CASA / f"{INST}-copias", ignore_errors=True)


def main():
    ra.CASA.mkdir(exist_ok=True); limpiar()
    P = ra.Portal(INST, PUERTO); P.arrancar()
    P("POST", "configurar", dict(codigo=(P.datos / "codigo-instalacion").read_text(), usuario="jefa", nombre="Jefa", clave=ra.CLAVE))
    a = P.crear(nombre="Mates"); e = P.e(a); u = e["uuid"]
    ok("la MAC es la del escritorio", mac(u) in P.m.dominio(u).XMLDesc()); ok("dentro se pueden usar máquinas virtuales", P.vm(a, "grep -cE 'vmx|svm' /proc/cpuinfo") not in (None, "", "0")); P.vm(a, "echo uno > /home/alumno/nota; sync")

    print("— Parar e iniciar a la vez")
    P("POST", f"escritorios/{a}/apagar"); ra.cuando(lambda: P("POST", f"escritorios/{a}/encender", espera=409)["error"].startswith("El escritorio se está parando")); viva = P.m.dominio(u) is not None
    ok("iniciar mientras se para dice que espere", viva)
    ok("y acaba parado, sin error", P.hasta(a, "apagado", "error")["estado"] == "apagado"); P.encender(a); ok("después arranca con lo suyo", P.vm(a, "cat /home/alumno/nota") == "uno")

    print("— Un sistema que no se apaga")
    P.vm(a, "systemctl mask --runtime poweroff.target halt.target"); t = time.time()
    P("POST", f"discos/{a}/puntos", dict(nombre="P", parar=True), espera=202); time.sleep(1); x = P.hasta(a, "listo"); time.sleep(3); x = P.e(a)
    ok("el punto no se guarda, la máquina sigue y se dice por qué", x["estado"] == "listo" and "a tiempo" in x["aviso"] and not P("GET", f"discos/{a}")["puntos"], f"{time.time()-t:.0f} s, «{x['aviso']}»")
    P("POST", f"escritorios/{a}/forzar"); P.hasta(a, "apagado"); P.encender(a)

    print("— Guardar una plantilla")
    v, base = P.m.volumen(P.e(a)["volumen"]), P.m.volumen(os.path.basename(P.m.volumen(P.e(a)["volumen"])["base"]))
    P("POST", "plantillas", dict(escritorio=a, nombre="A medias", detalle=""), espera=202)
    ok("se está copiando", ra.cuando(lambda: any("-plantilla-" in n for n in P.mios()))); time.sleep(.5); P.caer(); x = P.hasta(a, "apagado", "listo", "error")
    ok("el portal muere copiando: ni plantilla ni disco a medias", not P.filas("SELECT 1 FROM plantillas WHERE nombre='A medias'") and ra.cuando(lambda: not any("-plantilla-" in n for n in P.mios())), x["aviso"])
    P.coherente("tras la caída"); P("POST", "entrar", dict(usuario="jefa", clave=ra.CLAVE)) if P("GET", "yo")["persona"] is None else None
    if P.e(a)["estado"] != "listo": P.encender(a)
    ok("el escritorio sigue entero", P.vm(a, "cat /home/alumno/nota") == "uno")
    P("POST", "plantillas", dict(escritorio=a, nombre="Entera", detalle=""), espera=202); time.sleep(1); P.hasta(a, "apagado", limite=300)
    t, = P.filas("SELECT * FROM plantillas WHERE nombre='Entera'"); real, previsto = P.m.volumen(t["volumen"])["ocupado"], v["ocupado"] + 4 * base["ocupado"]
    ok("ocupa menos de lo que se había reservado", real <= previsto, f"{real/2**30:.2f} de {previsto/2**30:.2f} GiB; la de fábrica, {base['ocupado']/2**30:.2f}")

    print("— Restos de un intento anterior")
    e = P.e(a); resto = f"{P.m.prefijo}-{a}-g{e['generacion'] + 1}.qcow2"; P.m.disco_vacio(resto, 20)
    with sqlite3.connect(P.datos / "portal.db", timeout=10) as db: db.execute("INSERT OR IGNORE INTO sobrantes VALUES(?)", (resto,))
    db.close(); P("POST", f"escritorios/{a}/restaurar"); time.sleep(.5); P.hasta(a, "apagado")
    ok("restaurar no se queda con el disco a medias", bool(P.m.volumen(P.e(a)["volumen"])["base"])); P.encender(a); ok("y arranca de cero", P.vm(a, "ls /home/alumno/nota 2>/dev/null") == "")

    print("— Uno de usar y tirar: apagado desde dentro y desde el portal")
    for nombre in ("Apagado", "Parado"):
        d = P("POST", "escritorios", dict(nombre=nombre, dueno=1, plantilla="debian13xfce", ram=1024, cpu=2, red="internet", encender=True, temporal=True))["id"]
        P.hasta(d, "listo"); vol = P.e(d)["volumen"]
        P.vm(d, "systemd-run --on-active=1 systemctl poweroff") if nombre == "Apagado" else P("POST", f"escritorios/{d}/apagar")
        ok(f"{nombre}: se elimina con su disco", ra.cuando(lambda: not P.filas("SELECT 1 FROM escritorios WHERE id=?", d) and vol not in P.mios()), str(P.filas("SELECT estado FROM escritorios WHERE id=?", d)))

    print("— Un servidor que se cae")
    P("POST", f"equipos/{a}", dict(servidor=True)); t = time.time(); P.m.forzar(u); P.hasta(a, "apagado"); P.hasta(a, "arrancando", limite=120); P.hasta(a, "listo"); ok("vuelve solo", True, f"{time.time()-t:.0f} s")
    P("POST", f"escritorios/{a}/apagar"); P.hasta(a, "apagado"); time.sleep(80); ok("si lo para alguien, parado se queda", P.e(a)["estado"] == "apagado"); P.coherente("al acabar")


if __name__ == "__main__":
    try: main()
    except BaseException as err: ra.malos += 1; print("SE HA CORTADO:", type(err).__name__, err)
    finally:
        for x in ra.Portal.todos:
            if x.p and x.p.poll() is None: x.p.kill()
            log = ra.CASA / f"{x.nombre}.log"
            if ra.malos: print(log.read_text()[-3000:])
            log.unlink(missing_ok=True)
        limpiar()
        print("discos que quedan:", [n for n in Motor("vdi" + INST).volumenes() if n.startswith(f"vdi{INST}-")])
        print("TODO BIEN" if not ra.malos else f"{ra.malos} FALLOS"); sys.exit(bool(ra.malos))
