# API segura de integración con GANZ (FastAPI)

API intermediaria para las cuatro operaciones documentadas en `Ganz bls apis - documentación.pdf`.

## Rutas

| Método | Ruta propia | Operación GANZ |
|---|---|---|
| POST | `/api/v1/auth/login` | `POST /auth` |
| GET | `/api/v1/shipments/{booking}` | `GET /shipment?booking=...` |
| POST | `/api/v1/shipments/{booking}/sync` | `GET /shipment` + escritura en Oracle vía DB Gateway |
| POST | `/api/v1/shipments/sync-pending` | Lee `booking-pendientes` (DB Gateway) y sincroniza cada booking |
| POST | `/api/v1/bl/sync-pending` | Lee `consulta-bl` (DB Gateway), envía cada BL al proveedor de su `proveedor_logistico` (GANZ o Blue Pacific) y registra los aceptados |
| POST | `/api/v1/bl` | `POST GANZ_BL_URL` |
| PUT | `/api/v1/bl` | `PUT /bl` |
| GET | `/health` | Verificación local |

Las rutas excepto `/health` requieren el header `X-API-Key`. El token de GANZ se obtiene y conserva del lado del servidor; nunca se devuelve ni se escribe en logs.

## Ejecutar localmente

Requiere Python 3.11 o superior.

1. Crear entorno e instalar dependencias:

   ```bash
   python -m venv .venv
   # Windows:
   .venv\Scripts\activate
   # Linux/macOS:
   source .venv/bin/activate
   pip install -r requirements.txt
   ```

   En **producción** instalar las versiones exactas probadas: `pip install -r requirements-lock.txt`
   (Windows + Python 3.14). Al actualizar dependencias, volver a fijar con `pip freeze > requirements-lock.txt`
   y revisar con `pip-audit`.

2. Copiar `.env.example` a `.env` y configurar `API_KEY` y la autenticación GANZ:
   - `GANZ_API_KEY`: el `access_token` obtenido de `POST /auth` (sin `Bearer `), **o**
   - `GANZ_EMAIL` y `GANZ_PASSWORD` para que la API obtenga y renueve el token sola.
   Si defines ambas, se usa `GANZ_API_KEY` y, si GANZ responde 401, se renueva con las credenciales.
   Solo con `GANZ_API_KEY`, al vencer (15 días) hay que actualizarla y reiniciar la API.
   `GANZ_LOGIN_PER_REQUEST=true` (valor por defecto): cada solicitud hace `POST /auth`, obtiene un token
   nuevo y ejecuta la operación con él; requiere `GANZ_EMAIL`/`GANZ_PASSWORD` e ignora `GANZ_API_KEY`.
   Con `false` se usa `GANZ_API_KEY` o un token en caché.
   Genera una clave fuerte, por ejemplo con `python -c "import secrets; print(secrets.token_urlsafe(48))"`.
   No subir `.env` al repositorio.

3. Ejecutar:

   ```bash
   uvicorn app.main:app --reload
   ```

4. Documentación interactiva: `http://127.0.0.1:8000/docs`.
   En `production`, la documentación OpenAPI queda deshabilitada por defecto.

## Ejemplos

### Autenticación contra GANZ

```bash
curl -X POST http://127.0.0.1:8000/api/v1/auth/login \
  -H "X-API-Key: TU_API_KEY"
```

### Consultar un BL

```bash
curl http://127.0.0.1:8000/api/v1/shipments/BKNG1234567 \
  -H "X-API-Key: TU_API_KEY"
```

### Crear o actualizar un BL

El JSON usa los campos del PDF. Ejemplo abreviado:

```json
{
  "booking": "BKN12345678",
  "ocean_vessel": "OCEAN VESSEL FIELD",
  "origin": "GUAYAQUIL",
  "destination": "MIAMI",
  "discharge_port": "GUAYAQUIL",
  "loading_port": "MIAMI",
  "dae": "012-2025-40-1234567",
  "document_type": "SEA WAYBILL",
  "payment_type": "FREIGHT COLLECT",
  "info_shipper": "SHIPPER COMPANY",
  "info_consignee": "CONSIGNEE COMPANY",
  "info_notify": "NOTIFY COMPANY",
  "info_notify_extra": "",
  "containers": [
    {
      "cod_container": "CNTR123456",
      "sellos": "XXX123456;XXXX123435",
      "num_bultos": 2,
      "peso_neto": 1,
      "peso_bruto": 2,
      "num_paquetes": 2,
      "measurement": 2,
      "tipo_empaque": "Packages",
      "marcas": "EXAMPLE",
      "descripcion_adicional": "1652 CARTONS OF FOOD"
    }
  ]
}
```

