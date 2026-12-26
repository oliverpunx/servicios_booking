"""Lectura del JSON de `containers` (consulta-bl) con un mensaje de error útil.

El mensaje dice el motivo, la posición y el último campo antes del error (p. ej. "peso_bruto"),
nunca los valores: va al log y a la respuesta de la API.
"""
import json
import re
from typing import Any

from fastapi import HTTPException

_KEY_RE = re.compile(r'"([A-Za-z_][A-Za-z0-9_]*)"\s*:')


def json_error_detail(text: str, exc: json.JSONDecodeError) -> str:
    keys = _KEY_RE.findall(text[:exc.pos])
    where = f', después del campo "{keys[-1]}"' if keys else ""
    return f"{exc.msg} (carácter {exc.pos}){where}"


def parse_containers(text: str, label: str = "containers") -> Any:
    """json.loads con strict=False (acepta saltos de línea reales dentro de los textos).
    Si no es JSON válido: HTTP 422 con el motivo, la posición y el campo, sin valores."""
    try:
        return json.loads(text, strict=False)
    except json.JSONDecodeError as exc:
        raise HTTPException(status_code=422,
                            detail=f"{label} no es un JSON válido: {json_error_detail(text, exc)}")
