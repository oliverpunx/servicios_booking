"""Payload de actualización de Blue Pacific (POST /orders/{hbl}). Nombres exactos de la guía."""
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, field_validator

Text = Annotated[str | None, Field(default=None, max_length=4000)]


def _crlf(value: str | None) -> str | None:
    # La guía pide los saltos de línea como \r\n dentro del JSON.
    if value is None:
        return None
    return value.replace("\r\n", "\n").replace("\r", "\n").replace("\n", "\r\n")


class BPContainerIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    NumeroContenedor: Annotated[str, Field(min_length=1, max_length=20)]
    PesoBruto: Annotated[float | None, Field(default=None, ge=0, le=100_000_000)]
    PesoNeto: Annotated[float | None, Field(default=None, ge=0, le=100_000_000)]
    Bultos: Annotated[int | None, Field(default=None, ge=0, le=10_000_000)]
    TipoEmbalaje: Annotated[str | None, Field(default=None, max_length=120)]
    Sello: Annotated[str | None, Field(default=None, max_length=500)]
    Descripcion: Text
    MarcasNumeros: Text

    @field_validator("Descripcion", "MarcasNumeros")
    @classmethod
    def newlines(cls, v: str | None) -> str | None:
        return _crlf(v)


class BPUpdateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    Booking: Annotated[str, Field(min_length=3, max_length=40, pattern=r"^[A-Za-z0-9_-]+$")]
    DestinoFinal: Annotated[str | None, Field(default=None, max_length=200)]
    DescripcionPagoFlete: Annotated[str | None, Field(default=None, max_length=120)]
    DAE: Annotated[str | None, Field(default=None, max_length=80)]
    DireccionExportador: Text
    DireccionConsignatario: Text
    DireccionNotificador: Text
    NumeroFactura: Annotated[str | None, Field(default=None, max_length=120)]
    Temperatura: Annotated[float | None, Field(default=None, ge=-100, le=100)]
    ListaContenedores: Annotated[list[BPContainerIn], Field(default_factory=list, max_length=100)]

    @field_validator("DireccionExportador", "DireccionConsignatario", "DireccionNotificador")
    @classmethod
    def newlines(cls, v: str | None) -> str | None:
        return _crlf(v)

    @field_validator("DestinoFinal", "DescripcionPagoFlete", mode="before")
    @classmethod
    def blank_as_null(cls, v: object) -> object:
        # Vacío = null: Blue Pacific no reemplaza un valor existente con null.
        if isinstance(v, str):
            v = v.strip()
            return _crlf(v) if v else None
        return v