```bash
curl -X POST http://127.0.0.1:8000/api/v1/bl \
  -H "X-API-Key: TU_API_KEY" \
  -H "Content-Type: application/json" \
  --data-binary @bl.json
```

Para actualizar, usa el mismo cuerpo con `PUT /api/v1/bl`.

## Proceso: guardar shipments en Oracle (DB Gateway)

`POST /api/v1/shipments/{booking}/sync` consulta GANZ `GET /shipment` y guarda el contenido de `data`
en la tabla `AQUA_EXPORT_GET_SHIPMENTS` usando el DB Gateway (`Manual-DB-Gateway.pdf`).

```cmd
curl -X POST http://127.0.0.1:8000/api/v1/shipments/EBKG19301274/sync -H "X-API-Key: TU_API_KEY"
```

Respuesta: `{"booking", "records", "affected_rows", "gateway_request_id", "message"}`.

### Sincronizar todos los pendientes

`booking-pendientes` recibe `empresa` (valor fijo `DBGW_PENDING_EMPRESA`). `booking-pendientes` y `get-booking`
reciben `proveedor_logistico`: `TRANSOCEANICA` para GANZ
(`GANZ_PROVEEDOR_LOGISTICO`) y `BLUE PACIFIC` para Blue Pacific (`BP_PROVEEDOR_LOGISTICO`). Si otro slug
declara ese parámetro, recibe el mismo valor del proveedor que se procesa.

`POST /api/v1/shipments/sync-pending` ejecuta el proceso completo:

1. **`booking-pendientes`** (DB Gateway, lectura, sin parámetros) devuelve TODOS los bookings pendientes,
   cada fila con sus columnas (p. ej. `EMPRESA`, `BOOKING`).
2. Para **cada booking**: API GANZ `GET /shipment?booking=...`.
3. Para **cada registro** que devuelve GANZ: **`get-booking`** (`DBGW_EXISTS_SLUG`, lectura) indica si ya existe.
   - Devuelve datos → **`update-booking`** (`DBGW_UPDATE_SLUG`) actualiza.
   - No devuelve datos → **`get-shipment-export`** (`DBGW_SHIPMENTS_SLUG`) registra.
   Los parámetros de los tres slugs se llenan por nombre (sin distinguir mayúsculas): datos de GANZ, `booking`,
   `tstamp` y columnas de su fila de pendientes (p. ej. `empresa`).

- Cada resultado indica `action`: `update`, `insert` o `mixed` (si GANZ devolvió varios registros con distinto caso).
- Toda fecha que se envía a `get-shipment-export` va como `dd/mm/yyyy`: las de GANZ y también las columnas
  de `booking-pendientes` que traigan una fecha (p. ej. `fecha_creacion` `2026-11-16T00:00:00` → `16/11/2026`).
  `tstamp` y `fecha_creacion` van con hora: `dd/mm/yyyy hh24:mi` (lista `CONTEXT_DATETIME_PARAMS`).
- Al registrar un booking nuevo (`get-shipment-export`), `fecha_creacion` = fecha y hora actual de Ecuador
  (igual que `tstamp`). En `update-booking` se envía la de `booking-pendientes`.
- Lee todas las páginas antes de empezar; descarta filas idénticas repetidas (un mismo booking con
  distinta empresa se procesa una vez por fila). Máximo `SYNC_MAX_BOOKINGS` (500); si hay más, 422.
- Un booking que falla no detiene a los demás. Respuesta:
  `{"pending_slug", "write_slug", "pending_rows", "pending_columns", "total", "ok", "errors", "seconds", "results"}`.
- Si `get-shipment-export` pide un parámetro que no viene de GANZ ni de la fila de pendientes, ese booking
  queda en error indicando el nombre.
- `POST /api/v1/shipments/{booking}/sync?empresa=...` hace lo mismo para un solo booking.
- **Una sola ejecución a la vez** en todo el servidor (candado de archivo `data/locks/shipments-sync.lock`,
  compartido por todos los workers): una segunda llamada simultánea responde 409. Igual en Blue Pacific
  (`data/locks/bp-sync.lock`).
