# Deja este Windows listo para copiarse. Lo manda el portal al guardar una plantilla; al volver con 0, el portal lo apaga.
# Códigos: 10 cifrado, 11 actualización a medias, 12 sysprep no ha podido.
$sys = "$env:WINDIR\System32\Sysprep"; $reg = "$sys\Panther\setupact.log"
$v = Get-CimInstance -Namespace root/CIMV2/Security/MicrosoftVolumeEncryption -ClassName Win32_EncryptableVolume -Filter "DriveLetter='$env:SystemDrive'" -EA SilentlyContinue
if ($v -and (Invoke-CimMethod -InputObject $v -MethodName GetConversionStatus).ConversionStatus -ne 0) { exit 10 }
if (Test-Path 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Component Based Servicing\RebootPending') { exit 11 }

# De una plantilla sale una clase entera: lo que se tecleó al prepararla contaría la solución de la práctica.
Get-ChildItem "$env:SystemDrive\Users" -Directory -Force | ForEach-Object {
  Remove-Item "$($_.FullName)\AppData\Roaming\Microsoft\Windows\PowerShell\PSReadLine\*.txt", "$($_.FullName)\AppData\Roaming\Microsoft\Windows\Recent\*", "$($_.FullName)\AppData\Local\Temp\*" -Recurse -Force -EA SilentlyContinue }
Remove-Item "$env:WINDIR\Temp\*", "$env:ProgramData\Pupitre\paso-*" -Recurse -Force -EA SilentlyContinue

# La primera vez que arranque una copia nadie tiene que contestar nada: mismo idioma, teclado y hora, y las cuentas que ya hay.
$x = { param($t) [Security.SecurityElement]::Escape([string]$t) }
$idioma = & $x (Get-Culture).Name; $sistema = & $x (Get-WinSystemLocale).Name; $ventanas = & $x (Get-UICulture).Name; $hora = & $x (Get-TimeZone).Id
$teclado = & $x ('{0:x4}:{1}' -f (Get-Culture).LCID, (Get-ItemProperty 'Registry::HKEY_USERS\.DEFAULT\Keyboard Layout\Preload' -EA SilentlyContinue).'1')
$c = { param($n) "<component name=`"$n`" processorArchitecture=`"amd64`" publicKeyToken=`"31bf3856ad364e35`" language=`"neutral`" versionScope=`"nonSxS`">" }
@"
<?xml version="1.0" encoding="utf-8"?>
<unattend xmlns="urn:schemas-microsoft-com:unattend">
<settings pass="generalize">$(& $c 'Microsoft-Windows-PnpSysprep')<PersistAllDeviceInstalls>true</PersistAllDeviceInstalls><DoNotCleanUpNonPresentDevices>true</DoNotCleanUpNonPresentDevices></component></settings>
<settings pass="specialize">$(& $c 'Microsoft-Windows-Shell-Setup')<ComputerName>*</ComputerName><RegisteredOrganization>PUPITRE</RegisteredOrganization><TimeZone>$hora</TimeZone></component>
$(& $c 'Microsoft-Windows-TerminalServices-LocalSessionManager')<fDenyTSConnections>false</fDenyTSConnections></component></settings>
<settings pass="oobeSystem">$(& $c 'Microsoft-Windows-International-Core')<InputLocale>$teclado</InputLocale><SystemLocale>$sistema</SystemLocale><UILanguage>$ventanas</UILanguage><UserLocale>$idioma</UserLocale></component>
$(& $c 'Microsoft-Windows-Shell-Setup')<TimeZone>$hora</TimeZone><OOBE><HideEULAPage>true</HideEULAPage><HideOEMRegistrationScreen>true</HideOEMRegistrationScreen><HideOnlineAccountScreens>true</HideOnlineAccountScreens><HideWirelessSetupInOOBE>true</HideWirelessSetupInOOBE><ProtectYourPC>3</ProtectYourPC><SkipMachineOOBE>true</SkipMachineOOBE><SkipUserOOBE>true</SkipUserOOBE></OOBE></component></settings>
</unattend>
"@ | Set-Content "$env:ProgramData\Pupitre\copia.xml" -Encoding UTF8

function Estado { (Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Setup\State').ImageState }
$quitados = @{}
for ($i = 0; $i -lt 40; $i++) {
  Remove-Item $reg, "$sys\Sysprep_succeeded.tag" -Force -EA SilentlyContinue
  $p = Start-Process "$sys\sysprep.exe" '/generalize', '/oobe', '/quit', '/quiet', "/unattend:$env:ProgramData\Pupitre\copia.xml" -Wait -PassThru
  if ((Test-Path "$sys\Sysprep_succeeded.tag") -and (Estado) -eq 'IMAGE_STATE_GENERALIZE_RESEAL_TO_OOBE') { exit 0 }
  # Lo normal es que falle por una aplicación de la Tienda que solo tiene una cuenta. Sysprep dice cuál: se quita esa y se repite.
  $n = Select-String -Path $reg -Pattern 'Package (\S+) was installed for a user, but not provisioned' -EA SilentlyContinue | ForEach-Object { $_.Matches[0].Groups[1].Value } | Where-Object { -not $quitados[$_] } | Select-Object -Unique
  if (-not $n) { exit 12 }
  foreach ($k in $n) { $quitados[$k] = 1; Remove-AppxPackage -Package $k -AllUsers -EA SilentlyContinue }
}
exit 12
