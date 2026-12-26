from django.http import Http404
from django.shortcuts import render
from django.utils.safestring import mark_safe

from ..services import apisource, docs


def doc_index(request):
    return render(request, "monitor/doc_index.html", {"docs": docs.catalog()})


def doc_view(request, key: str):
    try:
        title, text = docs.load(key)
    except apisource.SourceError as exc:
        raise Http404(str(exc))
    html, toc = docs.render(text)
    # html viene de markdown-it con html=False: el contenido del archivo no puede inyectar HTML ni scripts.
    return render(request, "monitor/doc_view.html", {"title": title, "html": mark_safe(html), "toc": toc})  # noqa: S308
