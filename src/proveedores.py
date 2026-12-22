"""Proveedores de modelo. El motor solo conoce la interfaz `llamar`, así que
cambiar de Anthropic a otro proveedor (o a uno simulado) no toca el resto."""

import json
import logging
import os
from dataclasses import dataclass
from typing import Protocol

from contrato import Categoria

log = logging.getLogger("proveedores")

# USD por millón de tokens: precios publicados por OpenRouter y Anthropic (dic-2026).
# Las variantes ":free" de OpenRouter cuestan 0; para comparar se usa el precio de la versión paga.
PRECIOS = {
    "z-ai/glm-5.3": (0.077, 1.554),
    "prime-intellect/intellect-4": (0.10, 0.40),
    "nvidia/nemotron-3-ultra-550b-a55b": (0.30, 1.20),
    "nvidia/nemotron-3.5-super-vl": (0.15, 0.47),
    "google/gemma-4-31b-it": (0.20, 0.40),
    "openai/gpt-5-nano": (0.05, 0.40),
    "openai/gpt-oss-120b": (0.09, 0.36),
    "claude-opus-5-5": (4.00, 20.00),
    "claude-sonnet-5-5": (2.00, 10.00),
    "claude-haiku-5-5": (0.10, 0.50),
}

# Cadena de modelos gratis: si uno se cae o está saturado, se pasa al siguiente.
# Nemotron 3 Ultra va primero: en una prueba con las 5 consultas de medir.py respondió en 1-3 s,
# mientras GLM, Intellect y Gemma estaban saturados. Ultra y Gemma no declaran salida estructurada
# en OpenRouter; da igual, Pydantic valida siempre la respuesta.
MODELOS_GRATIS = [
    "nvidia/nemotron-3-ultra-550b-a55b:free",
    "nvidia/nemotron-3.5-super-vl:free",
    "z-ai/glm-5.3:free",
    "prime-intellect/intellect-4:free",
    "google/gemma-4-31b-it:free",
]

# Errores en los que tiene sentido probar con otro modelo. Credenciales no: la clave es la misma.
ERRORES_CON_RESPALDO = ("limite_de_uso", "sin_conexion", "rechazo", "api_")

# Esquema que se le pide al modelo. Fija tipos, enum y campos obligatorios;
# los rangos y largos los controla Pydantic después (ver contrato.Salida).
ESQUEMA_SALIDA = {
    "type": "object",
    "properties": {
        "categoria": {"type": "string", "enum": [c.value for c in Categoria]},
        "respuesta_sugerida": {"type": "string"},
        "requiere_humano": {"type": "boolean"},
        "confianza": {"type": "number"},
    },
    "required": ["categoria", "respuesta_sugerida", "requiere_humano", "confianza"],
    "additionalProperties": False,
}


@dataclass
class Respuesta:
    texto: str
    tokens_entrada: int
    tokens_salida: int
    modelo: str


class ErrorProveedor(Exception):
    """Error de la API traducido a algo que el motor sabe reportar."""

    def __init__(self, tipo: str, detalle: str):
        super().__init__(detalle)
        self.tipo = tipo
        self.detalle = detalle


class Proveedor(Protocol):
    modelo: str

    def llamar(self, sistema: str, mensajes: list[dict]) -> Respuesta: ...


class ProveedorAnthropic:
    def __init__(self, modelo: str = "claude-opus-5-5", effort: str = "low"):
        import anthropic  # import acá: los tests y el modo simulado no lo necesitan

        self._anthropic = anthropic
        self.cliente = anthropic.Anthropic(max_retries=1)
        self.modelo = modelo
        self.effort = effort

    def llamar(self, sistema: str, mensajes: list[dict]) -> Respuesta:
        a = self._anthropic
        try:
            r = self.cliente.beta.messages.create(
                model=self.modelo,
                max_tokens=4000,
                system=sistema,
                messages=mensajes,
                output_config={
                    "effort": self.effort,
                    "format": {"type": "json_schema", "schema": ESQUEMA_SALIDA},
                },
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",
            )
        except a.RateLimitError as e:
            raise ErrorProveedor("limite_de_uso", e.message) from e
        except a.AuthenticationError as e:
            raise ErrorProveedor("credenciales", "API key inválida o ausente") from e
        except a.APIConnectionError as e:  # incluye timeouts
            raise ErrorProveedor("sin_conexion", str(e)) from e
        except a.APIStatusError as e:
            raise ErrorProveedor(f"api_{e.status_code}", e.message) from e

        if r.stop_reason == "refusal":
            raise ErrorProveedor("rechazo", "el modelo declinó responder")
        texto = next((b.text for b in r.content if b.type == "text"), "")
        return Respuesta(texto, r.usage.input_tokens, r.usage.output_tokens, r.model)


