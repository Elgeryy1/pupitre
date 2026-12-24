"""Comprobar, reparar y compactar discos con máquinas y discos reales de libvirt, matando el portal a mitad.
Arranca su propio portal de Rust (de depuración) en 127.0.0.1:$PUERTO con el prefijo vdidiscos y lo borra todo al acabar.
Estropea a propósito el disco de un escritorio que crea él. Uso: VDI_PRUEBA_PORTAL=…/rust/target/debug/pupitre python pruebas/real_cuidar_discos.py"""
import mmap, os, pathlib, signal, struct, subprocess, sys, tempfile, time, traceback

PASOS = pathlib.Path(tempfile.mkdtemp(prefix="pupitre-discos-"))
os.environ.update(VDI_PRUEBA_DISCOS_PASO=str(PASOS), VDI_PRUEBA_DISCOS_GANANCIA=str(50 * 2**20))
import real_almacenaje as real

PUERTO = int(os.environ.get("PUERTO", "8097"))


def virsh(*args):
    r = subprocess.run(["virsh", "-c", "qemu:///system", *args], capture_output=True, text=True)
    if r.returncode:
        raise RuntimeError(f"virsh {args[0]}: {r.stderr.strip()}")


def estropear(volumen, como):
    """Baja el volumen por libvirt, lo toca y lo vuelve a subir. El portal no puede abrirlo por su ruta, y esto tampoco."""
    ruta = PASOS / "estropear"
    virsh("vol-download", "--pool", "vdi", volumen, str(ruta))
    # Sin leerlo entero a memoria: el de una plantilla ocupa varios GB.
    with ruta.open("r+b") as f:
        cabeza = f.read(104)
        bits, tam = struct.unpack_from(">I", cabeza, 20)[0], ruta.stat().st_size
        n = (tam + (1 << bits) - 1) >> bits
        if como == "perder":
            f.truncate((n + 1) << bits)
        with mmap.mmap(f.fileno(), 0) as b:
            tocar(b, como, bits, n)
    virsh("vol-upload", "--pool", "vdi", volumen, str(ruta))
    ruta.unlink()


def tocar(b, como, bits, n):
    bloque = struct.unpack_from(">Q", b, struct.unpack_from(">Q", b, 48)[0])[0]
    if como == "perder":
        struct.pack_into(">H", b, bloque + n * 2, 1)
    else:  # un grupo en uso que se da por libre
        l1, cuantos = struct.unpack_from(">Q", b, 40)[0], struct.unpack_from(">I", b, 36)[0]
        l2 = next(e for i in range(cuantos) if (e := struct.unpack_from(">Q", b, l1 + i * 8)[0] & 0x00fffffffffffe00))
        dato = next(e for i in range(1 << (bits - 3)) if (e := struct.unpack_from(">Q", b, l2 + i * 8)[0] & 0x00fffffffffffe00))
        struct.pack_into(">H", b, bloque + (dato >> bits) * 2, 0)


def disco(P, i):
    return next(d for d in P("GET", "cuidado/discos")["discos"] if d["id"] == i and d["cual"] == 1)


def quiza(P, i):
    """Lo mismo, o nada si el portal se está cayendo, que es lo que se busca."""
    try: return disco(P, i)
    except OSError: return None


def acabado(P, i, limite=900):
    fin = time.time() + limite
    while time.time() < fin:
        d = disco(P, i)
        if not d["pedido"] and not d["haciendo"]:
            return d
        time.sleep(1)
    raise AssertionError(f"el disco de {i} no termina: {d}")


def hacer(P, i, accion, **d):
    t = time.time()
    P("POST", f"cuidado/discos/{i}/{accion}", d, espera=202)
    x = acabado(P, i)
    print(f"     {accion}: {time.time() - t:.1f} s — {x['resultado']} {x['nota']}", flush=True)
    return x


