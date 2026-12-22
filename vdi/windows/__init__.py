"""Lo que Pupitre hace dentro de un Windows preparado: saber si ya se puede usar, archivos, identidad y espacio. Todo va por el agente de QEMU.

Las órdenes son guiones de PowerShell que llegan codificados, con sus datos aparte, en JSON por la entrada: ningún nombre ni ruta se pega
nunca al guion. Lo que contesta el escritorio no es de fiar, igual que en archivos.py."""
import base64, binascii, json, pathlib, re
import libvirt, libvirt_qemu
from .. import archivos, iso
from ..almacen import Problema
from ..archivos import Mudo

AQUI = pathlib.Path(__file__).parent
PREPARADO = "preparado"
# Instalador de controladores y agentes del proyecto virtio-win, tal como lo publica Fedora. Solo se admite esta versión exacta.
CONTROLADORES = {"version": "0.1.302", "archivo": "virtio-win-guest-tools.exe", "tam": 31642483, "huella": "d8ae9ea1e943384ac195e012cd36f82c3161620e5fc9529be4e42e6f420e222d",
                 "url": "https://fedorapeople.org/groups/virt/virtio-win/direct-downloads/archive-virtio/virtio-win-0.1.302-1/virtio-win-guest-tools.exe"}
MARCA = "C:/ProgramData/Pupitre/preparado.json"


def es(e):
    return str((e or {}).get("so") or "").startswith("win")


def imagen(controladores):
    """El CD «Preparar este Windows», con el instalador de controladores que haya dado administración."""
    lee = lambda n: (AQUI / n).read_text(encoding="utf-8").replace("\r\n", "\n").replace("\n", "\r\n")
    orden = lee("preparar.cmd")
    return iso.crear("Preparar Windows", {
        "Preparar este Windows.cmd": orden.replace(" ARGUMENTO", "").encode("ascii"), "Deshacer la preparación.cmd": orden.replace("ARGUMENTO", "-Deshacer").encode("ascii"),
        "preparar.ps1": lee("preparar.ps1").encode("utf-8-sig"), "LEEME.txt": lee("LEEME.txt").encode("utf-8-sig"),       # sin la marca, PowerShell 5 estropea las tildes
        "autorun.inf": b'[autorun]\r\nlabel=Preparar este Windows\r\nshellexecute="Preparar este Windows.cmd"\r\n', CONTROLADORES["archivo"]: controladores}, 1700000000,
        ocultos=("preparar.ps1", "autorun.inf", CONTROLADORES["archivo"]))       # que solo se vea lo que hay que abrir


# ---- Hablar con el agente
def _codificado(guion):
    return base64.b64encode(guion.encode("utf-16-le")).decode()


ENTRADA = "$ErrorActionPreference='Stop';$ProgressPreference='SilentlyContinue';[Console]::OutputEncoding=New-Object Text.UTF8Encoding $false;$a=ConvertFrom-Json ([Console]::In.ReadToEnd())\n"
CONSOLA = "C:/Windows/System32/WindowsPowerShell/v1.0/powershell.exe"


def orden(guion, args):
    """Argumentos de guest-exec para un guion de PowerShell. Dentro, «$a» es la lista de datos."""
    return dict(path=CONSOLA, arg=["-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-EncodedCommand", _codificado(ENTRADA + guion)],
                **{"input-data": base64.b64encode(json.dumps(list(args)).encode()).decode(), "capture-output": True})