- `sync-transoceanica.ps1` llama a este endpoint y deja el resultado en `logs/sync-transoceanica.log`.
- La app del DB Gateway necesita permiso sobre `booking-pendientes`, `get-booking`, `update-booking` y `get-shipment-export`.

### Respaldo JSON de GANZ

Cada ejecución de `/sync-pending` (y de `/{booking}/sync`) con al menos una lectura correcta de GANZ deja un
archivo en `data/ganz/AAAA-MM-DD_HHMMSS.json` (hora de Ecuador), se haya grabado o no en el DB Gateway:

```json
{
  "execution": {"endpoint", "started_at", "finished_at", "pending_slug", "write_slug", "pending_rows", "total", "ok", "errors"},
  "bookings": [
    {"booking", "pending_row": {...}, "read_at", "ganz_response": {...respuesta completa de GANZ...},
     "sent_params": [{...parámetros enviados a get-shipment-export...}],
     "result": {"status": "ok", "records", "gateway_request_id"} | {"status": "error", "http_status", "detail"}}
  ]
}
```

- Solo se incluyen los bookings que GANZ devolvió correctamente; si ninguno, no se crea archivo.
- La respuesta de la API y el log de `sync-transoceanica.ps1` indican el archivo (`data_file`).
- Los archivos con más de 30 días se borran solos al crear uno nuevo.
- Contienen datos comerciales: proteger la carpeta `data/` (no se sube al repositorio).

**Configuración (`.env`)**: `DBGW_BASE_URL`, `DBGW_API_KEY` (key `ak_...` de la app en el gateway),
`DBGW_SHIPMENTS_SLUG` (consulta de escritura ya creada) y `DBGW_TIMEOUT_SECONDS`.
La app del gateway necesita permiso sobre ese slug.

**Mapeo**: cada objeto de `data` (objeto o lista) se envía como parámetros de la consulta con estos nombres:
`fecha_etd, fecha_eta, fecha_ata, fecha_atd, port_of_discharge_name, cod_discharge_port, port_of_load_name,
cod_load_port, city_of_discharge, code_city_of_discharge, agent_name, cod_agent, vessel, voyage, hbl,
cod_containers` y `tstamp` (y `booking` si la consulta lo declara). Las claves de GANZ se buscan sin distinguir
mayúsculas. Las fechas vienen de GANZ con otro nombre: `etd` → `fecha_etd`, `eta` → `fecha_eta`,
`ata` → `fecha_ata`, `atd` → `fecha_atd` (mapa `GANZ_KEYS` en `app/shipments_sync.py`).

- Antes de escribir se lee `GET /client/queries/{slug}` y solo se envían los parámetros que declara;
  si la consulta pide uno que el proceso no conoce, responde 500 sin escribir. Si no se puede leer la
  descripción, se envían los 16 campos.
- Fechas: se aceptan de GANZ en ISO 8601, `dd/mm/yyyy` y variantes con hora, y se envían siempre como
  texto `dd/mm/yyyy` (`DD/MM/YYYY` en Oracle).
- `tstamp`: fecha y hora de la sincronización (hora de Ecuador, UTC-5) como texto `dd/mm/yyyy hh24:mi`;
  igual para todos los registros de una misma llamada.
- En el slug, declarar fechas y `tstamp` como tipo `string`. Si las columnas son `DATE`, convertir en el SQL:
  `TO_DATE(:fecha_etd, 'DD/MM/YYYY')` y `TO_DATE(:tstamp, 'DD/MM/YYYY HH24:MI')`.
- `cod_containers`: si GANZ envía una lista, se guarda separada por comas.
- 1 registro → `POST /client/queries/{slug}/run`; varios → `POST /client/transactions` (todo o nada, máx. 50).
- Toda escritura lleva `Idempotency-Key` derivada del booking y los datos: un reintento no duplica.
- Sin datos en GANZ → 404 y no se escribe nada.

**SQL de referencia del slug** (MERGE para insertar o actualizar por HBL + contenedores):

