# BL de TODOS los proveedores logisticos (consulta-bl).
# La API lee los BL pendientes del slug consulta-bl (DB Gateway) y envia cada uno al proveedor
# de su columna proveedor_logistico: TRANSOCEANICA -> GANZ (GANZ_BL_URL); BLUE PACIFIC -> Blue Pacific
# (GET por booking para el HBL + POST por HBL). Registra en Oracle los aceptados (DBGW_BL_RESULT_SLUG).
# Requiere la variable de entorno API_GANZ_KEY con el valor de API_KEY del .env.
# Log: logs\sync-bl.log (tambien se muestra en pantalla).
# Uso: sync-bl.ps1 [-BaseUrl http://127.0.0.1:8077]
param(
    [string]$BaseUrl = "http://127.0.0.1:8077"
)
$ErrorActionPreference = "Stop"
$dir    = $PSScriptRoot
$base   = $BaseUrl.TrimEnd("/")
$logDir = Join-Path $dir "logs"
$log    = Join-Path $logDir "sync-bl.log"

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
    # Una ejecucion puede tardar varios minutos si hay muchos BL.
    $r = Invoke-RestMethod -Method Post -Uri "$base/api/v1/bl/sync-pending" -Headers @{ "X-API-Key" = $key } -TimeoutSec 3600
} catch {
    $detail = $_.ErrorDetails.Message
    if (-not $detail) { $detail = $_.Exception.Message }
    Write-Log "ERROR no se pudo ejecutar la creacion de BL: $detail"
    exit 1
}

Write-Log "BL pendientes: $($r.source_slug) filas=$($r.source_rows) columnas=$($r.source_columns -join ',') | registro: $($r.result_slug)"
$prov = ($r.by_provider.PSObject.Properties | ForEach-Object { "$($_.Name)=$($_.Value)" }) -join ', '
Write-Log "Por proveedor: $prov"
if ($r.disabled_providers) { Write-Log "Proveedores deshabilitados (sus BL quedan pendientes): $($r.disabled_providers -join ', ')" }
foreach ($item in $r.results) {
    $p = "[$($item.proveedor)]"
    $h = ""
    if ($item.hbl) { $h = " hbl=$($item.hbl)" }
    if ($item.status -eq "ok") {
        Write-Log "OK $p $($item.booking)$h ref=$($item.gateway_request_id)"
    } elseif ($item.status -eq "exists") {
        Write-Log "YA EXISTE $p $($item.booking) (no se creo; confirmado) ref=$($item.gateway_request_id)"
    } elseif ($item.status -eq "skipped") {
        Write-Log "OMITIDO $p $($item.booking) (proveedor deshabilitado; queda pendiente)"
    } elseif ($item.status -eq "partial") {
        Write-Log "PARCIAL $p $($item.booking)$h [$($item.http_status)] $($item.detail)"
    } else {
        $prov = ""
        if ($item.ganz_status) { $prov = " ganz=$($item.ganz_status)" }
        if ($item.bp_status) { $prov = " bluepacific=$($item.bp_status)" }
        $msg = ""
        if ($item.ganz_message) { $msg = " | GANZ: $($item.ganz_message)" }
        if ($item.bp_message) { $msg = " | Blue Pacific: $($item.bp_message)" }
        Write-Log "ERROR $p $($item.booking)$h [$($item.http_status)$prov] $($item.detail)$msg"
    }
}

Write-Log "FIN filas=$($r.source_rows) bl=$($r.total) ok=$($r.ok) ya_existian=$($r.exists) parcial=$($r.partial) omitidos=$($r.skipped) error=$($r.errors) segundos=$($r.seconds)"
if ($r.data_file) { Write-Log "Respaldo (BL enviados y respuestas de los proveedores) en $($r.data_file)" }
if (($r.errors + $r.partial) -gt 0) { exit 2 }