# ---- Archivos. Hacen lo mismo que los guiones de sh de archivos.py, con los mismos códigos de salida.
# La carpeta es la de quien tiene la sesión abierta o, si no hay nadie, la de la cuenta que más tarde se usó. Su escritorio puede estar en OneDrive.
CASA = r"""
$q=(Get-CimInstance Win32_ComputerSystem).UserName;$s=$null
if($q){try{$s=(New-Object Security.Principal.NTAccount $q).Translate([Security.Principal.SecurityIdentifier]).Value}catch{}}
$l=@(Get-CimInstance Win32_UserProfile|?{-not $_.Special -and $_.SID -like 'S-1-5-21-*' -and (Test-Path $_.LocalPath)})
$u=$l|?{$_.SID -eq $s}|select -First 1
if(-not $u){$u=$l|sort LastUseTime -Descending|select -First 1}
if(-not $u){exit 4}
$s=$u.SID;$h=$u.LocalPath;$d="$h\Desktop"
$k=Get-ItemProperty "Registry::HKEY_USERS\$s\Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders" -Name Desktop -EA SilentlyContinue
if($k){$c=(Get-Item "Registry::HKEY_USERS\$s\Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders").GetValue('Desktop','','DoNotExpandEnvironmentNames') -replace '%USERPROFILE%',$h.Replace('$','$$');if($c -notmatch '%' -and (Test-Path -LiteralPath $c)){$d=$c}}
function Recta($p){while($p -and $p.Length -gt $h.Length){$i=Get-Item -LiteralPath $p -Force -EA SilentlyContinue;if($i -and ($i.Attributes -band 1024) -and $i.LinkType){exit 5};$p=Split-Path $p}}
"""
PREPARA = CASA + r"""
if((Get-PSDrive $h.Substring(0,1)).Free/1MB -lt [int]$a[0]){exit 6}
$t="$env:ProgramData\Pupitre\paso-"+[guid]::NewGuid().ToString('N')
New-Item $t -ItemType Directory -Force|Out-Null
[Console]::Write('/'+$t.Replace('\','/'))"""
CARPETAS = r"""$b=$a[0].Substring(1);$a|select -Skip 1|%{[IO.Directory]::CreateDirectory("$b/$_")|Out-Null}"""
# Nunca pisa lo que ya haya hecho el alumnado. Al colocarlo, todo pasa a ser suyo.
COLOCA = CASA + r"""
$t=(Get-Item -LiteralPath $a[0].Substring(1)).FullName;$d=Join-Path $d $a[1];Recta $d
[IO.Directory]::CreateDirectory($d)|Out-Null
if($a[2]){[IO.Directory]::CreateDirectory((Join-Path $d $a[2]))|Out-Null}
foreach($f in Get-ChildItem -LiteralPath $t -Recurse -Force){$r=$f.FullName.Substring($t.Length+1);$x=Join-Path $d $r;Recta $x
 if($f.PSIsContainer){[IO.Directory]::CreateDirectory($x)|Out-Null}elseif(-not(Test-Path -LiteralPath $x)){Move-Item -LiteralPath $f.FullName -Destination $x}}
Remove-Item -LiteralPath $t -Recurse -Force -EA SilentlyContinue
icacls $d /reset /T /C /Q /L >$null 2>&1; icacls $d /setowner "*$s" /T /C /Q /L >$null 2>&1; exit 0"""
LISTA = CASA + r"""
$d=[IO.Path]::Combine($d,$a[0],$a[1]);Recta $d
if(-not(Test-Path -LiteralPath $d -PathType Container)){exit 3}
$d=(Get-Item -LiteralPath $d -Force).FullName;$o=New-Object Text.StringBuilder;[void]$o.Append('/'+$d.Replace('\','/')+"`0")
$p=New-Object Collections.Stack;$p.Push($d)
while($p.Count -and $o.Length -lt 400000){foreach($f in Get-ChildItem -LiteralPath $p.Pop() -Force -EA SilentlyContinue){
 if($f.LinkType){continue};if($f.PSIsContainer){$p.Push($f.FullName);continue};if($f.Name -in 'desktop.ini','Thumbs.db'){continue}
 [void]$o.Append("$($f.Length) "+$f.FullName.Substring($d.Length+1).Replace('\','/')+"`0")}}
[Console]::Write($o.ToString())"""
QUITA = r"""$t=$a[0].Substring(1);if($t -match '/Pupitre/paso-[0-9a-f]{32}$'){Remove-Item -LiteralPath $t -Recurse -Force}"""
IGUAL = {archivos.PREPARA: PREPARA, archivos.CARPETAS: CARPETAS, archivos.COLOCA: COLOCA, archivos.LISTA: LISTA, archivos.QUITA: QUITA}


class Invitado(archivos.Invitado):
    """Fuera de aquí las rutas se escriben «/C:/carpeta/archivo», como en una dirección file://: el resto del portal no distingue sistemas."""
    def ga(self, orden_, espera=15, **a):
        if orden_ == "guest-file-open" and re.match(r"/[A-Za-z]:/", a["path"]):
            a["path"] = a["path"][1:]
        return super().ga(orden_, espera, **a)

    def guion(self, texto, *args, espera=60):
        """Uno de los guiones de sh de archivos.py, en su versión para Windows."""
        if texto not in IGUAL:
            raise Problema("Esto todavía no funciona en Windows.", 409)
        return self.powershell(IGUAL[texto], *args, espera=espera)

    def powershell(self, texto, *args, espera=60):
        return self.ejecutar(orden(texto, args), espera)


