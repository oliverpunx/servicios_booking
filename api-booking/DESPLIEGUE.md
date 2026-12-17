# Despliegue en producción — API Booking (GANZ / Blue Pacific)

Paquete del 11/12/2026. Destino: `C:\Servicios\api-bookings` (servicio WinSW `ApiBooking`, puerto 8077).

## Qué incluye / qué no

Incluye: `app\`, `requirements.txt`, `requirements-lock.txt` (versiones exactas probadas), scripts `sync-transoceanica.ps1`, `sync-bluepacific.ps1`, `sync-bl.ps1`,
`ApiBooking.xml` (configuración WinSW), `README.md`, `.env.example` y `.env.produccion.ejemplo`.

No incluye (a propósito): `.env`, `.venv`, `logs`, `data`, `ApiBooking.exe` (ya está en el servidor), PDFs,
`instrucciones-blue-pacific.txt` (tiene un token), `bookings.txt`, `json_bl.json`, `Dockerfile`.

## Pasos (PowerShell como administrador)

1. Detener el servicio: `Stop-Service ApiBooking`
2. Respaldar la carpeta actual (por ejemplo, copiar `C:\Servicios\api-bookings` a `api-bookings-respaldo-AAAAMMDD`).
3. Descomprimir el zip **sobre** `C:\Servicios\api-bookings` (reemplazar archivos). No borra el `.env`, `logs` ni `data`.
4. Borrar los scripts que ya no se usan, si están: `sync-transoceanica-bl.ps1`, `sync-bluepacific-updates.ps1`
   y `sync-bookings.ps1`.
5. Dependencias, versiones exactas probadas (incluye `truststore`, `portalocker`, `concurrent-log-handler`):
   `C:\Servicios\api-bookings\.venv\Scripts\python.exe -m pip install -r C:\Servicios\api-bookings\requirements-lock.txt`
   Recomendado después: `...\python.exe -m pip install pip-audit` y `...\python.exe -m pip_audit -r requirements-lock.txt`.
6. Revisar el `.env` con `.env.produccion.ejemplo` (variables [OBL]). `ENVIRONMENT` debe ser exactamente
   `production` (otro texto, como `prod`, impide arrancar). Quitar `DBGW_BP_SAVE_SLUG`,
   `DBGW_BP_UPDATES_SLUG`, `DBGW_BP_CONFIRM_SLUG`.
7. Iniciar: `Start-Service ApiBooking`. Revisar `logs\api-ganz.log` ("API iniciada environment=production") y
   `logs\ApiBooking.err.log` si no arranca.
8. Tareas programadas: la de BL debe ejecutar `sync-bl.ps1` (antes `sync-transoceanica-bl.ps1`).
   `sync-transoceanica.ps1` y `sync-bluepacific.ps1` siguen igual.
9. Probar una vez a mano cada script y revisar su log en `logs\`.

## Volver atrás

`Stop-Service ApiBooking`, restaurar la carpeta respaldada en el paso 2, `Start-Service ApiBooking`.
