# Despliegue del portal en Windows Server

Guía para instalar el portal en el **mismo servidor** de la API, en `C:\Servicios\portal-booking`.
El portal no modifica nada de la API (`C:\Servicios\api-bookings`), de su servicio ni de sus tareas.

Ejecute todo en **PowerShell como administrador**.

## 1. Requisitos

- Python 3.12 o superior. Puede ser el mismo Python con el que se creó el `.venv` de la API. Para verlo:
  ```
  py -0p
  ```
- El ejecutable de WinSW que usa la API (`C:\Servicios\api-bookings\ApiBooking.exe`). Se copiará con otro nombre.
- Puerto 8078 libre en 127.0.0.1:
  ```
  Get-NetTCPConnection -LocalPort 8078 -ErrorAction SilentlyContinue
  ```
  Si no muestra nada, el puerto está libre.

## 2. Copiar los archivos

Descomprima el paquete en `C:\Servicios\portal-booking`. Deben quedar `manage.py`, `portal\`, `monitor\`,
`requirements-lock.txt`, `PortalBooking.xml`, etc. **No** copie `.env`, `data\`, `logs\` ni `staticfiles\`
desde otro equipo.

```
cd C:\Servicios\portal-booking
```

## 3. Entorno Python propio del portal

Use la ruta completa del Python que vio en `py -0p` (por ejemplo el de la API):

```
& "C:\Users\adminaplic\AppData\Local\Programs\Python\Python314\python.exe" -m venv .venv
.venv\Scripts\python.exe -m pip install --upgrade pip
.venv\Scripts\python.exe -m pip install --require-hashes --only-binary=:all: -r requirements-lock.txt
```

Ajuste la ruta del Python si es distinta. El `.venv` del portal es independiente del de la API.

## 4. Configuración (.env)

```
Copy-Item .env.example .env
.venv\Scripts\python.exe -c "import secrets; print(secrets.token_urlsafe(64))"
notepad .env
```

- Pegue la clave generada en `PORTAL_SECRET_KEY`.
- Revise `API_DIR` (`C:\Servicios\api-bookings`) y `API_HEALTH_URL` (`http://127.0.0.1:8077/health`).
- Cambie `PORTAL_ADMIN_PATH` por una ruta no obvia, por ejemplo `adm-portal-7k2/`.

Restrinja el `.env` a administradores y SYSTEM:

```
icacls .env /inheritance:r /grant:r "*S-1-5-32-544:F" "*S-1-5-18:F"
```

## 5. Base de datos, roles, administrador y archivos estáticos

```
.venv\Scripts\python.exe manage.py migrate
.venv\Scripts\python.exe manage.py crear_roles
.venv\Scripts\python.exe manage.py createsuperuser
.venv\Scripts\python.exe manage.py collectstatic --noinput
.venv\Scripts\python.exe manage.py check --deploy
```

Con `PORTAL_HTTPS=false`, `check --deploy` muestra 4 avisos de HTTPS (W004, W008, W012, W016). Son esperados
porque el portal solo escucha en 127.0.0.1 sin TLS.

Opcional: ejecute las pruebas automáticas (unos 20 segundos).

```
.venv\Scripts\python.exe manage.py test monitor
```

## 6. Primera sincronización y prueba manual

```
.venv\Scripts\python.exe manage.py sincronizar_incidencias
.venv\Scripts\python.exe -m waitress --listen=127.0.0.1:8078 portal.wsgi:application
```

En el navegador del servidor abra `http://127.0.0.1:8078` e ingrese con el superusuario. Detenga con `Ctrl+C`.

La primera sincronización procesa todo el histórico de los logs. Las siguientes procesan solo lo nuevo.

## 7. Servicio de Windows `PortalBooking`

Se usa el mismo WinSW de la API, copiado con el nombre del servicio del portal.

```
Copy-Item C:\Servicios\api-bookings\ApiBooking.exe C:\Servicios\portal-booking\PortalBooking.exe
.\PortalBooking.exe install
Start-Service PortalBooking
Get-Service PortalBooking
Invoke-WebRequest http://127.0.0.1:8078/ingresar/ -UseBasicParsing | Select-Object StatusCode
```

Debe mostrar `Running` y `200`. El servicio arranca solo con Windows y se reinicia si falla.
Sus logs están en `logs\PortalBooking.out.log`, `logs\PortalBooking.err.log` y `logs\portal.log`.

