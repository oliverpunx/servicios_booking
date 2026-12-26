from django import forms
from django.contrib.auth import get_user_model
from django.core.validators import RegexValidator

from .models import Incident
from .services import apisource
from .services.logreader import LEVELS

BOOKING_VALIDATOR = RegexValidator(r"^[A-Za-z0-9 _-]*$", "Solo letras, números, '-' y '_'")
BOOKING_FIELD = dict(max_length=60, required=False, validators=[BOOKING_VALIDATOR])


class LogFilterForm(forms.Form):
    archivo = forms.ChoiceField(choices=[(k, v[0]) for k, v in apisource.LOG_FILES.items()], required=False)
    rotado = forms.IntegerField(min_value=0, max_value=apisource.ROTATED_MAX, required=False)
    nivel = forms.ChoiceField(choices=[("", "Todos")] + [(lv, f"{lv} o más") for lv in LEVELS[1:]], required=False)
    texto = forms.CharField(max_length=120, required=False)
    booking = forms.CharField(**BOOKING_FIELD)
    desde = forms.DateTimeField(required=False, widget=forms.DateTimeInput(attrs={"type": "datetime-local"}),
                                input_formats=["%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M", "%Y-%m-%d"])
    hasta = forms.DateTimeField(required=False, widget=forms.DateTimeInput(attrs={"type": "datetime-local"}),
                                input_formats=["%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M", "%Y-%m-%d"])


class IncidentFilterForm(forms.Form):
    estado = forms.ChoiceField(choices=[("", "Pendientes (abiertas y en revisión)"), ("todas", "Todas")]
                               + list(Incident.Status.choices), required=False)
    proveedor = forms.CharField(max_length=40, required=False)
    tipo = forms.ChoiceField(choices=[("", "Todos")] + list(Incident.Category.choices), required=False)
    booking = forms.CharField(**BOOKING_FIELD)


class IncidentUpdateForm(forms.Form):
    status = forms.ChoiceField(label="Estado", choices=Incident.Status.choices)
    assigned_to = forms.ModelChoiceField(label="Responsable", required=False, queryset=get_user_model().objects.none(),
                                         empty_label="— Sin asignar —")
    note = forms.CharField(label="Comentario", required=False, max_length=4000,
                           widget=forms.Textarea(attrs={"rows": 3}))

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["assigned_to"].queryset = get_user_model().objects.filter(is_active=True).order_by("username")


class BookingSearchForm(forms.Form):
    booking = forms.CharField(min_length=3, max_length=60, validators=[BOOKING_VALIDATOR])