def invitado(almacen, motor, uuid, *a):
    """El de Linux o el de Windows, según el sistema del escritorio."""
    return (Invitado if es(almacen.uno("SELECT so FROM escritorios WHERE uuid=?", uuid)) else archivos.Invitado)(motor, uuid, *a)


# ---- Estado
F9 = 67


def tecla(motor, uuid):
    """Pulsa F9: vale para «pulse una tecla para arrancar desde el CD» y no hace nada en ninguna pantalla de después."""
    d = motor.dominio(uuid)
    if d is not None:
        d.sendKey(libvirt.VIR_KEYCODE_SET_LINUX, 60, [F9], 1, 0)


def _corta(motor, uuid, ruta, args, espera=5):
    try:
        return motor.orden(uuid, ruta, args, espera)
    except (libvirt.libvirtError, KeyError, ValueError, TypeError, AttributeError, RecursionError):
        return None


def listo(motor, uuid):
    """El agente contesta y Windows no está a mitad de ponerse a punto, que es lo que hace un clon la primera vez."""
    r = _corta(motor, uuid, "C:/Windows/System32/reg.exe", ["query", r"HKLM\SYSTEM\Setup"])
    if not r or r[0] != 0:
        return False
    en_curso = re.findall(rb"(?:SystemSetupInProgress|OOBEInProgress)\s+REG_DWORD\s+0x([0-9a-f]{1,8})", r[1])
    return bool(en_curso) and not any(int(x, 16) for x in en_curso)


def marca(motor, uuid):
    """Lo que ha dejado escrito el CD de preparación al terminar, ya revisado, o None."""
    d = motor.dominio(uuid)
    if d is None:
        return None
    def ga(orden_, **a): return json.loads(libvirt_qemu.qemuAgentCommand(d, json.dumps({"execute": orden_, "arguments": a}), 3, 0))["return"]
    try:
        h = ga("guest-file-open", path=MARCA, mode="rb")
        try:
            x = json.loads(base64.b64decode(ga("guest-file-read", handle=h, count=4096)["buf-b64"]).decode("utf-8-sig"))
        finally:
            ga("guest-file-close", handle=h)
        if not isinstance(x, dict) or x.get("version") != 1:
            return None
        usuario = x.get("usuario") if isinstance(x.get("usuario"), str) else ""
        return {"disco": x.get("disco") is True, "remoto": x.get("remoto") is True, "cifrado": x.get("cifrado") == "quitando", "usuario": usuario if re.fullmatch(r"[\w. -]{1,20}", usuario) else ""}
    except (libvirt.libvirtError, KeyError, ValueError, TypeError, AttributeError, RecursionError, binascii.Error):
        return None


def vaciar_huecos(motor, uuid):
    r = _corta(motor, uuid, CONSOLA, ["-NoProfile", "-NonInteractive", "-Command", "Optimize-Volume -DriveLetter C -ReTrim"], 300)
    return bool(r and r[0] == 0)


# ---- Identidad
FALLOS = {10: "El disco de este Windows está cifrado con BitLocker y sus copias pedirían la clave de recuperación. Quítalo en «Cifrado de dispositivo» o «Administrar BitLocker» y espera a que termine.",
          11: "Windows tiene una actualización a medias. Reinícialo, deja que termine y vuelve a guardar la plantilla.",
          12: "Windows no ha podido prepararse para copiarse (sysprep). Reinícialo y vuelve a probar. El detalle está en C:\\Windows\\System32\\Sysprep\\Panther\\setupact.log."}


def generalizar(motor, uuid, sigue=lambda: True):
    """Sysprep: quita la identidad (SID, nombre de equipo, certificado de Escritorio remoto). Al volver hay que apagarlo; cada copia se pone a punto
    sola la primera vez que arranca, y este mismo escritorio también."""
    try:
        cod, _ = Invitado(motor, uuid, sigue).powershell((AQUI / "generalizar.ps1").read_text(encoding="utf-8"), espera=1200)
    except Mudo as err:
        raise Problema("Este Windows no contesta. Comprueba que está preparado y que ha terminado de arrancar.", 409) from err
    if cod:
        raise Problema(FALLOS.get(cod, FALLOS[12]), 409)