def main():
    if not os.environ.get("VDI_PRUEBA_PORTAL"):
        raise SystemExit("Falta VDI_PRUEBA_PORTAL con el portal de Rust de depuración.")
    real.CASA.mkdir(parents=True, exist_ok=True)
    P = real.Portal("discos", PUERTO); P.arrancar(); ok = real.ok
    P("POST", "configurar", dict(codigo=(P.datos / "codigo-instalacion").read_text(), usuario="jefa", nombre="Jefa", clave=real.CLAVE))
    ana = P("POST", "personas", dict(usuario="ana", nombre="Ana", grupo="G", rol="alumno"))["id"]
    a = P.crear(dueno=ana, nombre="Mates")
    ocupa = lambda: subprocess.run(["virsh", "-c", "qemu:///system", "vol-info", "--bytes", "--pool", "vdi", P.e(a)["volumen"]], capture_output=True, text=True).stdout.split("Allocation:")[1].split()[0]
    mide = lambda que: print(f"     {que}: ocupa {int(ocupa()) / 2**20:.0f} MB", flush=True)
    P.vm(a, "echo mio > /home/alumno/nota; sync", 60); mide("al empezar")
    # Debian devuelve solo el sitio de lo que se borra, y no quedaría nada que ganar. Se le quita, como en un sistema que no lo hace.
    print("    ", P.vm(a, "mount -o remount,nodiscard / && cd /home/alumno; findmnt -no OPTIONS /; df -m . | tail -1; dd if=/dev/zero of=ceros bs=1M count=700 conv=fsync 2>&1 | tail -1; ls -l ceros", 180)); mide("con 700 MB de ceros")
    P.vm(a, "rm /home/alumno/ceros; sync", 60); mide("borrados"); ok("lo borrado sigue ocupando", int(ocupa()) > 600 * 2**20)

    print("— Con la máquina encendida no se toca")
    for accion in ("comprobar", "compactar"):
        P("POST", f"cuidado/discos/{a}/{accion}", {}, espera=409)
    P.apagar(a); mide("apagado")

    print("— Comprobar")
    antes = P.e(a)["volumen"]
    ok("sano", hacer(P, a, "comprobar")["resultado"] == "bien" and P.e(a)["volumen"] == antes)

    print("— Compactar, con caídas en cada paso")
    for paso in ("bajado", "comprobado", "compactado", "subido"):
        (PASOS / f"{paso}.caida").touch()
        P("POST", f"cuidado/discos/{a}/compactar", {}, espera=202)
        fin = time.time() + 900
        while P.p.poll() is None:
            d = quiza(P, a)
            # Si acaba sin caerse no ha llegado a ese paso: se dice por qué en vez de esperar.
            assert not d or d["pedido"] or d["haciendo"], f"no llega a «{paso}»: {d['resultado']} {d['nota']}"
            assert time.time() < fin, f"no llega a «{paso}» a tiempo"
            time.sleep(1)
        (PASOS / f"{paso}.caida").unlink()
        P.arrancar(); P("POST", "entrar", dict(usuario="jefa", clave=real.CLAVE))
        ok(f"caída en «{paso}»: sigue el disco de antes", P.e(a)["volumen"] == antes and P.e(a)["estado"] == "apagado")
    previsto = P("GET", f"cuidado/discos/{a}")["previsto"]
    x = hacer(P, a, "compactar")
    ok("se decía antes lo que se iba a ganar", previsto > 0, f"previsto {previsto >> 20} MB, ganado {x['ganado'] >> 20} MB")
    ok("compactado", "Compactado" in x["nota"] and P.e(a)["volumen"] != antes, f"{x['ganado'] / 2**20:.0f} MB")
    P.encender(a); ok("arranca y conserva lo suyo", P.vm(a, "cat /home/alumno/nota") == "mio"); P.apagar(a)
    P.coherente("tras compactar")

    print("— Sitio perdido y disco dañado")
    estropear(P.e(a)["volumen"], "perder")
    ok("con sitio perdido", hacer(P, a, "comprobar")["resultado"] == "sitio")
    estropear(P.e(a)["volumen"], "romper")
    antes = P.e(a)["volumen"]
    ok("dañado", hacer(P, a, "comprobar")["resultado"] == "danado")
    avisos = lambda: sum(x["clave"] == "disco_danado" for x in P("GET", "cuidado")["problemas"])
    ok("avisa una vez", real.cuando(lambda: time.sleep(2) or avisos() == 1, 90))
    P("POST", f"cuidado/discos/{a}/reparar", {}, espera=409)
    x = hacer(P, a, "reparar", confirmar=True)
    ok("reparado", x["resultado"] == "bien" and P.e(a)["volumen"] != antes)
    ok("el de antes queda como punto", any(p["nombre"] == "Antes de reparar" for p in P("GET", f"discos/{a}")["puntos"]))
    P.encender(a); ok("arranca tras reparar", P.vm(a, "cat /home/alumno/nota") == "mio"); P.apagar(a)

    print("— Mientras se comprueba a mano no se puede abrir")
    (PASOS / "bajado.para").touch(); (PASOS / "bajado.llega").unlink(missing_ok=True)
    P("POST", f"cuidado/discos/{a}/comprobar", {}, espera=202)
    real.cuando(lambda: (PASOS / "bajado.llega").exists(), 300)
    P("POST", f"escritorios/{a}/encender", espera=409)
    ok("por el paso que va", "(paso 1 de 2)" in P("GET", f"cuidado/discos/{a}")["haciendo"])
    (PASOS / "bajado.para").unlink(); acabado(P, a)
    P.encender(a); ok("después arranca", P.vm(a, "cat /home/alumno/nota") == "mio"); P.apagar(a)

    print("— Soltar de la plantilla, con caídas")
    cuelga = lambda: "<backingStore>" in subprocess.run(["virsh", "-c", "qemu:///system", "vol-dumpxml", "--pool", "vdi", P.e(a)["volumen"]], check=True, capture_output=True, text=True).stdout
    hacer(P, a, "comprobar")
    x = P("GET", f"cuidado/discos/{a}")
    previsto = x["sitio_suelto"]
    ok("antes cuelga de la plantilla", x["base"] and cuelga() and previsto > 0, f"ocupa {x['ocupado'] >> 20} MB, suelto hasta {previsto >> 20} MB")
    antes = P.e(a)["volumen"]
    for paso in ("compactado", "subido", "cambiado"):
        (PASOS / f"{paso}.caida").touch()
        P("POST", f"cuidado/discos/{a}/soltar", {}, espera=202)
        fin = time.time() + 900
        while P.p.poll() is None:
            d = quiza(P, a)
            assert not d or d["pedido"] or d["haciendo"], f"no llega a «{paso}»: {d['resultado']} {d['nota']}"
            assert time.time() < fin, f"no llega a «{paso}» a tiempo"
            time.sleep(1)
        (PASOS / f"{paso}.caida").unlink()
        P.arrancar(); P("POST", "entrar", dict(usuario="jefa", clave=real.CLAVE))
        nuevo = paso == "cambiado"
        ok(f"caída en «{paso}»: " + ("ya es el suelto" if nuevo else "sigue el disco de antes"),
           (P.e(a)["volumen"] != antes) == nuevo and cuelga() != nuevo and P.e(a)["estado"] == "apagado")
    P.encender(a); ok("suelto arranca y conserva lo suyo", P.vm(a, "cat /home/alumno/nota") == "mio"); P.apagar(a)
    x = P("GET", f"cuidado/discos/{a}")
    ok("lo previsto no se queda corto ni se dispara", x["ocupado"] <= previsto <= x["ocupado"] * 1.25 + 256 * 2**20,
       f"previsto {previsto >> 20} MB, ocupa {x['ocupado'] >> 20} MB")
    ok("se ve que está suelto", next(e for e in P("GET", "estado")["escritorios"] if e["id"] == a).get("suelto") is True)
    P("POST", f"cuidado/discos/{a}/soltar", {}, espera=409)
    P.coherente("tras soltar")
    P("POST", f"escritorios/{a}/restaurar"); P.hasta(a, "apagado", limite=300)
    ok("restaurar lo devuelve a la plantilla", cuelga())
    ok("y deja de estar suelto", not next(e for e in P("GET", "estado")["escritorios"] if e["id"] == a).get("suelto"))

    print("— Disco de una plantilla")
    P.encender(a); P.vm(a, "echo mio > /home/alumno/nota; sync", 60)   # restaurar se la ha llevado
    P("POST", "plantillas", dict(nombre="Modelo", escritorio=a))
    q = next(p["id"] for p in P("GET", "estado")["plantillas"] if p["nombre"] == "Modelo")
    ficha = lambda: P("GET", f"cuidado/plantillas/{q}")
    lista = lambda: real.cuando(lambda: time.sleep(1) or ficha()["estado"] == "lista", 900)
    quieta = lambda: real.cuando(lambda: time.sleep(1) or not (ficha()["pedido"] or ficha()["haciendo"]), 900)
    def pedir(accion, **d):
        t = time.time(); P("POST", f"cuidado/plantillas/{q}/{accion}", d, espera=202); quieta(); x = ficha()
        print(f"     {accion}: {time.time() - t:.1f} s — {x['resultado']} {x['nota']}", flush=True)
        return x
    volumen = lambda: next(p for p in P("GET", "almacenaje")["plantillas"] if p["id"] == q)
    ok("lista", lista())
    ok("sin nadie que dependa", ficha()["dependen"] == 0)
    ok("sana", pedir("comprobar")["resultado"] == "bien")
    antes = ficha()["ocupado"]
    x = pedir("compactar")
    ok("compactada o no merece la pena", x["resultado"] == "bien", f"{antes >> 20} -> {x['ocupado'] >> 20} MB: {x['nota']}")
    de_q = lambda: P.filas("SELECT volumen FROM plantillas WHERE id=?", q)[0]["volumen"]
    roto = de_q(); estropear(roto, "romper")
    ok("plantilla dañada", pedir("comprobar")["resultado"] == "danado")
    x = pedir("reparar", confirmar=True)
    ok("plantilla reparada con un disco nuevo", x["resultado"] == "bien" and de_q() != roto, x["nota"])
    ok("el de antes queda en una plantilla oculta", [f["activa"] for f in P.filas("SELECT activa FROM plantillas WHERE volumen=?", roto)] == [0])
    P.coherente("tras reparar la plantilla")
    b = P.crear(dueno=ana, nombre="Hija", plantilla=q)
    ok("con un escritorio encima solo se comprueba", ficha()["dependen"] == 1)
    P("POST", f"cuidado/plantillas/{q}/compactar", {}, espera=409)
    P("POST", f"cuidado/plantillas/{q}/reparar", dict(confirmar=True), espera=409)
    ok("sana con uno encima", pedir("comprobar")["resultado"] == "bien")
    P.encender(b); ok("el que cuelga de ella arranca y conserva lo suyo", P.vm(b, "cat /home/alumno/nota") == "mio"); P.apagar(b)
    P.coherente("al final"); P.matar(signal.SIGTERM)


if __name__ == "__main__":
    try:
        main()
    except BaseException as err:
        real.malos += 1; print("SE HA CORTADO:", type(err).__name__, err); traceback.print_exc()
    finally:
        for x in real.Portal.todos:
            if x.p and x.p.poll() is None:
                x.p.kill()
        subprocess.run(["bash", str(real.AQUI / "pruebas/instancia.sh"), "quitar", "discos"], check=False)
        print("TODO BIEN" if not real.malos else f"{real.malos} FALLOS")
        sys.exit(bool(real.malos))