```sql
MERGE INTO aqua_export_get_shipments t
USING (SELECT :hbl AS hbl, :cod_containers AS cod_containers FROM dual) s
   ON (t.hbl = s.hbl AND NVL(t.cod_containers, '-') = NVL(s.cod_containers, '-'))
WHEN MATCHED THEN UPDATE SET
  t.fecha_etd = :fecha_etd, t.fecha_eta = :fecha_eta, t.fecha_ata = :fecha_ata, t.fecha_atd = :fecha_atd,
  t.port_of_discharge_name = :port_of_discharge_name, t.cod_discharge_port = :cod_discharge_port,
  t.port_of_load_name = :port_of_load_name, t.cod_load_port = :cod_load_port,
  t.city_of_discharge = :city_of_discharge, t.code_city_of_discharge = :code_city_of_discharge,
  t.agent_name = :agent_name, t.cod_agent = :cod_agent, t.vessel = :vessel, t.voyage = :voyage
WHEN NOT MATCHED THEN INSERT
  (fecha_etd, fecha_eta, fecha_ata, fecha_atd, port_of_discharge_name, cod_discharge_port,
   port_of_load_name, cod_load_port, city_of_discharge, code_city_of_discharge, agent_name,
   cod_agent, vessel, voyage, hbl, cod_containers)
VALUES
  (:fecha_etd, :fecha_eta, :fecha_ata, :fecha_atd, :port_of_discharge_name, :cod_discharge_port,
   :port_of_load_name, :cod_load_port, :city_of_discharge, :code_city_of_discharge, :agent_name,
   :cod_agent, :vessel, :voyage, :hbl, :cod_containers)
```

**OWASP en este proceso**: key del gateway solo en servidor y nunca en logs (A04/A07); booking y slug
validados con lista blanca y sin SQL desde la app (A05); URL del gateway fija por configuración y https
obligatorio en producción (A02); TLS verificado, sin redirecciones y con timeout (A04/A10); idempotencia
y transacción todo o nada (A08); los errores del gateway solo exponen su código y `X-Request-ID`, y los
logs no registran valores de los campos (A09/A10).

## Proceso: enviar BL desde Oracle (por proveedor logístico)

`POST /api/v1/bl/sync-pending` (lo ejecuta `sync-bl.ps1`, con log en `logs/sync-bl.log`):

1. **`consulta-bl`** (`DBGW_BL_SOURCE_SLUG`, lectura, sin parámetros) devuelve TODOS los BL pendientes de
   **todos los proveedores**, una fila por BL. Sus columnas se llaman igual que los campos del BL de GANZ
   (`booking`, `ocean_vessel`, `origin`, `destination`, `discharge_port`, `loading_port`, `dae`, `document_type`,
   `payment_type`, `info_shipper`, `info_consignee`, `info_notify`, `info_notify_extra`, `containers`), más:
   - **`proveedor_logistico`** (campo clave, obligatorio): decide a qué proveedor se envía la fila;
   - `numero_factura` y `temperatura` (o `NumeroFactura` / `Temperatura`): obligatorias como columnas para Blue Pacific;
     pueden ser NULL; GANZ las ignora.

   `containers` es texto con un JSON (lista de contenedores).
2. Cada fila se envía según su `proveedor_logistico` (sin distinguir mayúsculas ni espacios de más):

   | `proveedor_logistico` | Envío |
   |---|---|
   | `GANZ_PROVEEDOR_LOGISTICO` (`TRANSOCEANICA`) | Se valida (mismo esquema que `POST /api/v1/bl`) → `POST GANZ_BL_URL` |
   | `BP_PROVEEDOR_LOGISTICO` (`BLUE PACIFIC`) | Se arma el payload de Blue Pacific (tabla abajo) → GET por booking (HBL) → `POST /orders/{hbl}`; éxito = `{"status":"OK"}` |
   | Otro valor o vacío | Error 422 (`Proveedor logístico sin integración`); no se envía ni se confirma |

3. **Solo si el proveedor lo aceptó**, se ejecuta **`confirma-bl`** (`DBGW_BL_RESULT_SLUG`, escritura, el mismo para
   todos los proveedores). Sus parámetros se llenan por nombre: `tstamp` (fecha/hora actual), columnas de la fila de
   `consulta-bl` (incluido `proveedor_logistico`) y campos simples de la respuesta del proveedor (en Blue Pacific
   también `hbl`). Si `confirma-bl` declara un parámetro que solo un proveedor entrega (p. ej. `hbl`), las filas
   del otro quedan `partial`: agréguelo como columna de `consulta-bl` o no lo declare.

