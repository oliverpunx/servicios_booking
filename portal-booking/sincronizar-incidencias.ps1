# Lee los logs de la API y actualiza las incidencias del portal.
# Lo ejecuta la tarea programada "Portal Booking - sincronizar-incidencias" (ver crear-tarea-sincronizar.ps1).
# Solo LEE la carpeta de la API; escribe únicamente en la base y los logs del portal.
$ErrorActionPreference = "Stop"
$base   = $PSScriptRoot
$python = Join-Path $base ".venv\Scripts\python.exe"
$log    = Join-Path $base "logs\sincronizar-incidencias.log"
New-Item -ItemType Directory -Force -Path (Join-Path $base "logs") | Out-Null

# Rotación simple: más de 5 MB -> .1 (se conserva una copia)
if ((Test-Path $log) -and ((Get-Item $log).Length -gt 5MB)) {
    Move-Item -Force $log "$log.1"
}

function Write-Log([string]$texto) {
    Add-Content -Path $log -Encoding UTF8 -Value ("{0} {1}" -f (Get-Date -Format "yyyy-MM-dd HH:mm:ss"), $texto)
}

if (-not (Test-Path $python)) {
    Write-Log "ERROR no existe $python (falta crear el entorno .venv del portal)"
    exit 1
}

Write-Log "INICIO"
Push-Location $base
try {
    $env:PYTHONIOENCODING = "utf-8"
    # PowerShell 5.1 convierte cada línea de stderr en error; con "Stop" abortaría la ejecución.
    $ErrorActionPreference = "Continue"
    $salida = & $python manage.py sincronizar_incidencias 2>&1
    $codigo = $LASTEXITCODE
    foreach ($linea in $salida) { Write-Log ([string]$linea) }
    if ($codigo -eq 0) { Write-Log "FIN ok" } else { Write-Log "FIN error codigo=$codigo" }
    exit $codigo
} catch {
    Write-Log ("ERROR " + $_.Exception.Message)
    exit 1
} finally {
    Pop-Location
}
