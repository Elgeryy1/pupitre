# Prepara este Windows para usarlo desde Pupitre. Lo lanza «Preparar este Windows.cmd»; con -Deshacer, vuelve a dejar los ajustes como estaban.
param([switch]$Deshacer)
$ErrorActionPreference = 'Stop'; $ProgressPreference = 'SilentlyContinue'
$casa = "$env:ProgramData\Pupitre"; $antes = "$casa\antes.json"; $hecho = "$casa\preparado.json"
$Host.UI.RawUI.WindowTitle = 'Preparar este Windows'
function Paso($t) { Write-Host "  $t" -ForegroundColor Cyan }
function Fin($t, $color, $codigo) { Write-Host ''; Write-Host "  $t" -ForegroundColor $color; Write-Host ''; Read-Host '  Pulsa Intro para cerrar' | Out-Null; exit $codigo }

# Ajustes del registro: ruta, nombre, valor nuevo. Lo que hubiera antes se guarda para poder deshacerlo.
$au = 'HKLM:\SOFTWARE\Policies\Microsoft\Windows\WindowsUpdate'
$ajustes = @(
  @('HKLM:\SYSTEM\CurrentControlSet\Control\Terminal Server', 'fDenyTSConnections', 0),                              # Escritorio remoto
  @('HKLM:\SYSTEM\CurrentControlSet\Control\Terminal Server\WinStations\RDP-Tcp', 'UserAuthentication', 1),          # con NLA: la contraseña, antes de abrir sesión
  @("$au\AU", 'AUOptions', 2), @("$au\AU", 'NoAutoRebootWithLoggedOnUsers', 1),                                       # Windows Update avisa, pero ni descarga ni reinicia solo
  @($au, 'ExcludeWUDriversInQualityUpdate', 1),
  @('HKLM:\SOFTWARE\Policies\Microsoft\WindowsStore', 'AutoDownload', 2),
  @('HKLM:\SYSTEM\CurrentControlSet\Control\BitLocker', 'PreventDeviceEncryption', 1),                               # sin cifrado automático: un clon tiene otro TPM
  @('HKLM:\SYSTEM\CurrentControlSet\Control\Session Manager\Power', 'HiberbootEnabled', 0)                           # parar es parar: sin inicio rápido
)
function Leer($r, $n) { $k = Get-ItemProperty -Path $r -Name $n -ErrorAction SilentlyContinue; if ($k) { $k.$n } else { $null } }
function Poner($r, $n, $v) { if (-not (Test-Path $r)) { New-Item -Path $r -Force | Out-Null }; New-ItemProperty -Path $r -Name $n -Value $v -PropertyType DWord -Force | Out-Null }
$cortafuegos = '@FirewallAPI.dll,-28752'      # reglas de Escritorio remoto, en cualquier idioma

