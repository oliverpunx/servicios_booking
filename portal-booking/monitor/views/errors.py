from django.shortcuts import render


def forbidden(request, exception=None):
    return render(request, "monitor/error.html", {"code": 403, "message": "No tiene permiso para ver esta página."},
                  status=403)


def not_found(request, exception=None):
    return render(request, "monitor/error.html", {"code": 404, "message": "La página o el archivo no existe."},
                  status=404)


def server_error(request):
    return render(request, "monitor/error.html", {"code": 500, "message": "Error interno. Quedó registrado en el log del portal."},
                  status=500)
