"""Dónde está de verdad una carpeta: en este disco, en otro o en otro equipo. Y las órdenes para montar un NAS o un disco externo, que ejecuta quien administra.
Solo lee /proc, /sys y lo que udev deja a la vista."""
import os, pathlib, re, shlex, shutil, uuid
from .almacen import Problema

RED = {"cifs", "smb3", "smbfs", "nfs", "nfs4", "fuse.sshfs", "9p", "ceph", "glusterfs", "fuse.glusterfs", "fuse.rclone", "davfs", "fuse.davfs2"}
MEMORIA = {"tmpfs", "ramfs", "devtmpfs"}
PUNTO = "/mnt/pupitre-copias"
CLAVES = "/etc/pupitre-copias.cred"
EXTERNOS = {"ext4": "", "xfs": "", "btrfs": "", "exfat": "exfat", "ntfs": "ntfs3", "vfat": "vfat"}       # los tres últimos no guardan dueños: se les dice al montar


def montajes(texto=None):
    """[(mayor:menor, dónde, tipo, origen)] en el orden en que se montaron."""
    res, limpio = [], lambda x: re.sub(r"\\([0-7]{3})", lambda m: chr(int(m[1], 8)), x)
    for l in (texto if texto is not None else pathlib.Path("/proc/self/mountinfo").read_text()).splitlines():
        a, _, b = l.partition(" - ")
        a, b = a.split(), b.split()
        res.append((a[2], limpio(a[4]), b[0], limpio(b[1])))
    return res


def montaje(ruta, texto=None):
    """El montaje en el que cae la ruta. Si hay varios en el mismo punto (montaje automático), el último."""
    ruta, mejor = str(ruta), None
    for m in montajes(texto):
        if (ruta == m[1] or ruta.startswith(m[1].rstrip("/") + "/")) and (not mejor or len(m[1]) >= len(mejor[1])):
            mejor = m
    return mejor


def fisicos(numero, sys="/sys"):
    """Discos de verdad que hay debajo de un dispositivo, atravesando particiones, LVM, RAID y cifrado."""
    d = pathlib.Path(sys, "dev/block", numero)
    if not d.exists():
        return set()
    d, res = d.resolve(), set()
    debajo = list((d / "slaves").iterdir()) if (d / "slaves").is_dir() else []
    for x in debajo:
        x = x.resolve()
        res |= fisicos((x / "dev").read_text().strip(), sys)
    if not debajo:
        res.add(d.parent.name if (d / "partition").exists() else d.name)
    return res


def discos(m):
    if m[0].startswith("0:") and m[3].startswith("/dev/"):      # btrfs no usa el número del disco
        try:
            n = os.stat(m[3]).st_rdev
            return fisicos(f"{os.major(n)}:{os.minor(n)}")
        except OSError:
            return set()
    return fisicos(m[0])


def sitio(ruta, escritorios):
    """donde: red (otro equipo), otro (otro disco), mismo (que los escritorios), memoria o desconocido."""
    m = montaje(pathlib.Path(ruta).resolve())
    if m[2] in RED:
        return {"donde": "red", "equipo": m[3].lstrip("/").partition("/")[0].partition(":")[0], "huella": f"{m[2]} {m[3]}"}
    if m[2] in MEMORIA:
        return {"donde": "memoria", "equipo": "", "huella": m[2]}
    aqui, alli = discos(m), discos(montaje(pathlib.Path(escritorios).resolve()))
    return {"donde": "desconocido" if not aqui or not alli else "mismo" if aqui & alli else "otro", "equipo": "", "huella": f"{m[2]} {m[3]}"}


def mirar(c, escritorios):
    """Prueba una carpeta que ya existe: dónde está, si se puede escribir y cuánto queda."""
    prueba = c / f".pupitre-{uuid.uuid4().hex[:8]}"
    try:
        prueba.write_text("Prueba de escritura. Se puede borrar.\n", "utf-8")
        escribe = prueba.read_text("utf-8") != ""
    except OSError:
        escribe = False
    finally:
        try:
            prueba.unlink(missing_ok=True)
        except OSError:
            escribe = False
    d = shutil.disk_usage(c)
    return {**sitio(c, escritorios), "escribe": escribe, "libre": d.free, "total": d.total}


