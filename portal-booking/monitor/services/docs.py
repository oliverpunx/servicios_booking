"""Documentación en Markdown convertida a HTML de forma segura (A03).

markdown-it con html=False: el HTML que traiga el archivo se muestra como texto, nunca se ejecuta;
los enlaces javascript:/data: se descartan (validateLink de markdown-it).
"""
import re
from pathlib import Path

from django.conf import settings
from markdown_it import MarkdownIt

from . import apisource

_md = MarkdownIt("commonmark", {"html": False, "linkify": False, "typographer": False}).enable("table")
PORTAL_DOCS = {
    "portal": ("Portal: cómo está construido y funciona", "README.md"),
    "portal-despliegue": ("Portal: instalación y despliegue", "DESPLIEGUE.md"),
}


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9áéíóúñü-]+", "-", text.lower()).strip("-")[:80] or "seccion"


def render(markdown_text: str) -> tuple[str, list[tuple[int, str, str]]]:
    """HTML y la tabla de contenidos [(nivel, ancla, título)] de los títulos ## y ###."""
    tokens = _md.parse(markdown_text)
    toc = []
    used = set()
    for i, tok in enumerate(tokens):
        if tok.type == "heading_open" and tok.tag in ("h1", "h2", "h3"):
            title = tokens[i + 1].content if i + 1 < len(tokens) else ""
            anchor = _slug(title)
            n = 2
            while anchor in used:
                anchor = f"{_slug(title)}-{n}"
                n += 1
            used.add(anchor)
            tok.attrSet("id", anchor)
            if tok.tag != "h1":
                toc.append((int(tok.tag[1]), anchor, title))
    return _md.renderer.render(tokens, _md.options, {}), toc


def catalog() -> list[tuple[str, str, bool]]:
    """[(clave, título, existe)] de los documentos disponibles."""
    items = []
    for key, (title, _) in apisource.DOC_FILES.items():
        try:
            exists = apisource.doc_path(key).is_file()
        except apisource.SourceError:
            exists = False
        items.append((key, title, exists))
    for key, (title, name) in PORTAL_DOCS.items():
        items.append((key, title, (Path(settings.BASE_DIR) / name).is_file()))
    return items


def load(key: str) -> tuple[str, str]:
    """(título, texto markdown) del documento; SourceError si no existe o no está permitido."""
    if key in PORTAL_DOCS:
        title, name = PORTAL_DOCS[key]
        path = Path(settings.BASE_DIR) / name
    else:
        path = apisource.doc_path(key)
        title = apisource.DOC_FILES[key][0]
    if not path.is_file():
        raise apisource.SourceError("El documento no existe")
    if path.stat().st_size > 2 * 1024 * 1024:
        raise apisource.SourceError("El documento es demasiado grande")
    return title, path.read_text(encoding="utf-8-sig", errors="replace")
