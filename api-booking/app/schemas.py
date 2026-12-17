from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator
from typing import Annotated

ShortText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
LongText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]

class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

class ContainerIn(StrictModel):
    cod_container: ShortText
    sellos: Annotated[str, Field(min_length=1, max_length=500)]
    num_bultos: int = Field(ge=0, le=1_000_000)
    peso_neto: float = Field(ge=0, le=100_000_000)
    peso_bruto: float = Field(ge=0, le=100_000_000)
    num_paquetes: int = Field(ge=0, le=1_000_000)
    measurement: float = Field(ge=0, le=100_000_000)
    tipo_empaque: ShortText
    marcas: Annotated[str, Field(max_length=1000)]
    descripcion_adicional: Annotated[str, Field(max_length=2000)]

class BLIn(StrictModel):
    booking: Annotated[str, Field(min_length=3, max_length=40, pattern=r"^[A-Za-z0-9_-]+$")]
    ocean_vessel: ShortText
    origin: ShortText
    destination: ShortText
    discharge_port: ShortText
    loading_port: ShortText
    dae: Annotated[str, Field(min_length=1, max_length=80)]
    document_type: ShortText
    payment_type: ShortText
    info_shipper: LongText
    info_consignee: LongText
    info_notify: Annotated[str, Field(max_length=2000)]  # vacío -> se envía " " (ver abajo)
    info_notify_extra: Annotated[str, Field(max_length=2000)]
    containers: list[ContainerIn] = Field(min_length=1, max_length=100)

    @model_validator(mode="after")
    def blank_notify(self):
        # GANZ exige info_notify con al menos 1 carácter: si viene vacío se envía un espacio en blanco.
        if not self.info_notify:
            self.info_notify = " "
        return self

class LoginRequest(StrictModel):
    # Credenciales GANZ se configuran en el servidor; no se reciben del consumidor.
    pass