**Mapeo `consulta-bl` → Blue Pacific**

Para las filas de Blue Pacific, `consulta-bl` puede traer **cualquiera de los dos formatos**, en la cabecera y en
cada contenedor: los nombres de Blue Pacific tal cual (`NumeroContenedor`, `PesoBruto`, `DireccionExportador`,
`NumeroFactura`, `ListaContenedores`…) o los de GANZ de la tabla (`cod_container`, `peso_bruto`, `info_shipper`…).
Si vienen ambos, gana el de Blue Pacific cuando tiene valor. Sin distinguir mayúsculas.

| Blue Pacific | `consulta-bl` | | Contenedor Blue Pacific | `containers` |
|---|---|---|---|---|
| `Booking` | `booking` | | `NumeroContenedor` | `cod_container` |
| `DestinoFinal` | `destination` | | `PesoBruto` | `peso_bruto` |
| `DescripcionPagoFlete` | `payment_type` | | `PesoNeto` | `peso_neto` |
| `DAE` | `dae` | | `Bultos` | `num_bultos` |
| `DireccionExportador` | `info_shipper` | | `TipoEmbalaje` | `tipo_empaque` |
| `DireccionConsignatario` | `info_consignee` | | `Sello` | `sellos` |
| `DireccionNotificador` | `info_notify` (no se envía `info_notify_extra`) | | `Descripcion` | `descripcion_adicional` |
| `NumeroFactura` | `numero_factura` | | `MarcasNumeros` | `marcas` |
| `Temperatura` | `temperatura` (número, coma decimal aceptada) | |  |  |

Las demás columnas (`ocean_vessel`, puertos, `document_type`, `num_paquetes`, `measurement`…) no se envían a
Blue Pacific. `DestinoFinal` y `DescripcionPagoFlete` vacíos se envían como `null` (no reemplazan el valor existente).
Para Blue Pacific, si en el JSON de `containers` vienen `num_paquetes` o `measurement` sin valor (`"num_paquetes": ,`),
se toman como `null` y se ignoran; cualquier otro error del JSON se rechaza, y GANZ exige siempre JSON válido.
`NumeroContenedor` se envía sin espacios al inicio ni al final. Los saltos de línea se envían como `\r\n`. Cada POST a Blue Pacific envía un correo con el
BL draft: `confirma-bl` debe sacar la fila de `consulta-bl` para no reenviarlo.

**Agregar otro proveedor:** una función de envío en `app/bl_sync.py` (como `_send_bluepacific`), su entrada en
`_providers()` y su variable `<PROVEEDOR>_PROVEEDOR_LOGISTICO`.

- `info_notify` vacío o NULL se envía como un espacio en blanco (GANZ exige al menos 1 carácter); también en
  `POST /api/v1/bl`. `info_notify_extra` NULL se envía vacío.
- En `containers`, los números pueden venir como texto y con coma decimal (`1234,50`); no vacíos ni con
  separador de miles.
- `containers` acepta saltos de línea reales (`CHR(10)` de Oracle) dentro de los textos (p. ej. la descripción);
  cualquier otro error de formato del JSON se rechaza (GANZ y Blue Pacific).
- Si `containers` no es JSON válido, el log (`sync-bl.log` y `api-ganz.log`) indica el motivo, la posición y el campo
  donde falla, sin valores; p. ej. `... (carácter 141), después del campo "peso_bruto"` (típico: decimal con coma,
  `26560,1`, por la configuración regional de Oracle; en JSON va con punto). La fila completa queda en el respaldo
  `data/ganz-bl` como `not_sent`, también para GANZ.
- Sin `DBGW_BL_RESULT_SLUG` el endpoint responde 503 y no crea nada (evita BL duplicados en GANZ).
- **BL ya existente:** GANZ responde con error en `POST /bl` si ya existe un BL para ese booking. Si ese error
  coincide con `GANZ_BL_EXISTS_STATUS` (código HTTP) y/o `GANZ_BL_EXISTS_TEXT` (texto o código de error, sin
  distinguir mayúsculas), no se trata como error: se ejecuta `confirma-bl` y el BL queda como `exists`
  ("YA EXISTE" en el log). Con ambas variables vacías la detección está desactivada.
- **Una sola ejecución a la vez:** candado de archivo `data/locks/bl-sync.lock` compartido por todos los workers;
  una segunda llamada simultánea responde 409.
