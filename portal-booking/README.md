# Portal de monitoreo de la API Booking (GANZ y Blue Pacific)

Portal web en **Python + Django** para revisar los logs, errores e incidencias de la API de integración
con Transoceánica (GANZ) y Blue Pacific, y para consultar su documentación.

- Solo escucha en `http://127.0.0.1:8078` del servidor; no se publica en la red.
- Usuarios propios del portal, con roles.
- Lee la API **en modo solo lectura**: nunca escribe en su carpeta ni llama a sus endpoints de negocio.

## Aislamiento respecto de la API

El portal y la API son proyectos independientes. Actualizar uno no obliga a tocar el otro.

| | API (`C:\Servicios\api-bookings`) | Portal (`C:\Servicios\portal-booking`) |
|---|---|---|
| Código | FastAPI | Django |
| Entorno Python | su propio `.venv` | su propio `.venv` |
| Dependencias | `requirements-lock.txt` de la API | `requirements-lock.txt` del portal |
| Servicio de Windows | `ApiBooking` (puerto 8077) | `PortalBooking` (puerto 8078) |
| Configuración | `.env` de la API | `.env` del portal |
| Datos | Oracle vía DB Gateway, `data\` | `data\portal.sqlite3` (SQLite) |
| Tareas programadas | `API Booking - ...` | `Portal Booking - sincronizar-incidencias` |

El único punto de contacto es de lectura:

1. Archivos de la carpeta de la API: `logs\`, `data\ganz-bl`, `data\bluepacific`, `data\ganz`, `README.md` y `DESPLIEGUE.md`.
   La lista de archivos permitidos está fija en el código (`monitor/services/apisource.py`).
2. `GET http://127.0.0.1:8077/health`, solo para mostrar si la API responde.

Si la API cambia el formato de un mensaje de log, el portal no falla: el mensaje se clasifica como «Otro error»
hasta que se agregue una regla en `monitor/services/ingest.py`.

## Arquitectura (MVC de Django: modelo, vista, plantilla)

```
portal/                  Proyecto Django: settings.py, urls.py, wsgi.py
monitor/                 Aplicación
  models.py              Modelo: incidencias, ocurrencias, comentarios, historial, auditoría, intentos de login
  views/                 Controladores: un módulo por sección (auth, dashboard, logs, incidents, backups, docs, errors)
  templates/monitor/     Vistas (HTML). Sin JavaScript.
  forms.py               Validación de toda entrada del usuario
  services/              Lógica sin HTTP:
    apisource.py           lista blanca de archivos de la API y control de rutas
    logreader.py           lectura e interpretación de los logs (3 formatos)
    ingest.py              reglas que convierten líneas de log en incidencias
    backups.py             lectura de los respaldos JSON
    docs.py                renderizado seguro de Markdown
    masking.py             enmascarado de secretos
    status.py              estado del servicio y de las tareas programadas
  middleware.py          Cabeceras de seguridad (CSP, etc.) y exigencia de inicio de sesión
  permissions.py         Roles
  audit.py               Registro de auditoría
  management/commands/   crear_roles, sincronizar_incidencias
  tests/                 Pruebas automáticas
```

## Secciones

| Ruta | Contenido | Rol mínimo |
|---|---|---|
| `/` | Tablero: estado de la API, de cada tarea programada (según su último `FIN`), incidencias por proveedor | Lector |
| `/incidencias/` | Lista filtrable (estado, proveedor, tipo, booking) | Lector |
| `/incidencias/<n>/` | Detalle, historial, comentarios y últimas apariciones en los logs | Lector |
| `/incidencias/<n>/actualizar/` | Cambiar estado, responsable, agregar comentario | Operador |
| `/logs/` | Visor de logs: archivo, nivel, texto, booking y fechas; trazas agrupadas | Lector |
| `/respaldos/` | Respaldos JSON: qué se envió y qué se recibió por BL o booking (secretos enmascarados) | Operador |
| `/documentacion/` | README y DESPLIEGUE de la API y de este portal | Lector |
| `/<PORTAL_ADMIN_PATH>` | Administración de Django: usuarios, roles, auditoría | Superusuario |

## Cómo se generan las incidencias

`manage.py sincronizar_incidencias` se ejecuta:

- desde la tarea programada, cada 5 minutos;
- con el botón «Sincronizar incidencias ahora» del tablero.

Cada ejecución hace lo siguiente:

1. Lee **solo las líneas nuevas** de cada log, guardando la posición en bytes (`IngestState`). Detecta la rotación
   (`api-ganz.log` → `api-ganz.log.1`) y lee lo que faltaba del archivo rotado.
2. Aplica las reglas de `ingest.py`. Cada problema se agrupa por una clave (proveedor + proceso + booking + tipo);
   repeticiones del mismo problema suman `Veces` en la misma incidencia.
