//! Los guiones, los mismos que en Python (comprobaciones.py y windows/preguntas.py). Los datos llegan siempre como argumentos, nunca pegados al texto.
pub(super) const BASE: &str = r##"PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin; LC_ALL=C.UTF-8; export PATH LC_ALL
u=$(getent passwd 1000); n=${u%%:*}; h=$(echo "$u" | cut -d: -f6)
ruta() { case "$1" in "~/"*) printf %s "${h:-/root}/${1#??}";; *) printf %s "$1";; esac; }
"##;
pub(super) fn linux(tipo: &str) -> Option<&'static str> {
    Some(match tipo {
        "archivo" => {
            r##"r=$(ruta "$1"); [ -e "$r" ] || exit 3; [ -n "$2" ] || { ls -ld -- "$r"; exit 0; }; [ -d "$r" ] && exit 4; [ -r "$r" ] || exit 5; head -c "$3" -- "$r""##
        }
        "paquete" => {
            r##"if command -v dpkg-query >/dev/null; then dpkg-query -W -f '${Status} ${Version}' "$1" 2>&1; elif command -v rpm >/dev/null; then rpm -q "$1" && echo ' ok installed '; else exit 127; fi"##
        }
        "servicio" => {
            r##"command -v systemctl >/dev/null || exit 127; systemctl is-active "$1"; systemctl is-enabled "$1" 2>&1; exit 0"##
        }
        "puerto" => r##"command -v ss >/dev/null || exit 127; ss -Hln"$2" "sport = :$1""##,
        "web" => {
            r##"command -v curl >/dev/null || exit 127; [ -z "$3" ] || set -- "$1" "$2" "$3" "$4" "$5" -H "Host: $3"; p=$1; c=$2; t=$4; k=$5; shift 5; { curl -sS -g -i -m "$t" --noproxy "*" "$@" -- "http://127.0.0.1:$p$c" 2>&1; } | head -c "$k""##
        }
        "usuario" => r##"getent passwd "$1" || exit 3; id -nG "$1""##,
        "grupo" => r##"getent group "$1" || exit 3"##,
        "permisos" => {
            r##"r=$(ruta "$1"); [ -e "$r" ] || [ -L "$r" ] || exit 3; stat -c "%a %U %G" -- "$r""##
        }
        "orden" => {
            r##"b=$(command -v bash || echo /bin/sh); exec 4>&1
if [ "$2" = persona ]; then [ -n "$n" ] || exit 126; cd "$h" 2>/dev/null; set -- "$1" "$3" "$4" runuser -u "$n" -- env HOME="$h" USER="$n" LOGNAME="$n" "$b" -c "$1"
else cd /root; set -- "$1" "$3" "$4" env HOME=/root USER=root LOGNAME=root "$b" -c "$1"; fi
t=$2; k=$3; shift 3
c=$({ { timeout -k 2 "$t" "$@" 2>&1 </dev/null 3>&- 4>&- & p=$!; wait $p; echo $? >&3; kill -KILL -$p 2>/dev/null; } | { head -c "$k"; cat >/dev/null; } >&4; } 3>&1)
exit "$c" "##
        }
        _ => return None,
    })
}
pub(super) fn windows(tipo: &str) -> Option<&'static str> {
    Some(match tipo {
        "archivo" => {
            r##"$r=$a[0];if($r -like '~/*'){
$q=(Get-CimInstance Win32_ComputerSystem).UserName;$s=$null
if($q){try{$s=(New-Object Security.Principal.NTAccount $q).Translate([Security.Principal.SecurityIdentifier]).Value}catch{}}
$l=@(Get-CimInstance Win32_UserProfile|?{-not $_.Special -and $_.SID -like 'S-1-5-21-*' -and (Test-Path $_.LocalPath)})
$u=$l|?{$_.SID -eq $s}|select -First 1
if(-not $u){$u=$l|sort LastUseTime -Descending|select -First 1}
if(-not $u){exit 5}
$s=$u.SID;$h=$u.LocalPath;$d="$h\Desktop"
$k=Get-ItemProperty "Registry::HKEY_USERS\$s\Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders" -Name Desktop -EA SilentlyContinue
if($k){$c=(Get-Item "Registry::HKEY_USERS\$s\Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders").GetValue('Desktop','','DoNotExpandEnvironmentNames') -replace '%USERPROFILE%',$h.Replace('$','$$');if($c -notmatch '%' -and (Test-Path -LiteralPath $c)){$d=$c}}
function Nada($p){while($p -and $p.Length -gt $h.Length){$i=Get-Item -LiteralPath $p -Force -EA SilentlyContinue;if($i -and ($i.Attributes -band 1024) -and $i.LinkType){exit 5};$p=Split-Path $p}}
$r=Join-Path $h $r.Substring(2)}
if(-not(Test-Path -LiteralPath $r)){exit 3}
$i=Get-Item -LiteralPath $r -Force;if(-not $a[1]){"$($i.FullName)  $($i.Length)  $($i.LastWriteTime)";exit 0};if($i.PSIsContainer){exit 4}
try{$f=New-Object IO.StreamReader ([IO.File]::Open($i.FullName,'Open','Read','ReadWrite'))}catch{exit 5}
$b=New-Object char[] ([int]$a[2]);$n=$f.ReadBlock($b,0,$b.Length);[Console]::Write($b,0,$n)"##
        }
        "paquete" => {
            r##"$l=@(Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\*','HKLM:\SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall\*','Registry::HKEY_USERS\S-1-5-21-*\Software\Microsoft\Windows\CurrentVersion\Uninstall\*' -EA SilentlyContinue|?{$_.DisplayName -and $_.DisplayName.IndexOf($a[0],[StringComparison]::OrdinalIgnoreCase) -ge 0})
if(-not $l){exit 1};$l|%{"$($_.DisplayName) $($_.DisplayVersion) ok installed"}"##
        }
        "servicio" => {
            r##"$s=Get-Service -Name $a[0] -EA SilentlyContinue;if(-not $s){"inactive`nnot-found";exit 0}
if($s.Status -eq 'Running'){'active'}else{'inactive'};if($s.StartType -eq 'Automatic'){'enabled'}else{'disabled'}"##
        }
        "puerto" => {
            r##"if($a[1] -eq 'u'){Get-NetUDPEndpoint -LocalPort ([int]$a[0]) -EA SilentlyContinue|%{"$($_.LocalAddress):$($_.LocalPort)"}}
else{Get-NetTCPConnection -State Listen -LocalPort ([int]$a[0]) -EA SilentlyContinue|%{"$($_.LocalAddress):$($_.LocalPort) $((Get-Process -Id $_.OwningProcess -EA SilentlyContinue).Name)"}};exit 0"##
        }
        "web" => {
            r##"$h=@();if($a[2]){$h='-H',"Host: $($a[2])"}
$ErrorActionPreference='Continue';$t=(& "$env:WINDIR\System32\curl.exe" -sS -g -i -m $a[3] --noproxy '*' @h "http://127.0.0.1:$($a[0])$($a[1])" 2>&1|%{"$_"}) -join "`r`n"
[Console]::Write($t.Substring(0,[Math]::Min($t.Length,[int]$a[4])));exit 0"##
        }
        "usuario" => {
            r##"$u=Get-LocalUser -Name $a[0] -EA SilentlyContinue;if(-not $u){exit 3};"$($u.Name) $($u.SID) activa=$($u.Enabled)"
$g=@(Get-LocalGroup|?{$n=$_;try{(Get-LocalGroupMember $n -EA Stop).SID -contains $u.SID}catch{$false}}|%{$_.Name});if($a[1] -and $g -contains $a[1]){$g+=$a[1]};$g -join ' '"##
        }
        "grupo" => {
            r##"$g=Get-LocalGroup -Name $a[0] -EA SilentlyContinue;if(-not $g){exit 3};$g.Name;Get-LocalGroupMember $g -EA SilentlyContinue|%{$_.Name}"##
        }
        _ => return None,
    })
}
/// Un proceso aparte, que se corta entero al acabarse el tiempo: también lo que haya dejado detrás.
pub(super) const ORDEN: &str = r##"$i=New-Object Diagnostics.ProcessStartInfo 'powershell.exe',("-NoProfile -NonInteractive -ExecutionPolicy Bypass -EncodedCommand "+$a[0])
$i.UseShellExecute=$false;$i.CreateNoWindow=$true;$i.WorkingDirectory=$env:SystemDrive+'\';$i.RedirectStandardInput=$true;$i.RedirectStandardOutput=$true;$i.RedirectStandardError=$true;$i.StandardOutputEncoding=[Text.Encoding]::UTF8
$p=[Diagnostics.Process]::Start($i);$p.StandardInput.Close();$s=$p.StandardOutput.ReadToEndAsync();$e=$p.StandardError.ReadToEndAsync()
if($p.WaitForExit([int]$a[1]*1000)){$c=$p.ExitCode}else{taskkill /T /F /PID $p.Id 2>&1|Out-Null;$c=124}
if($s.Wait(2000)){$t=$s.Result;[Console]::Write($t.Substring(0,[Math]::Min($t.Length,[int]$a[2])))}
if($c -lt 0 -or $c -gt 255){$c=1};exit $c"##;
/// Como en bash, el código es el de lo último que se ejecuta: un error ya tratado a mitad no cuenta.
pub(super) const DENTRO: &str = r##"[Console]::OutputEncoding=New-Object Text.UTF8Encoding $false;$ProgressPreference='SilentlyContinue';$global:fin=1
& {
%s
$global:fin=if($?){0}elseif($LASTEXITCODE){$LASTEXITCODE}else{1}
} 2>&1|Out-String -Width 400
exit $global:fin
"##;