- **Un booking, una fila:** si `consulta-bl` devuelve varias filas **distintas** para el mismo booking y proveedor
  (sin distinguir mayúsculas ni espacios), **ninguna se envía ni se confirma**: quedan en error 409 indicando qué
  columnas difieren, y en el respaldo como `not_sent`. Las filas idénticas se unifican y se envían una vez. Se corrige
  en el SQL de `consulta-bl` (una fila por booking).
- Estados por BL: `ok`; `exists` (solo GANZ); `skipped` (proveedor en `PROVEEDORES_DESHABILITADOS`: queda pendiente); `error` (no se envió: datos inválidos, proveedor sin integración o el
  proveedor lo rechazó); `partial` (el proveedor lo aceptó pero NO se registró en Oracle: revisar a mano antes de
  la siguiente ejecución). Cada resultado indica `proveedor` (y `hbl` en Blue Pacific); el resumen trae `by_provider`.
- Respaldo JSON por ejecución en `data/ganz-bl/` (todos los proveedores), un registro por BL con `proveedor`, fila de
  origen (`source_row`), BL enviado (`sent_bl`) o solo armado (`prepared_bl`), respuesta o error del proveedor,
  parámetros de `confirma-bl` y resultado. `action`: `created`, `exists`, `rejected` (el proveedor respondió con
  error), `no_response` (timeout o caída de conexión en el envío: **pudo haberlo recibido**, revisar antes de
  reintentar) o `not_sent` (no llegó a enviarse: datos inválidos, sin HBL, etc.).
- **Blue Pacific: registro exacto de cada llamada** en `bluepacific_calls` (el GET por booking y el POST del BL):
  `method`, `url`, `request_headers` (el token como `Bearer ***`, nunca el real), `request_body_raw` (el texto JSON
  **exacto** que salió), `status`, `response_headers`, `response_body_raw` (la respuesta **exacta**, hasta 200.000
  caracteres), sus versiones interpretadas (`request_body`, `response_body`), `duration_ms` y `at`. Si no hubo
  respuesta, `error` (`timeout` o `conexión`). Retención 30 días.
- Con `ENVIRONMENT=development`, `sync-bl.log` muestra también el código y mensaje de error del proveedor
  (`| GANZ: GZ2002: ...` o `| Blue Pacific: ...`); en `production` no.
- La app del DB Gateway necesita permiso sobre `consulta-bl` y `confirma-bl`.
- `GANZ_PROVEEDOR_LOGISTICO` y `BP_PROVEEDOR_LOGISTICO` deben ser distintos (si no, la API no arranca).

## Scripts por proveedor

Consulta de bookings: un script por proveedor. Envío de BL: un solo script para todos (`consulta-bl` decide el
proveedor por fila). Cada script tiene un log del mismo nombre en `logs/`.

| Script | Log | Endpoint |
|---|---|---|
| `sync-transoceanica.ps1` | `sync-transoceanica.log` | `POST /api/v1/shipments/sync-pending` (consulta GANZ) |
| `sync-bluepacific.ps1` | `sync-bluepacific.log` | `POST /api/v1/bluepacific/sync-pending` (consulta Blue Pacific) |
| `sync-bl.ps1` | `sync-bl.log` | `POST /api/v1/bl/sync-pending` (BL de todos los proveedores, según `proveedor_logistico`) |

## Integración Blue Pacific (logihub)

Guía: `api-pacific-documentacion.pdf`. Misma arquitectura y controles que GANZ: `X-API-Key`, token del proveedor
solo en el `.env` (`BP_TOKEN`, nunca en logs ni respuestas), TLS verificado sin redirecciones, timeout,
identificadores validados antes de ir en la URL, errores del proveedor resumidos (su mensaje solo fuera de
`production`), idempotencia en el DB Gateway, respaldo JSON y log propio.

| Método | Ruta | Qué hace |
|---|---|---|
| GET | `/api/v1/bluepacific/orders/{booking}` | Consulta un booking en Blue Pacific (solo lectura) |
| POST | `/api/v1/bluepacific/{booking}/sync` | Consulta un booking y lo actualiza (`update-booking`) o registra (`get-shipment`) |
| POST | `/api/v1/bluepacific/sync-pending` (`sync-bluepacific.ps1`) | `booking-pendientes` → GET por booking → `get-booking` → `update-booking` o `get-shipment` |

