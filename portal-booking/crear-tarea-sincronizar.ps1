# Crea (o recrea) la tarea programada que sincroniza las incidencias del portal y la ejecuta una vez.
# - "Portal Booking - sincronizar-incidencias": cada 5 minutos, como SYSTEM, sin ejecuciones superpuestas.
# - No toca ninguna tarea de la API ("API Booking - ...").
# Ejecutar en PowerShell COMO ADMINISTRADOR:
#   powershell -NoProfile -ExecutionPolicy Bypass -File .\crear-tarea-sincronizar.ps1
# Opcional: -Carpeta "C:\Servicios\portal-booking" -Minutos 5
param(
    [string]$Carpeta = "C:\Servicios\portal-booking",
    [ValidateRange(1, 1440)][int]$Minutos = 5
)
$ErrorActionPreference = "Stop"

$name   = "Portal Booking - sincronizar-incidencias"
$script = Join-Path $Carpeta "sincronizar-incidencias.ps1"
$log    = Join-Path $Carpeta "logs\sincronizar-incidencias.log"

$admin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(
    [Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $admin) {
    Write-Host "ERROR: abra PowerShell con 'Ejecutar como administrador' y vuelva a ejecutar este script." -ForegroundColor Red
    exit 1
}
foreach ($f in @($script, (Join-Path $Carpeta ".venv\Scripts\python.exe"), (Join-Path $Carpeta ".env"))) {
    if (-not (Test-Path $f)) {
        Write-Host "ERROR: no existe $f (complete antes los pasos de DESPLIEGUE.md)" -ForegroundColor Red
        exit 1
    }
}

if (Get-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue) {
    Stop-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue
    Unregister-ScheduledTask -TaskName $name -Confirm:$false
    Write-Host "Eliminada: $name"
}

$action   = New-ScheduledTaskAction -Execute "powershell.exe" `
            -Argument "-NoProfile -NonInteractive -ExecutionPolicy Bypass -File `"$script`""
$trigger  = New-ScheduledTaskTrigger -Once -At (Get-Date).Date `
            -RepetitionInterval (New-TimeSpan -Minutes $Minutos)
$settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew `
            -ExecutionTimeLimit (New-TimeSpan -Minutes 30) -StartWhenAvailable
Register-ScheduledTask -TaskName $name -Action $action -Trigger $trigger `
    -Settings $settings -User "SYSTEM" -RunLevel Highest | Out-Null
Write-Host "Creada: $name (cada $Minutos minutos) -> $script" -ForegroundColor Green

Start-ScheduledTask -TaskName $name
$limite = (Get-Date).AddMinutes(5)
do { Start-Sleep -Seconds 3 } while ((Get-ScheduledTask -TaskName $name).State -eq "Running" -and (Get-Date) -lt $limite)

$info = Get-ScheduledTaskInfo -TaskName $name
Write-Host ("Última ejecución: {0}  resultado: {1}  (0 = correcto)" -f $info.LastRunTime, $info.LastTaskResult)
if (Test-Path $log) {
    Write-Host "--- últimas líneas de $log"
    Get-Content $log -Tail 8
}