3. Cuando aparece el éxito correspondiente (`BL confirmado`, `Shipment insertado/actualizado`, `FIN` correcto de un
   script), la incidencia se **resuelve automáticamente** y queda constancia en el historial.
4. Si una incidencia resuelta vuelve a ocurrir, se **reabre**. Las marcadas como «Descartada» no se reabren.

Tipos: JSON inválido en consulta-bl, datos del BL inválidos, rechazo del proveedor, sin respuesta del proveedor,
error de conexión, error del DB Gateway, booking repetido, enviado pero no confirmado en Oracle, error en consulta
de booking, script que no pudo llamar a la API, otro error.

Estados: Abierta → En revisión → Resuelta / Descartada. Cada cambio queda en el historial con usuario y fecha.

## Roles

`manage.py crear_roles` crea (o corrige) los grupos:

- **Lector**: tablero, incidencias, logs y documentación.
- **Operador**: además, actualiza incidencias y ve los respaldos JSON (contienen datos de embarques).
- **Superusuario**: único con acceso a la administración de Django.

Los usuarios se crean en la administración y se agregan a un grupo.

## Seguridad (OWASP Top 10 2021)

| Riesgo | Control en el portal |
|---|---|
| A01 Control de acceso | Inicio de sesión obligatorio en todas las rutas (middleware). Permisos por rol verificados en el servidor en cada vista. Administración solo para superusuarios y en ruta configurable. Lista blanca de archivos de la API y verificación de que la ruta resuelta queda dentro de la carpeta permitida (sin `..`, sin enlaces fuera). |
| A02 Fallas criptográficas | Contraseñas con el hash de Django (PBKDF2). `SECRET_KEY` obligatoria de 50 o más caracteres, solo en `.env`. Cookies `HttpOnly` y `SameSite=Strict`; con `PORTAL_HTTPS=true`, además `Secure`, HSTS y redirección. Tokens, claves y contraseñas se enmascaran al mostrar logs y respaldos. |
| A03 Inyección | ORM de Django (consultas parametrizadas). Plantillas con escape automático. Markdown sin HTML crudo y sin enlaces `javascript:`. CSP sin scripts. Entradas validadas con formularios (booking con expresión regular, fechas, opciones cerradas). |
| A04 Diseño inseguro | Solo lectura de la API. Separación en servicios. Escucha solo en 127.0.0.1. Las acciones que cambian datos son POST con CSRF. |
| A05 Configuración | `DEBUG` falso por defecto. `ALLOWED_HOSTS` restringido. Cabeceras: CSP, `X-Frame-Options: DENY`, `nosniff`, `Referrer-Policy: same-origin`, `Permissions-Policy`, `Cross-Origin-Opener/Resource-Policy`, `Cache-Control: no-store`. Páginas de error propias, sin trazas. |
| A06 Componentes vulnerables | Versiones fijadas con hash (`requirements-lock.txt`), auditadas con `pip-audit`. |
| A07 Autenticación | Bloqueo tras 5 fallos por usuario o 20 por IP durante 15 minutos, con mensaje genérico (no revela si el usuario existe). Contraseñas de 12 o más caracteres, validadas contra contraseñas comunes. Cierre de sesión por inactividad (30 min) y solo por POST. Rotación de la sesión al ingresar. |
| A08 Integridad | Instalación con `--require-hashes`. Sin deserialización insegura (solo `json`). |
| A09 Registro y monitoreo | Auditoría en base (`AuditEvent`) y en `logs\portal.log`: ingresos, fallos, bloqueos, cambios de incidencias, vista de respaldos, sincronizaciones. Visible en la administración. |
| A10 SSRF | La única URL que consulta el servidor es `API_HEALTH_URL`, restringida a `127.0.0.1`/`localhost`. |

## Configuración

Todas las variables están documentadas en `.env.example`.

## Pruebas

```
.venv\Scripts\python.exe manage.py test monitor
```

Cubren lo siguiente:

- Inicio de sesión obligatorio, cabeceras de seguridad, bloqueo, CSRF y acceso a la administración.
- Permisos de Lector y Operador.
- Recorrido de rutas y enmascarado de secretos.
- Clasificación de logs, lectura incremental, resolución automática, reapertura y rotación.
- Markdown seguro.

## Mantenimiento

- `desbloquear_usuario <usuario>` (o `--todos`) libera un bloqueo de inicio de sesión antes de que venza; queda auditado.
- `sincronizar_incidencias` también purga intentos de login de más de 30 días y auditoría de más de 2 años.
- Para clasificar un mensaje nuevo de la API, agregue una regla en `monitor/services/ingest.py` y su prueba.