**Consulta y guardado.** Mismo flujo que GANZ, con `proveedor_logistico = BLUE PACIFIC`
(`BP_PROVEEDOR_LOGISTICO`):
1. `booking-pendientes` (`DBGW_PENDING_SLUG`) con `proveedor_logistico` → bookings de Blue Pacific.
2. GET de Blue Pacific por booking (404 = sin embarque activo: error, no se guarda).
3. `get-booking` (`DBGW_EXISTS_SLUG`) con `proveedor_logistico`: si devuelve datos → `update-booking`
   (`DBGW_UPDATE_SLUG`); si no → `get-shipment` (`DBGW_SHIPMENTS_SLUG`, el mismo registro de GANZ) con
   `fecha_creacion` = fecha y hora actual.
Los campos del GET de Blue Pacific se llaman igual que los de GANZ (`etd`, `eta`, ..., `hbl`, `cod_containers`), así
que los tres slugs se llenan con la misma lógica que en GANZ (`fecha_etd` ← `etd`, ...), más `booking`, `tstamp`,
`proveedor_logistico` y columnas de la fila de pendientes.

**Envío del BL.** Lo hace el proceso de BL (`consulta-bl` → `sync-bl.ps1`) para las filas con
`proveedor_logistico = BLUE PACIFIC`; ver "Proceso: enviar BL desde Oracle". El HBL se obtiene con el GET por booking;
si viene vacío no se envía (error 409).
- Respaldos: `data/bluepacific/` (GET y guardado) y `data/ganz-bl/` (envío de BL, todos los proveedores).

**Configuración (`.env`)**: `BP_BASE_URL` (solo esquema y servidor; https obligatorio en producción), `BP_TOKEN`,
`BP_TIMEOUT_SECONDS`, `BP_PROVEEDOR_LOGISTICO` (`BLUE PACIFIC`). La app del DB Gateway usa los mismos slugs que
GANZ (no hay slugs propios de Blue Pacific).

## Deshabilitar un proveedor temporalmente

`PROVEEDORES_DESHABILITADOS` en el `.env`: valores de `proveedor_logistico` separados por comas (p. ej.
`BLUE PACIFIC` o `TRANSOCEANICA,BLUE PACIFIC`); vacío = todos activos. Sin distinguir mayúsculas ni espacios de más.
Se aplica al reiniciar la API (`Restart-Service ApiBooking`); al arrancar, el log muestra un WARNING con los
proveedores deshabilitados. Si un valor no es un proveedor conocido, la API **no arranca** (evita creer apagado un
proveedor que sigue activo por un error de escritura).

| Dónde | Con el proveedor deshabilitado |
|---|---|
| Clientes HTTP (`ganz_client`, `bluepacific_client`) | Bloquean toda llamada saliente, también el login de GANZ (red de seguridad para cualquier ruta) |
| `sync-transoceanica.ps1` / `sync-bluepacific.ps1` | La API responde `disabled: true` sin leer pendientes; el log dice `DESHABILITADO` y el script termina con 0 |
| `sync-bl.ps1` | Las filas de ese proveedor quedan `skipped` (`OMITIDO` en el log): no se envían ni se confirman y siguen pendientes en `consulta-bl`; los demás proveedores se procesan normal |
| Endpoints manuales (`/shipments/...`, `/bl`, `/bluepacific/...`, `/auth/login`) | 503 `Proveedor deshabilitado` |

El DB Gateway no es un proveedor: no se deshabilita con esta variable.

## Log en archivo

La API escribe su log en consola y, además, en `LOG_FILE` (por defecto `logs/api-ganz.log`, relativo a la
carpeta del proyecto), sin importar cómo se ejecute (consola, NSSM, systemd o Docker).

- Rota al llegar a `LOG_MAX_BYTES` (10 MB) y conserva `LOG_BACKUP_COUNT` archivos (`api-ganz.log.1` … `.10`).
- Usa `concurrent-log-handler`: varios workers de uvicorn escriben y rotan el mismo archivo sin conflictos,
  también en Windows. El archivo `.__api-ganz.lock` de la carpeta es el candado; no borrarlo con el servicio arriba.
- Incluye arranque/parada, cada solicitud (método, ruta, código), sincronizaciones y errores con su referencia.
  Nunca credenciales, tokens ni valores de los campos.
