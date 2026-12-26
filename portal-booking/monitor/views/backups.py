import json

from django.contrib import messages
from django.http import Http404
from django.shortcuts import render

from ..audit import audit
from ..forms import BookingSearchForm
from ..permissions import can_view_backups, require
from ..services import apisource, backups


@require(can_view_backups)
def backup_index(request):
    folders = []
    for key, (label, _, _) in apisource.BACKUP_DIRS.items():
        try:
            files = backups.list_files(key)
        except (apisource.SourceError, OSError):
            files = []
        folders.append({"key": key, "label": label, "files": files[:60], "count": len(files)})
    return render(request, "monitor/backup_index.html", {"folders": folders, "form": BookingSearchForm()})


@require(can_view_backups)
def backup_file(request, key: str, name: str):
    try:
        data = backups.load(key, name)
    except (apisource.SourceError, ValueError, OSError) as exc:
        raise Http404(str(exc))
    audit(request, "ver_respaldo", f"{key}/{name}")
    rows = [{"index": i, **backups.item_summary(item)} for i, item in enumerate(data["items"])]
    return render(request, "monitor/backup_file.html", {
        "key": key, "label": apisource.BACKUP_DIRS[key][0], "name": name, "rows": rows,
        "execution": json.dumps(data["execution"], ensure_ascii=False, indent=2, default=str)})


@require(can_view_backups)
def backup_item(request, key: str, name: str, index: int):
    try:
        data = backups.load(key, name)
        item = data["items"][index]
    except (apisource.SourceError, ValueError, OSError, IndexError) as exc:
        raise Http404(str(exc))
    audit(request, "ver_respaldo", f"{key}/{name}#{index} booking={item.get('booking', '')}")
    calls = item.get("bluepacific_calls") if isinstance(item.get("bluepacific_calls"), list) else []
    sections = []
    for title, field in (("BL enviado", "sent_bl"), ("BL armado (no enviado)", "prepared_bl"),
                         ("Respuesta del proveedor", "provider_response"), ("Error del proveedor", "provider_error"),
                         ("Respuesta de GANZ", "ganz_response"), ("Parámetros de confirmación", "result_params"),
                         ("Resultado", "result"), ("Fila de origen (consulta-bl)", "source_row")):
        if item.get(field) not in (None, "", {}, []):
            sections.append((title, json.dumps(item[field], ensure_ascii=False, indent=2, default=str)))
    known = {"sent_bl", "prepared_bl", "provider_response", "provider_error", "ganz_response", "result_params",
             "result", "source_row", "bluepacific_calls"}
    rest = {k: v for k, v in item.items() if k not in known}
    return render(request, "monitor/backup_item.html", {
        "key": key, "name": name, "index": index, "item": backups.item_summary(item), "sections": sections,
        "calls": [json.dumps(c, ensure_ascii=False, indent=2, default=str) for c in calls],
        "rest": json.dumps(rest, ensure_ascii=False, indent=2, default=str)})


@require(can_view_backups)
def backup_search(request):
    form = BookingSearchForm(request.GET or None)
    hits = []
    if form.is_valid():
        booking = form.cleaned_data["booking"]
        hits = backups.search_booking(booking)
        audit(request, "buscar_respaldo", f"booking={booking} resultados={len(hits)}")
    elif request.GET:
        messages.error(request, "Ingrese un booking válido (letras, números, '-' y '_').")
    return render(request, "monitor/backup_search.html", {"form": form, "hits": hits})