# Montar
def externos(udev="/run/udev/data", sys="/sys", uuids="/dev/disk/by-uuid"):
    """Particiones con formato que no usa nadie: candidatas a disco de copias."""
    usados, res = {m[0] for m in montajes()}, []
    for x in sorted(pathlib.Path(uuids).glob("*")) if os.path.isdir(uuids) else ():
        n = x.resolve().name
        try:
            numero = pathlib.Path(sys, "class/block", n, "dev").read_text().strip()
            ficha = dict(l[2:].split("=", 1) for l in pathlib.Path(udev, "b" + numero).read_text(errors="replace").splitlines() if l.startswith("E:") and "=" in l)
            tam = int(pathlib.Path(sys, "class/block", n, "size").read_text()) * 512
        except OSError:
            continue
        if ficha.get("ID_FS_TYPE") not in EXTERNOS or numero in usados or tam < 8 * 2**30 or any(pathlib.Path(sys, "class/block", n, "holders").glob("*")):
            continue
        res.append({"id": x.name, "tipo": ficha["ID_FS_TYPE"], "tam": tam, "nombre": (ficha.get("ID_FS_LABEL") or ficha.get("ID_MODEL") or n).replace("_", " ")[:60]})
    return res


def ordenes(d, uid, gid, externos_=externos):
    """Pasos para quien administra. El portal no ejecuta nada de esto: necesita permisos que no tiene."""
    tipo, dueno = d.get("tipo"), f"uid={uid},gid={gid},file_mode=0600,dir_mode=0700"
    siempre, pasos = "nofail,x-systemd.automount,x-systemd.mount-timeout=30", []
    if tipo in ("smb", "nfs"):
        equipo, ruta = (d.get(k).strip() if isinstance(d.get(k), str) else "" for k in ("equipo", "compartida"))
        if not re.fullmatch(r"[A-Za-z0-9]([A-Za-z0-9.-]{0,250}[A-Za-z0-9])?", equipo):
            raise Problema("Escribe el nombre del NAS en la red o su dirección, por ejemplo nas.local o 192.168.1.20.")
        ruta = ruta.replace("\\", "/").strip("/")
        if len(ruta) > 200 or not re.fullmatch(r"[\w][\w .+-]*(/[\w][\w .+-]*)*", ruta) or ruta.endswith(" "):
            raise Problema("Escribe la carpeta compartida como sale en el NAS, por ejemplo copias. Solo letras, números, espacios, puntos y guiones.")
        plano = ruta.replace(" ", r"\040")
        if tipo == "smb":
            pasos.append(["Instala lo que hace falta para hablar con el NAS.", "sudo apt install -y cifs-utils"])
            pasos.append(["Guarda el usuario y la contraseña del NAS. Te los pregunta la terminal y solo los puede leer el sistema: el portal no los ve.",
                          "sudo bash -c 'umask 077; read -rp \"Usuario del NAS: \" u; read -rsp \"Contraseña: \" c; echo; printf \"username=%s\\npassword=%s\\n\" \"$u\" \"$c\" >" + CLAVES + "'"])
            linea = f"//{equipo}/{plano} {PUNTO} cifs credentials={CLAVES},{dueno},_netdev,{siempre} 0 0"
        else:
            pasos.append(["Instala lo que hace falta para hablar con el NAS.", "sudo apt install -y nfs-common"])
            linea = f"{equipo}:/{plano} {PUNTO} nfs soft,timeo=150,retrans=3,_netdev,{siempre} 0 0"
    elif tipo == "disco":
        x = next((x for x in externos_() if x["id"] == d.get("disco")), None)
        if not x or not re.fullmatch(r"[A-Za-z0-9-]{4,40}", x["id"]):
            raise Problema("Elige un disco de la lista.")
        nuestro = EXTERNOS[x["tipo"]]
        dueno = f"uid={uid},gid={gid},umask=077," if nuestro else ""
        linea = f"UUID={x['id']} {PUNTO} {nuestro or x['tipo']} {dueno}{siempre} 0 0"
    else:
        raise Problema("Elige dónde quieres guardar las copias.")
    # Se puede repetir: quita la línea anterior de esta carpeta antes de poner la nueva, y deja una copia del archivo.
    pasos.append(["Conecta la carpeta. Se volverá a conectar sola cada vez que arranque el servidor.",
                  f"sudo mkdir -p {PUNTO} && sudo sed -i.antes-de-pupitre '\\# {PUNTO} #d' /etc/fstab && echo {shlex.quote(linea)} | sudo tee -a /etc/fstab >/dev/null && sudo systemctl daemon-reload && sudo mount {PUNTO}"])
    if tipo == "disco" and not EXTERNOS[x["tipo"]] or tipo == "nfs":
        pasos.append(["Deja que el portal escriba en ella." + (" Si el NAS no lo permite, hazlo en él: da permiso de escritura a la carpeta para este servidor." if tipo == "nfs" else ""), f"sudo chown {uid}:{gid} {PUNTO} && sudo chmod 700 {PUNTO}"])
    return {"pasos": [{"texto": t, "orden": o} for t, o in pasos], "carpeta": PUNTO, "linea": linea}