## 8. Tarea programada de sincronización

```
powershell -NoProfile -ExecutionPolicy Bypass -File .\crear-tarea-sincronizar.ps1
```

Crea «Portal Booking - sincronizar-incidencias» (cada 5 minutos, como SYSTEM), la ejecuta una vez y muestra
el resultado (0 = correcto). Registro: `logs\sincronizar-incidencias.log`.

## 9. Usuarios

1. Entre a `http://127.0.0.1:8078/<PORTAL_ADMIN_PATH>` con el superusuario.
2. En **Usuarios** → **Agregar**: nombre y contraseña (12 caracteres o más).
3. En el usuario, en **Grupos**, asigne **Lector** u **Operador**. No marque «Es staff» ni «Superusuario».

## 10. Permisos sobre la carpeta de la API (opcional, mínimo privilegio)

El servicio y la tarea corren como SYSTEM, igual que los de la API, que ya puede leer `C:\Servicios\api-bookings`.
El código del portal abre esos archivos solo en modo lectura.

Si prefiere una cuenta de servicio dedicada para el portal:

1. Configúrela en `PortalBooking.xml` y en la tarea programada.
2. Dele lectura sobre la carpeta de la API:
   ```
   icacls C:\Servicios\api-bookings /grant "CUENTA:(OI)(CI)RX"
   ```
3. Dele control total solo sobre `C:\Servicios\portal-booking`.

## Actualizar el portal (sin afectar la API)

```
Stop-Service PortalBooking
Disable-ScheduledTask -TaskName "Portal Booking - sincronizar-incidencias"
```

1. Reemplace los archivos del código. **Conserve** `.env`, `.venv\`, `data\`, `logs\` y `PortalBooking.exe`.
2. Ejecute:

```
.venv\Scripts\python.exe -m pip install --require-hashes --only-binary=:all: -r requirements-lock.txt
.venv\Scripts\python.exe manage.py migrate
.venv\Scripts\python.exe manage.py crear_roles
.venv\Scripts\python.exe manage.py collectstatic --noinput
Enable-ScheduledTask -TaskName "Portal Booking - sincronizar-incidencias"
Start-Service PortalBooking
```

Actualizar la API **no** requiere tocar el portal. Si la API agrega mensajes de log nuevos, aparecerán como
«Otro error» hasta que se agregue la regla correspondiente.

## Respaldo

Toda la información propia del portal está en `data\portal.sqlite3`: incidencias, comentarios, historial,
usuarios y auditoría. Para respaldarla:

```
Stop-Service PortalBooking
Copy-Item data\portal.sqlite3* D:\Respaldos\portal\
Start-Service PortalBooking
```

## Problemas frecuentes

| Síntoma | Causa y solución |
|---|---|
| El servicio no arranca; `PortalBooking.err.log` dice `PORTAL_SECRET_KEY debe tener al menos 50 caracteres` | Falta la clave en `.env` (paso 4). |
| `Bad Request (400)` | Se entró con un nombre que no está en `PORTAL_ALLOWED_HOSTS`. Use `http://127.0.0.1:8078`. |
| `403` al ingresar | Cookies bloqueadas o se abrió el formulario desde otro origen. Recargue `http://127.0.0.1:8078/ingresar/`. |
| «Acceso bloqueado temporalmente» | 5 fallos del usuario o 20 fallos en total (todos ingresan desde 127.0.0.1, así que el límite por IP afecta a todos). Espere 15 minutos o desbloquee: `.venv\Scripts\python.exe manage.py desbloquear_usuario <usuario>`; para todos: `... desbloquear_usuario --todos`. |
| Tablero: API «No responde» | El servicio `ApiBooking` está detenido o no escucha en 8077 (`Get-Service ApiBooking`). |
| Tablero: tarea «atrasada» | La tarea de la API no escribió `FIN` en las últimas 2 horas. Revise el Programador de tareas. |
| No aparecen incidencias nuevas | Revise `logs\sincronizar-incidencias.log` y que `API_DIR` apunte a la carpeta correcta. |
| Página sin estilos | Falta `manage.py collectstatic --noinput`. |

## Desinstalar

```
Stop-Service PortalBooking
.\PortalBooking.exe uninstall
Unregister-ScheduledTask -TaskName "Portal Booking - sincronizar-incidencias" -Confirm:$false
```

Después borre `C:\Servicios\portal-booking`. La API no se ve afectada.
