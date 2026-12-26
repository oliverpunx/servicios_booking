"""Diagnóstico (solo lectura) del JSON de `containers` de un BL en consulta-bl.

Uso, en la carpeta de la API (C:\\Servicios\\api-bookings):
    .venv\\Scripts\\python.exe diag_containers.py BKECGYE0044924

Lee DBGW_BL_SOURCE_SLUG con la configuración del .env (igual que la API, sin parámetros), busca el booking
y muestra si `containers` es JSON válido; si no, el motivo y los caracteres alrededor del error.
No escribe nada en Oracle ni llama a GANZ ni a Blue Pacific.
"""
import asyncio
import json
import os
import sys
import unicodedata

os.environ.setdefault("LOG_FILE", "")  # no escribir en el log de la API

from app.config import get_settings  # noqa: E402
from app.dbgateway_client import dbgateway_client  # noqa: E402


def visible(text: str) -> str:
    out = []
    for ch in text:
        if ch == "\n":
            out.append("<LF>")
        elif ch == "\r":
            out.append("<CR>")
        elif ch == "\t":
            out.append("<TAB>")
        elif ord(ch) < 32 or ord(ch) == 127 or unicodedata.category(ch) in ("Cf", "Zs") and ch != " ":
            out.append(f"<U+{ord(ch):04X}>")
        else:
            out.append(ch)
    return "".join(out)


async def main(booking: str) -> None:
    s = get_settings()
    rows = await dbgateway_client.read_all(s.dbgw_bl_source_slug, params={}, max_rows=s.sync_max_bookings)
    print(f"slug={s.dbgw_bl_source_slug} filas={len(rows)}")
    found = [r for r in rows if str({k.lower(): v for k, v in r.items()}.get("booking") or "").strip().upper()
             == booking.strip().upper()]
    if not found:
        print(f"El booking {booking} no está en {s.dbgw_bl_source_slug}.")
        return
    for n, row in enumerate(found, 1):
        row_l = {k.lower(): v for k, v in row.items()}
        c = row_l.get("containers")
        print(f"\n--- fila {n} | proveedor_logistico={row_l.get('proveedor_logistico')!r} | tipo de containers: "
              f"{type(c).__name__} | largo: {len(c) if isinstance(c, str) else '-'}")
        if not isinstance(c, str):
            print("containers no es texto:", repr(c)[:300])
            continue
        try:
            json.loads(c, strict=False)
            print("JSON VÁLIDO (con saltos de línea reales permitidos).")
        except json.JSONDecodeError as e:
            a, b = max(0, e.pos - 60), min(len(c), e.pos + 60)
            print(f"JSON INVÁLIDO: {e.msg} (carácter {e.pos}, línea {e.lineno}, columna {e.colno})")
            print("Alrededor del error (>>> marca la posición):")
            print("  " + visible(c[a:e.pos]) + " >>> " + visible(c[e.pos:b]))
            print(f"  carácter en la posición: {visible(c[e.pos:e.pos + 1]) or '(fin del texto)'}"
                  f" (U+{ord(c[e.pos]):04X})" if e.pos < len(c) else "  (el texto termina antes de cerrar el JSON)")
        print("\nTexto completo (caracteres especiales marcados):")
        print(visible(c))


if __name__ == "__main__":
    if len(sys.argv) != 2:
        print("Uso: .venv\\Scripts\\python.exe diag_containers.py <BOOKING>")
        sys.exit(1)
    asyncio.run(main(sys.argv[1]))