try {
  if ($Deshacer) {
    if (-not (Test-Path $antes)) { Fin 'Este Windows no se ha preparado: no hay nada que deshacer.' Yellow 1 }
    $a = Get-Content $antes -Raw -Encoding UTF8 | ConvertFrom-Json
    Paso 'Devolviendo los ajustes a como estaban...'
    foreach ($x in $a.registro) { if ($null -eq $x.valor) { Remove-ItemProperty -Path $x.ruta -Name $x.nombre -ErrorAction SilentlyContinue } else { Poner $x.ruta $x.nombre $x.valor } }
    if (-not $a.cortafuegos) { Disable-NetFirewallRule -Group $cortafuegos }
    if (Test-Path "$casa\energia.pow") { powercfg /import "$casa\energia.pow" $a.plan 2>$null | Out-Null; powercfg /setactive $a.plan | Out-Null }
    if ($a.hibernar) { powercfg /hibernate on 2>$null | Out-Null }
    Remove-Item $hecho, $antes, "$casa\energia.pow" -ErrorAction SilentlyContinue
    Fin "Listo. Los controladores siguen puestos porque el disco los necesita: antes de quitarlos en «Aplicaciones instaladas» («Virtio-win-guest-tools»), elige en Pupitre disco SATA y red Intel." Green 0
  }

  $so = Get-CimInstance Win32_OperatingSystem
  if (-not [Environment]::Is64BitOperatingSystem -or [int]$so.BuildNumber -lt 17763) { Fin 'Hace falta Windows 10, Windows 11 o Windows Server 2019 o posterior, de 64 bits.' Red 1 }
  if ((Get-CimInstance Win32_ComputerSystem).Manufacturer -notmatch 'QEMU|KVM|Ubuntu|Red Hat|oVirt') { Fin 'Esto no parece un escritorio de Pupitre. No se ha cambiado nada.' Red 1 }
  New-Item $casa -ItemType Directory -Force | Out-Null
  # Solo administración y el sistema pueden escribir aquí: el portal y las tareas pasan por esta carpeta.
  icacls $casa /inheritance:r /grant '*S-1-5-18:(OI)(CI)F' '*S-1-5-32-544:(OI)(CI)F' '*S-1-5-32-545:(OI)(CI)RX' /Q | Out-Null
  Remove-Item $hecho -ErrorAction SilentlyContinue

  if (-not (Test-Path $antes)) {
    $plan = [regex]::Match((powercfg /getactivescheme | Out-String), '[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}').Value
    powercfg /export "$casa\energia.pow" $plan | Out-Null
    @{ registro = @($ajustes | ForEach-Object { @{ ruta = $_[0]; nombre = $_[1]; valor = (Leer $_[0] $_[1]) } }); plan = $plan
       hibernar = [bool](Leer 'HKLM:\SYSTEM\CurrentControlSet\Control\Power' 'HibernateEnabled')
       cortafuegos = [bool](Get-NetFirewallRule -Group $cortafuegos -ErrorAction SilentlyContinue | Where-Object Enabled -eq 'True') } | ConvertTo-Json -Depth 4 | Set-Content $antes -Encoding UTF8
  }

  Paso '1 de 3. Controladores y agentes. Puede tardar unos minutos y la pantalla puede parpadear...'
  $p = Start-Process "$PSScriptRoot\virtio-win-guest-tools.exe" '/install', '/quiet', '/norestart', '/log', "`"$casa\controladores.log`"" -Wait -PassThru
  if ($p.ExitCode -notin 0, 3010, 1638) { Fin "No se han podido instalar los controladores (código $($p.ExitCode)). Reinicia Windows y vuelve a probar." Red 1 }

  Paso '2 de 3. Escritorio remoto, energía y actualizaciones...'
  foreach ($x in $ajustes) { Poner $x[0] $x[1] $x[2] }
  Enable-NetFirewallRule -Group $cortafuegos -ErrorAction SilentlyContinue
  foreach ($x in 'standby-timeout-ac', 'standby-timeout-dc', 'hibernate-timeout-ac', 'hibernate-timeout-dc', 'monitor-timeout-ac', 'monitor-timeout-dc') { powercfg /change $x 0 }
  powercfg /hibernate off 2>$null | Out-Null
  powercfg /setacvalueindex SCHEME_CURRENT SUB_BUTTONS PBUTTONACTION 3 | Out-Null; powercfg /setactive SCHEME_CURRENT | Out-Null      # el botón de apagado, que pulsa Pupitre, apaga

  Paso '3 de 3. Comprobando...'
  # Windows 11 puede haber empezado a cifrar el disco por su cuenta. Con el TPM de otra máquina, un clon pediría la clave de recuperación.
  $cifrado = 'no'
  $v = Get-CimInstance -Namespace root/CIMV2/Security/MicrosoftVolumeEncryption -ClassName Win32_EncryptableVolume -Filter "DriveLetter='$env:SystemDrive'" -ErrorAction SilentlyContinue
  if ($v -and (Invoke-CimMethod -InputObject $v -MethodName GetConversionStatus).ConversionStatus -ne 0) { manage-bde -off $env:SystemDrive | Out-Null; $cifrado = 'quitando' }
  $disco = $false
  for ($i = 0; $i -lt 30 -and -not $disco; $i++) {      # el CD también está conectado como disco virtio para que Windows deje puesto su controlador
    $disco = [bool](Get-CimInstance Win32_PnPEntity -Filter "Service='viostor' AND ConfigManagerErrorCode=0") -and (Leer 'HKLM:\SYSTEM\CurrentControlSet\Services\viostor' 'Start') -eq 0
    if (-not $disco) { Start-Sleep 2 }
  }
  if ((Get-Service QEMU-GA -ErrorAction SilentlyContinue).Status -ne 'Running') { Fin 'El agente de Pupitre no se ha puesto en marcha. Reinicia Windows y vuelve a probar.' Red 1 }
  $remoto = [int]$so.OperatingSystemSKU -notin 98, 99, 100, 101      # las ediciones Home no admiten que se entre por escritorio remoto
  @{ version = 1; disco = $disco; remoto = $remoto; usuario = [Environment]::UserName; cifrado = $cifrado; compilacion = $so.BuildNumber } | ConvertTo-Json | Set-Content $hecho -Encoding UTF8
  if (-not $remoto) { Write-Host '  Esta edición (Home) no permite entrar por escritorio remoto. Lo demás funciona igual.' -ForegroundColor Yellow }
  Fin 'Listo. Guarda lo que tengas abierto: Pupitre va a parar e iniciar este equipo para terminar.' Green 0
} catch {
  Fin "Algo ha fallado: $($_.Exception.Message)" Red 1
}
