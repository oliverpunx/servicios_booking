# Crea (o recrea) la tarea programada de sync-bl.ps1 y la ejecuta una vez.
# - Elimina la tarea anterior "API Booking - sync-transoceanica-bl" (y la de sync-bl si ya existía).
# - Crea "API Booking - sync-bl": cada 5 minutos, como SYSTEM, sin ejecuciones superpuestas.
# Ejecutar en PowerShell COMO ADMINISTRADOR:
#   powershell -NoProfile -ExecutionPolicy Bypass -File .\crear-tarea-sync-bl.ps1
# Opcional: -Carpeta "C:\Servicios\api-bookings" -Minutos 5
param(
    [string]$Carpeta = "C:\Servicios\api-bookings",
    [ValidateRange(1, 1440)][int]$Minutos = 5
)
$ErrorActionPreference = "Stop"

$old    = "API Booking - sync-transoceanica-bl"
$name   = "API Booking - sync-bl"
$script = Join-Path $Carpeta "sync-bl.ps1"
$log    = Join-Path $Carpeta "logs\sync-bl.log"

# 1. Debe ejecutarse como administrador
$admin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(
    [Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $admin) {
    Write-Host "ERROR: abra PowerShell con 'Ejecutar como administrador' y vuelva a ejecutar este script." -ForegroundColor Red
    exit 1
}

# 2. Comprobaciones previas
if (-not (Test-Path $script)) {
    Write-Host "ERROR: no existe $script" -ForegroundColor Red
    exit 1
}
if (-not [Environment]::GetEnvironmentVariable("API_GANZ_KEY", "Machine")) {
    Write-Host "AVISO: falta la variable de Windows API_GANZ_KEY (nivel Machine); la tarea fallará con 'falta la variable'." -ForegroundColor Yellow
}
$svc = Get-Service ApiBooking -ErrorAction SilentlyContinue
if (-not $svc -or $svc.Status -ne "Running") {
    Write-Host "AVISO: el servicio ApiBooking no está en ejecución; la tarea no podrá llamar a la API." -ForegroundColor Yellow
}

# 3. Eliminar la tarea anterior (y la nueva si ya existía)
foreach ($t in @($old, $name)) {
    if (Get-ScheduledTask -TaskName $t -ErrorAction SilentlyContinue) {
        Stop-ScheduledTask -TaskName $t -ErrorAction SilentlyContinue
        Unregister-ScheduledTask -TaskName $t -Confirm:$false
        Write-Host "Eliminada: $t"
    }
}

# 4. Crear la tarea
$action   = New-ScheduledTaskAction -Execute "powershell.exe" `
            -Argument "-NoProfile -NonInteractive -ExecutionPolicy Bypass -File `"$script`""
$trigger  = New-ScheduledTaskTrigger -Once -At (Get-Date).Date `
            -RepetitionInterval (New-TimeSpan -Minutes $Minutos)
$settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew `
            -ExecutionTimeLimit (New-TimeSpan -Hours 1) -StartWhenAvailable
Register-ScheduledTask -TaskName $name -Action $action -Trigger $trigger `
    -Settings $settings -User "SYSTEM" -RunLevel Highest | Out-Null
Write-Host "Creada: $name (cada $Minutos minutos) -> $script" -ForegroundColor Green

# 5. Ejecutarla ahora y esperar a que termine (máximo 5 minutos)
Start-ScheduledTask -TaskName $name
Write-Host "Ejecutando..."
$limite = (Get-Date).AddMinutes(5)
Start-Sleep -Seconds 5
while ((Get-ScheduledTask -TaskName $name).State -eq "Running" -and (Get-Date) -lt $limite) {
    Start-Sleep -Seconds 5
}

# 6. Resultado
$info = Get-ScheduledTaskInfo -TaskName $name
$texto = switch ($info.LastTaskResult) {
    0       { "OK" }
    2       { "se ejecutó, pero algún BL tuvo error (ver el log)" }
    1       { "no pudo llamar a la API (servicio detenido o falta API_GANZ_KEY)" }
    267009  { "todavía en ejecución" }
    267011  { "aún no se ha ejecutado" }
    default { "código $($info.LastTaskResult)" }
}
Write-Host ""
Write-Host "Última ejecución : $($info.LastRunTime)"
Write-Host "Resultado        : $($info.LastTaskResult) = $texto"
Write-Host "Próxima ejecución: $($info.NextRunTime)"
Write-Host ""
if (Test-Path $log) {
    Write-Host "Últimas líneas de $log :"
    Get-Content $log -Tail 15
} else {
    Write-Host "Todavía no existe $log"
}
