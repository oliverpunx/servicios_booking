# TRANSOCEANICA (GANZ): sincroniza en Oracle los bookings pendientes (proveedor_logistico = TRANSOCEANICA).
# La API lee los pendientes del slug booking-pendientes (DB Gateway) y procesa cada uno.
# Requiere la variable de entorno API_GANZ_KEY con el valor de API_KEY del .env.
# Log: logs\sync-transoceanica.log (tambien se muestra en pantalla).
# Uso: sync-transoceanica.ps1 [-BaseUrl http://127.0.0.1:8077]
param(
    [string]$BaseUrl = "http://127.0.0.1:8077"
)
$ErrorActionPreference = "Stop"
$dir    = $PSScriptRoot
$base   = $BaseUrl.TrimEnd("/")
$logDir = Join-Path $dir "logs"
$log    = Join-Path $logDir "sync-transoceanica.log"

New-Item -ItemType Directory -Force $logDir | Out-Null

function Write-Log([string]$msg) {
    $line = "$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') $msg"
    Write-Output $line
    Add-Content -Path $log -Value $line -Encoding UTF8
}

Write-Log "INICIO $base"

$key = [Environment]::GetEnvironmentVariable("API_GANZ_KEY", "Machine")
if (-not $key) { $key = [Environment]::GetEnvironmentVariable("API_GANZ_KEY", "User") }
if (-not $key) { Write-Log "ERROR falta la variable de entorno API_GANZ_KEY"; exit 1 }

try {
    # Una ejecucion puede tardar varios minutos si hay muchos pendientes.
    $r = Invoke-RestMethod -Method Post -Uri "$base/api/v1/shipments/sync-pending" -Headers @{ "X-API-Key" = $key } -TimeoutSec 3600
} catch {
    $detail = $_.ErrorDetails.Message
    if (-not $detail) { $detail = $_.Exception.Message }
    Write-Log "ERROR no se pudo ejecutar la sincronizacion: $detail"
    exit 1
}

if ($r.disabled) {
    # Proveedor apagado con PROVEEDORES_DESHABILITADOS en el .env: no es un error.
    Write-Log "DESHABILITADO $($r.provider): $($r.detail)"
    Write-Log "FIN deshabilitado"
    exit 0
}

Write-Log "Pendientes: $($r.pending_slug) filas=$($r.pending_rows) columnas=$($r.pending_columns -join ',') | existe: $($r.exists_slug) | actualiza: $($r.update_slug) | registra: $($r.write_slug)"
foreach ($item in $r.results) {
    if ($item.status -eq "ok") {
        Write-Log "OK $($item.booking) accion=$($item.action) registros=$($item.records) ref=$($item.gateway_request_id)"
    } else {
        Write-Log "ERROR $($item.booking) [$($item.http_status)] $($item.detail)"
    }
}

if ($r.pending_rows -gt 0 -and $r.total -eq 0) { Write-Log "AVISO la consulta de pendientes devolvio $($r.pending_rows) filas pero ninguna trae booking en la columna configurada" }
Write-Log "FIN filas=$($r.pending_rows) pendientes=$($r.total) ok=$($r.ok) error=$($r.errors) segundos=$($r.seconds)"
if ($r.data_file) { Write-Log "Datos GANZ guardados en $($r.data_file)" }
if ($r.errors -gt 0) { exit 2 }
