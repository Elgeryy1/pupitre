"""Las comprobaciones de una práctica, y las órdenes sueltas, dentro de un Windows. Contestan con los mismos códigos y el mismo aspecto
que las de Linux (comprobaciones.py), así que se juzgan igual. Los datos llegan aparte, nunca pegados al guion."""
from ..almacen import Problema
from . import CASA, _codificado

RUTA = CASA.replace("exit 4", "exit 5").replace("function Recta", "function Nada") + "$r=Join-Path $h $r.Substring(2)"
MIRA = "$r=$a[0];if($r -like '~/*'){" + RUTA + "}\nif(-not(Test-Path -LiteralPath $r)){exit 3}\n"
GUIONES = {
    # Lo que guardan el Bloc de notas o «>» puede ir en UTF-16: se lee según su marca y se manda en UTF-8.
    "archivo": MIRA + r"""$i=Get-Item -LiteralPath $r -Force;if(-not $a[1]){"$($i.FullName)  $($i.Length)  $($i.LastWriteTime)";exit 0};if($i.PSIsContainer){exit 4}
try{$f=New-Object IO.StreamReader ([IO.File]::Open($i.FullName,'Open','Read','ReadWrite'))}catch{exit 5}
$b=New-Object char[] ([int]$a[2]);$n=$f.ReadBlock($b,0,$b.Length);[Console]::Write($b,0,$n)""",
    "paquete": r"""$l=@(Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\*','HKLM:\SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall\*','Registry::HKEY_USERS\S-1-5-21-*\Software\Microsoft\Windows\CurrentVersion\Uninstall\*' -EA SilentlyContinue|?{$_.DisplayName -and $_.DisplayName.IndexOf($a[0],[StringComparison]::OrdinalIgnoreCase) -ge 0})
if(-not $l){exit 1};$l|%{"$($_.DisplayName) $($_.DisplayVersion) ok installed"}""",
    "servicio": r"""$s=Get-Service -Name $a[0] -EA SilentlyContinue;if(-not $s){"inactive`nnot-found";exit 0}
if($s.Status -eq 'Running'){'active'}else{'inactive'};if($s.StartType -eq 'Automatic'){'enabled'}else{'disabled'}""",
    "puerto": r"""if($a[1] -eq 'u'){Get-NetUDPEndpoint -LocalPort ([int]$a[0]) -EA SilentlyContinue|%{"$($_.LocalAddress):$($_.LocalPort)"}}
else{Get-NetTCPConnection -State Listen -LocalPort ([int]$a[0]) -EA SilentlyContinue|%{"$($_.LocalAddress):$($_.LocalPort) $((Get-Process -Id $_.OwningProcess -EA SilentlyContinue).Name)"}};exit 0""",
    "web": r"""$h=@();if($a[2]){$h='-H',"Host: $($a[2])"}
$ErrorActionPreference='Continue';$t=(& "$env:WINDIR\System32\curl.exe" -sS -g -i -m $a[3] --noproxy '*' @h "http://127.0.0.1:$($a[0])$($a[1])" 2>&1|%{"$_"}) -join "`r`n"
[Console]::Write($t.Substring(0,[Math]::Min($t.Length,[int]$a[4])));exit 0""",
    "usuario": r"""$u=Get-LocalUser -Name $a[0] -EA SilentlyContinue;if(-not $u){exit 3};"$($u.Name) $($u.SID) activa=$($u.Enabled)"
$g=@(Get-LocalGroup|?{$n=$_;try{(Get-LocalGroupMember $n -EA Stop).SID -contains $u.SID}catch{$false}}|%{$_.Name});if($a[1] -and $g -contains $a[1]){$g+=$a[1]};$g -join ' '""",
    "grupo": r"""$g=Get-LocalGroup -Name $a[0] -EA SilentlyContinue;if(-not $g){exit 3};$g.Name;Get-LocalGroupMember $g -EA SilentlyContinue|%{$_.Name}""",
}
# Un proceso aparte, que se corta entero al acabarse el tiempo: también lo que haya dejado detrás.
ORDEN = r"""$i=New-Object Diagnostics.ProcessStartInfo 'powershell.exe',("-NoProfile -NonInteractive -ExecutionPolicy Bypass -EncodedCommand "+$a[0])
$i.UseShellExecute=$false;$i.CreateNoWindow=$true;$i.WorkingDirectory=$env:SystemDrive+'\';$i.RedirectStandardInput=$true;$i.RedirectStandardOutput=$true;$i.RedirectStandardError=$true;$i.StandardOutputEncoding=[Text.Encoding]::UTF8
$p=[Diagnostics.Process]::Start($i);$p.StandardInput.Close();$s=$p.StandardOutput.ReadToEndAsync();$e=$p.StandardError.ReadToEndAsync()
if($p.WaitForExit([int]$a[1]*1000)){$c=$p.ExitCode}else{taskkill /T /F /PID $p.Id 2>&1|Out-Null;$c=124}
if($s.Wait(2000)){$t=$s.Result;[Console]::Write($t.Substring(0,[Math]::Min($t.Length,[int]$a[2])))}
if($c -lt 0 -or $c -gt 255){$c=1};exit $c"""
# Como en bash, el código es el de lo último que se ejecuta: un error ya tratado a mitad no cuenta.
DENTRO = "[Console]::OutputEncoding=New-Object Text.UTF8Encoding $false;$ProgressPreference='SilentlyContinue';$global:fin=1\n& {\n%s\n$global:fin=if($?){0}elseif($LASTEXITCODE){$LASTEXITCODE}else{1}\n} 2>&1|Out-String -Width 400\nexit $global:fin\n"


def suelta(inv, orden, segundos, tope):
    """(código, salida) de una orden de PowerShell. 124: se ha pasado de tiempo."""
    return inv.powershell(ORDEN, _codificado(DENTRO.replace("%s", orden)), str(segundos), str(tope), espera=segundos + 12)


def preguntar(inv, x, args, tarda):
    c = x["comprobacion"]
    if c["tipo"] == "orden":
        if c["como"] == "persona":
            raise Problema("En Windows, las órdenes de una práctica solo se ejecutan como administración.")
        codigo, sale = suelta(inv, c["orden"], x["tiempo"], args[3])
        if codigo == 124:
            raise tarda(sale)
        return codigo, sale
    if c["tipo"] not in GUIONES:
        raise Problema("Los permisos de este tipo solo existen en Linux.")
    if c["tipo"] == "usuario":
        args = [c["usuario"], c["grupo"]]
    if c["tipo"] == "web":
        args[1] = args[1].replace('"', "%22")
    return inv.powershell(GUIONES[c["tipo"]], *args, espera=x["tiempo"] + 8)        # PowerShell tarda en abrirse
