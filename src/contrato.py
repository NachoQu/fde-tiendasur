"""Contrato de datos del motor: lo que entra y lo que tiene que salir.

Sale de la Historia 1 de la PE1: un cliente consulta por mensajería y
administración necesita una respuesta clasificada, con borrador y con la
marca de si la tiene que ver una persona.
"""

from enum import Enum

from pydantic import BaseModel, ConfigDict, Field, model_validator


class Canal(str, Enum):
    whatsapp = "whatsapp"
    mail = "mail"


class Categoria(str, Enum):
    saldo = "saldo"                    # cuánto debo, qué vence
    comprobante = "comprobante"        # reenvío de facturas ya emitidas
    medio_pago = "medio_pago"          # cómo y dónde pagar
    aumento_cuota = "aumento_cuota"    # por qué subió la cuota o el arancel
    bonificacion = "bonificacion"      # pedido de descuento, beca o ayuda
    otra = "otra"                      # fuera de tema o no clasificable


# Categorías que implican una decisión: nunca las cierra el sistema solo.
CATEGORIAS_CON_DECISION = {Categoria.bonificacion, Categoria.otra}


class Entrada(BaseModel):
    model_config = ConfigDict(extra="forbid")

    consulta: str = Field(min_length=5, max_length=2000,
                          description="Mensaje del cliente, tal cual llegó")
    cliente_id: str = Field(pattern=r"^CLI-\d{4}$",
                            description="Código del cliente, ej. CLI-0042")
    canal: Canal


class Salida(BaseModel):
    model_config = ConfigDict(extra="forbid")

    categoria: Categoria
    respuesta_sugerida: str = Field(min_length=20, max_length=800)
    requiere_humano: bool
    confianza: float = Field(ge=0, le=1)

    @model_validator(mode="after")
    def decision_va_a_humano(self):
        # Riesgo de la PE1: una bonificación nunca se resuelve sin una persona.
        if self.categoria in CATEGORIAS_CON_DECISION and not self.requiere_humano:
            raise ValueError(
                f"la categoria '{self.categoria.value}' exige requiere_humano=true")
        return self