class ProveedorOpenRouter:
    """Modelos de OpenAI (y otros) vía OpenRouter, con la API compatible con OpenAI."""

    def __init__(self, modelo: str = MODELOS_GRATIS[0]):
        import openai  # import acá: los tests y el modo simulado no lo necesitan

        self._openai = openai
        self.cliente = openai.OpenAI(base_url="https://openrouter.ai/api/v1",
                                     api_key=os.getenv("OPENROUTER_API_KEY") or "sin-clave",
                                     max_retries=0)  # el respaldo es pasar de modelo
        self.modelo = modelo

    def llamar(self, sistema: str, mensajes: list[dict]) -> Respuesta:
        o = self._openai
        try:
            r = self.cliente.chat.completions.create(
                model=self.modelo,
                messages=[{"role": "system", "content": sistema}, *mensajes],
                response_format={"type": "json_schema", "json_schema": {
                    "name": "salida", "strict": True, "schema": ESQUEMA_SALIDA}},
            )
        except o.RateLimitError as e:
            raise ErrorProveedor("limite_de_uso", e.message) from e
        except o.AuthenticationError as e:
            raise ErrorProveedor("credenciales", "API key inválida o ausente") from e
        except o.APIConnectionError as e:  # incluye timeouts
            raise ErrorProveedor("sin_conexion", str(e)) from e
        except o.APIStatusError as e:
            raise ErrorProveedor(f"api_{e.status_code}", e.message) from e

        if not r.choices:
            raise ErrorProveedor("api_sin_respuesta", "la API no devolvió ninguna opción")
        eleccion = r.choices[0]
        if getattr(eleccion.message, "refusal", None):
            raise ErrorProveedor("rechazo", eleccion.message.refusal)
        uso = r.usage
        return Respuesta(eleccion.message.content or "", uso.prompt_tokens if uso else 0,
                         uso.completion_tokens if uso else 0, self.modelo)  # modelo pedido: OpenRouter puede devolver un alias


class ProveedorConRespaldo:
    """Prueba los proveedores en orden y pasa al siguiente si el actual falla."""

    def __init__(self, proveedores: list):
        self.proveedores = proveedores
        self.modelo = " > ".join(p.modelo for p in proveedores)

    def llamar(self, sistema: str, mensajes: list[dict]) -> Respuesta:
        fallos = []
        for p in self.proveedores:
            try:
                return p.llamar(sistema, mensajes)
            except ErrorProveedor as e:
                if not e.tipo.startswith(ERRORES_CON_RESPALDO):
                    raise
                log.warning("%s falló (%s), pruebo el siguiente modelo", p.modelo, e.tipo)
                fallos.append(f"{p.modelo}: {e.tipo}")
        raise ErrorProveedor("todos_los_modelos_fallaron", "; ".join(fallos))


class ProveedorSimulado:
    """Devuelve respuestas fijas, en orden. Sirve para correr sin API key y en tests."""

    modelo = "simulado"

    def __init__(self, textos: list[str] | None = None, errores: list | None = None,
                 modelo: str = "simulado"):
        self.modelo = modelo
        self.textos = list(textos or [json.dumps({
            "categoria": "saldo",
            "respuesta_sugerida": "Hola, ya le pedimos a administración tu saldo actualizado y te lo mandamos hoy.",
            "requiere_humano": False,
            "confianza": 0.9,
        })])
        self.errores = list(errores or [])
        self.llamadas = 0
        self.prompts: list[str] = []  # todo lo que se le mandó al modelo, para los tests de permisos

    def llamar(self, sistema: str, mensajes: list[dict]) -> Respuesta:
        self.llamadas += 1
        self.prompts.append(sistema + "\n" + "\n".join(m["content"] for m in mensajes))
        if self.errores:
            raise self.errores.pop(0)
        texto = self.textos.pop(0) if len(self.textos) > 1 else self.textos[0]
        return Respuesta(texto, 120, 40, self.modelo)


def costo_usd(modelo: str, tokens_entrada: int, tokens_salida: int,
              referencia: bool = False) -> float:
    """Costo real. Con referencia=True, lo que costaría la versión paga del mismo modelo."""
    if modelo.endswith(":free"):
        if not referencia:
            return 0.0
        modelo = modelo.removesuffix(":free")
    entrada, salida = PRECIOS.get(modelo, (0.0, 0.0))
    return tokens_entrada / 1_000_000 * entrada + tokens_salida / 1_000_000 * salida