- `LOG_FILE=` vacío desactiva el archivo. Si no se puede escribir, la API sigue funcionando solo con consola.

## Certificados TLS

Las conexiones HTTPS a GANZ, Blue Pacific y el DB Gateway validan el certificado con el **almacén de certificados
del sistema operativo** (en Windows, el mismo que el navegador) mediante `truststore` (`app/tls.py`), no con el
paquete certifi de Python. Así funcionan servidores que no envían el certificado intermedio (por ejemplo
`ganz-back.transoceanica.com.ec`) o redes con una CA corporativa instalada en el servidor. La verificación del
certificado y del nombre de host sigue siempre activa (TLS 1.2 o superior); nunca se desactiva.

Si aparece `CERTIFICATE_VERIFY_FAILED`, la CA o el intermedio no están en el almacén del servidor: instálelos ahí
(certlm.msc → Entidades de certificación raíz/intermedias de confianza) y reinicie la API.

## Controles de seguridad incluidos

- `ENVIRONMENT` solo admite `development` o `production` (sin distinguir mayúsculas); otro valor impide arrancar.
- Respuestas JSON con `charset=utf-8` (PowerShell 5.1 muestra bien las tildes en los logs de los scripts).
- `API_KEY` de al menos 32 caracteres, sin espacios ni el valor de ejemplo; si no cumple, la API no arranca.
- Los errores de configuración al arrancar no muestran los valores del `.env` (`hide_input_in_errors`).
- Errores del DB Gateway: en `production` solo se muestran código y referencia; fuera de `production`
  también su mensaje y detalles (recortados), por ejemplo el parámetro que falta en un `MISSING_PARAM`.
- `X-Request-ID`: solo se acepta `[A-Za-z0-9._-]{1,80}`; cualquier otro valor se reemplaza por uno generado.

- **A01 Control de acceso:** clave de API requerida en las rutas de negocio; comparación en tiempo constante.
- **A02 Configuración insegura:** documentación desactivada en producción; hosts permitidos; CORS cerrado salvo configuración explícita; cabeceras de seguridad.
- **A03 Cadena de suministro:** dependencias declaradas y acotadas por versión mayor; para producción añadir escaneo de dependencias y lockfile en CI.
- **A04 Fallas criptográficas:** HTTPS verificado al conectar con GANZ; secretos por variables de entorno; no registrar ni exponer tokens.
- **A05 Inyección:** validación estricta con Pydantic, límites de tamaño y booking restringido a caracteres permitidos.
- **A06 Diseño inseguro:** separación de la API propia y el proveedor; esquema de entrada explícito; límites en contenedores y cantidades.
- **A07 Fallas de autenticación:** `X-API-Key` para clientes; credenciales GANZ solo en servidor; renovación del token y reintento ante 401.
- **A08 Integridad:** validación del JSON y rechazo de campos inesperados (`extra="forbid"`).
- **A09 Registro y alertas:** logs operativos sin credenciales ni token; request ID. En producción enviar logs a un sistema central y configurar alertas.
- **A10 Manejo de excepciones:** timeout, errores del proveedor normalizados, errores internos sin detalles sensibles.

Referencia: [OWASP Top 10:2025](https://top10.owasp.org/2025/).

## Antes de producción

1. Poner la API detrás de HTTPS (reverse proxy / balanceador).
2. Guardar secretos en un gestor de secretos, no en archivos desplegados.
3. Añadir rate limiting por cliente en el gateway o con una solución distribuida; no confiar solo en límites en memoria.
4. Configurar autenticación/rotación de claves, autorización por rol y auditoría de creación/actualización de BL.
5. Añadir pruebas automatizadas y análisis SAST/SCA; instalar desde `requirements-lock.txt` y revisar con `pip-audit`.
6. Confirmar con GANZ las reglas exactas de campos, respuestas y códigos de error: el PDF no define todos los formatos ni códigos.
7. La caché de token vive en memoria por proceso. Con varios workers cada proceso obtiene su propio token; si GANZ invalida tokens o se requiere despliegue distribuido, implementar caché compartida.

**Nota:** este proyecto es una base segura de integración, no una certificación OWASP ni una garantía de que todos los riesgos estén eliminados. Debe probarse en un entorno de pruebas de GANZ antes de producción.
