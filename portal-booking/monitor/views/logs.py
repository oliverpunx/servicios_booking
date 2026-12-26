from django.core.paginator import Paginator
from django.shortcuts import render

from ..forms import LogFilterForm
from ..services import apisource
from ..services.logreader import level_rank, tail_entries

PAGE_SIZE = 100


def logs(request):
    form = LogFilterForm(request.GET or None)
    data = form.cleaned_data if form.is_valid() else {}
    key = data.get("archivo") or "api"
    rotated = data.get("rotado") or 0
    error = ""
    entries = []
    try:
        path = apisource.log_path(key, rotated if key == "api" else 0)
        entries = tail_entries(path)
        if not path.is_file():
            error = "El archivo todavía no existe."
    except apisource.SourceError as exc:
        error = str(exc)
    except OSError as exc:
        error = f"No se pudo leer el archivo ({type(exc).__name__})."
    level, text, booking = data.get("nivel"), (data.get("texto") or "").lower(), (data.get("booking") or "").upper()
    since, until = data.get("desde"), data.get("hasta")
    if level:
        entries = [e for e in entries if level_rank(e.level) >= level_rank(level)]
    if text:
        entries = [e for e in entries if text in e.text.lower()]
    if booking:
        entries = [e for e in entries if booking in e.text.upper()]
    if since:
        entries = [e for e in entries if e.ts >= since]
    if until:
        entries = [e for e in entries if e.ts <= until]
    page = Paginator(entries, PAGE_SIZE).get_page(request.GET.get("page"))
    query = request.GET.copy()
    query.pop("page", None)
    return render(request, "monitor/logs.html", {
        "form": form, "page": page, "error": error, "key": key, "rotations": apisource.available_rotations(),
        "query": query.urlencode(), "total": len(entries),
    })
