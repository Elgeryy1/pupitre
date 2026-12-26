"""Matar el portal mientras publica una versión o guarda una plantilla, en varios momentos: al volver tiene que arrancar a la primera,
con la versión de antes o la nueva entera y sin restos. Si no arranca, escribe lo que dijo. Es el trozo corto de real_almacenaje.py.
Arranca su propio portal en 127.0.0.1:$PUERTO con el prefijo vdialmacenaje y lo borra todo al acabar. Uso: python pruebas/real_caida_publicar.py"""
import subprocess, sys, time

import real_almacenaje as R
from real_almacenaje import AQUI, CASA, CLAVE, PUERTO, Portal, cuando, limpiar, ok

T = "debian13xfce"


def arrancar(P, que):
    """Un solo intento, como lo da el servicio al reiniciarlo: si el programa sale o no contesta en un minuto, se apunta por qué."""
    registro = CASA / f"{P.nombre}.log"; desde = registro.stat().st_size if registro.exists() else 0; t = time.time()
    with open(registro, "a") as s:
        P.p = subprocess.Popen(["bash", str(AQUI / "pruebas/portal.sh"), sys.executable], cwd=AQUI, env=P.env, stdout=s, stderr=s)
    bien = False
    while not bien and P.p.poll() is None and time.time() - t < 60:
        try: P("GET", "yo"); bien = True
        except OSError: time.sleep(0.2)
    dicho = registro.read_text(errors="replace")[desde:].strip()[-600:]
    ok(f"arranca a la primera {que}", bien, f"{time.time() - t:.1f} s" if bien else f"salida {P.p.poll()} a los {time.time() - t:.0f} s: {dicho}")
    if not bien:
        if P.p.poll() is None: P.matar()
        for _ in range(12):     # para seguir: como el servicio, que lo vuelve a intentar
            time.sleep(10)
            try: P.arrancar(); print("     arranca en un reintento posterior", flush=True); return False
            except (SystemExit, OSError): P.p.poll() is None and P.matar()
        raise SystemExit("no vuelve a arrancar")
    return True


def iniciar(P, i):
    """Mientras libvirt siga copiando su disco no arranca: tiene que decirlo y seguir «apagado», y arrancar al acabar la copia."""
    fin = time.time() + 300; dicho = False
    while P.e(i)["estado"] != "listo":
        P("POST", f"escritorios/{i}/encender"); e = P.hasta(i, "listo", "apagado", "error")
        if e["estado"] == "listo": break
        if not dicho:
            ok("mientras se copia su disco, sigue apagado y dice por qué", e["estado"] == "apagado" and "disco está ocupado" in e["aviso"], f"{e['estado']} «{e['aviso']}»"); dicho = True
        if time.time() > fin: raise AssertionError(f"{i} no arranca: {e['aviso']}")
        time.sleep(5)


def main():
    CASA.mkdir(exist_ok=True); limpiar()
    P = Portal("almacenaje", PUERTO); P.arrancar()
    P("POST", "configurar", dict(codigo=(P.datos / "codigo-instalacion").read_text(), usuario="jefa", nombre="Jefa", clave=CLAVE))
    w = P("POST", f"plantillas/{T}/abrir", dict(ram=1024, cpu=2))["id"]; P.hasta(w, "listo")
    P.vm(w, "dd if=/dev/urandom of=/opt/gordo bs=1M count=600 status=none; sync", 120)
    version = lambda: P.filas("SELECT version, volumen, estado FROM plantillas WHERE id=?", T)[0]
    nuevos = lambda: {n: v for n, v in P.mios().items() if n.startswith(f"{P.m.prefijo}-plantilla-") and n.endswith(".qcow2")}
    copiando = lambda bytes_: lambda: any(v["largo"] > bytes_ for n, v in nuevos().items() if n != version()["volumen"])
    momentos = [("nada más pedirlo", lambda: True), ("apagando", lambda: P.e(w)["estado"] == "guardando" and time.sleep(2) is None),
                ("empezando a copiar", copiando(0)), ("a media copia", copiando(2**29)), ("con casi todo copiado", copiando(3 * 2**29))]
    for que, momento in momentos + momentos[2:4]:
        print(f"— Publicar, se cae {que}", flush=True)
        iniciar(P, w)
        antes = version(); P("POST", f"discos/{w}/publicar", espera=202); visto = cuando(momento, 90); P.matar()
        print(f"     cortado: visto {visto}, escritorio {P.e(w)['estado']}, a medias {[(n, v['largo'] >> 20) for n, v in nuevos().items() if n != antes['volumen']]}", flush=True)
        arrancar(P, "tras caer " + que)
        e = P.hasta(w, "listo", "apagado", "error", limite=120); v = version()
        ok("la versión es la de antes o la nueva entera", v["estado"] == "lista" and (v == antes or v["version"] == antes["version"] + 1 and P.m.existe_disco(v["volumen"])), f"{antes} -> {v}")
        ok("el escritorio dice la verdad", e["estado"] in ("listo", "apagado") and (v != antes or "interrumpi" in e["aviso"].lower() or e["estado"] == "listo"), f"{e['estado']} «{e['aviso']}»")
        P.coherente("tras caer " + que)
        if que == "apagando": cuando(lambda: P.e(w)["estado"] == "apagado", 60)     # la orden de apagado ya estaba dada
    print("— Guardar una plantilla nueva, se cae a media copia", flush=True)
    k = P.crear(nombre="Modelo"); P.vm(k, "dd if=/dev/urandom of=/opt/gordo bs=1M count=600 status=none; sync", 120)
    P("POST", "plantillas", dict(escritorio=k, nombre="Taller", detalle=""))
    a_medias = lambda: any(v["largo"] > 2**29 for v in nuevos().values() if not v["base"])
    visto = cuando(a_medias, 120); P.matar(); arrancar(P, "tras caer guardando")
    e = P.hasta(k, "listo", "apagado", limite=120); t = P.filas("SELECT estado FROM plantillas WHERE nombre='Taller'")
    ok("la plantilla a medias no queda, y el escritorio lo dice", visto and (not t and "interrumpi" in e["aviso"].lower() or t == [dict(estado="lista")]), f"{t} {e['estado']} «{e['aviso']}»")
    P.coherente("tras caer guardando")
    print("— Y después se publica entera", flush=True)
    iniciar(P, w)
    n = version()["version"]; P("POST", f"discos/{w}/publicar", espera=202); P.hasta(w, "apagado", limite=300)
    ok("publica", version()["version"] == n + 1, P.e(w)["aviso"]); P.coherente("al final")


if __name__ == "__main__":
    try: main()
    except BaseException as err: R.malos += 1; print("SE HA CORTADO:", type(err).__name__, err)
    finally:
        for p in Portal.todos:
            if p.p and p.p.poll() is None: p.matar()
        if R.malos and (CASA / "almacenaje.log").exists(): print("== registro del portal\n" + (CASA / "almacenaje.log").read_text(errors="replace")[-3000:])
        limpiar()
    print("FALLOS:", R.malos); raise SystemExit(bool(R.malos))
