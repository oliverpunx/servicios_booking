"""Oculta secretos antes de mostrar o guardar texto de los logs (defensa en profundidad, A02/A09).

La API ya evita escribir secretos en sus logs; esto cubre cualquier caso que se escape.
"""
import re

_PATTERNS = [
    (re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._~+/=-]{8,}"), r"\1***"),
    (re.compile(r"\bak_[A-Za-z0-9_-]{6,}"), "ak_***"),
    (re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"), "***JWT***"),
    (re.compile(r'(?i)("?(?:password|passwd|contrase(?:ñ|n)a|api[_-]?key|token|secret|access_token)"?\s*[:=]\s*"?)'
                r'[^"\s,;}]{3,}'), r"\1***"),
]


def mask(text: str) -> str:
    if not text:
        return text
    for pattern, repl in _PATTERNS:
        text = pattern.sub(repl, text)
    return text


def mask_data(value):
    """Igual que mask, recorriendo dicts/listas (respaldos JSON)."""
    if isinstance(value, str):
        return mask(value)
    if isinstance(value, list):
        return [mask_data(v) for v in value]
    if isinstance(value, dict):
        out = {}
        for k, v in value.items():
            if isinstance(k, str) and re.search(r"(?i)(password|token|secret|api[_-]?key|authorization)", k):
                out[k] = "***"
            else:
                out[k] = mask_data(v)
        return out
    return value
