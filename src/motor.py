"""Motor LLM base de Tienda Sur.

Recibe una consulta de un cliente, se la pasa al modelo, valida la respuesta
contra el contrato y devuelve la salida junto con tokens, costo y latencia.

Uso:
    python src/motor.py "¿Cuánto debo de este mes?"
    python src/motor.py --simulado "¿Cuánto debo?"     # sin API key
    python src/motor.py --simular-fallas 2 "¿Cuánto debo?"  # demo del reintento y el error
"""

import argparse
import json
import logging
import os
import sys
import time

from dotenv import load_dotenv
from pydantic import ValidationError

from contrato import Canal, Entrada, Salida
from prompts import CORRECCION, SISTEMA, USUARIO
from proveedores import (MODELOS_GRATIS, ErrorProveedor, Proveedor, ProveedorAnthropic,
                         ProveedorConRespaldo, ProveedorOpenRouter, ProveedorSimulado,
                         costo_usd)

MAX_INTENTOS = 2  # el original y un reintento

log = logging.getLogger("motor")


def campos_que_fallaron(e: ValidationError) -> list[dict]:
    return [{"campo": ".".join(str(p) for p in err["loc"]) or "(json)",
             "mensaje": err["msg"]} for err in e.errors()]


def motor(entrada: Entrada, proveedor: Proveedor, sistema: str = SISTEMA,
          usuario: str = USUARIO, **extra) -> dict:
    """El RAG (PE3) usa el mismo motor con otro prompt y los fragmentos recuperados en `extra`."""
    mensajes = [{"role": "user", "content": usuario.format(**entrada.model_dump(mode="json"), **extra)}]
    tokens_entrada = tokens_salida = 0
    costo = costo_ref = 0.0
    errores: list[dict] = []
    inicio = time.perf_counter()

    def medicion() -> dict:
        return {"tokens": {"entrada": tokens_entrada, "salida": tokens_salida},
                "costo_usd": round(costo, 6),
                "costo_referencia_usd": round(costo_ref, 6),
                "latencia_ms": round((time.perf_counter() - inicio) * 1000, 1)}

    for intento in range(1, MAX_INTENTOS + 1):
        try:
            r = proveedor.llamar(sistema, mensajes)
        except ErrorProveedor as e:
            log.error("error de la API (%s): %s", e.tipo, e.detalle)
            return {"error": {"tipo": e.tipo, "detalle": e.detalle, "intentos": intento},
                    **medicion()}

        tokens_entrada += r.tokens_entrada
        tokens_salida += r.tokens_salida
        costo += costo_usd(r.modelo, r.tokens_entrada, r.tokens_salida)
        costo_ref += costo_usd(r.modelo, r.tokens_entrada, r.tokens_salida, referencia=True)

        try:
            salida = Salida.model_validate_json(r.texto)
            return {"salida": salida.model_dump(mode="json"), "intentos": intento,
                    "modelo": r.modelo, **medicion()}
        except ValidationError as e:
            errores = campos_que_fallaron(e)
            log.warning("intento %d: salida inválida en %s", intento,
                        ", ".join(f["campo"] for f in errores))
            # El reintento le muestra al modelo su respuesta y qué campos corregir.
            mensajes += [
                {"role": "assistant", "content": r.texto or "(vacío)"},
                {"role": "user", "content": CORRECCION.format(
                    errores="\n".join(f"- {f['campo']}: {f['mensaje']}" for f in errores))},
            ]

    return {"error": {"tipo": "salida_invalida", "campos": errores, "intentos": MAX_INTENTOS},
            **medicion()}


# Respuesta que no cumple el contrato: borrador muy corto y confianza fuera de rango.
SALIDA_INVALIDA = json.dumps({"categoria": "saldo", "respuesta_sugerida": "ok",
                              "requiere_humano": False, "confianza": 1.7})


def crear_proveedor(simulado: bool, fallas: int = 0) -> Proveedor:
    if fallas:
        # Demostración del manejo de errores: las primeras `fallas` respuestas son inválidas.
        valida = ProveedorSimulado().textos[0]
        return ProveedorSimulado([SALIDA_INVALIDA] * fallas + [valida])
    if simulado:
        return ProveedorSimulado()
    if os.getenv("PROVEEDOR", "openrouter") == "anthropic":
        return ProveedorAnthropic(modelo=os.getenv("MODELO") or "claude-opus-5-5",
                                  effort=os.getenv("EFFORT") or "low")
    modelos = [m.strip() for m in (os.getenv("MODELO") or "").split(",") if m.strip()]
    return ProveedorConRespaldo([ProveedorOpenRouter(m) for m in modelos or MODELOS_GRATIS])


def main() -> int:
    load_dotenv()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    p = argparse.ArgumentParser(description="Motor LLM de Tienda Sur")
    p.add_argument("consulta")
    p.add_argument("--cliente", default="CLI-0042")
    p.add_argument("--canal", default="whatsapp", choices=[c.value for c in Canal])
    p.add_argument("--simulado", action="store_true", help="no llama a la API")
    p.add_argument("--simular-fallas", type=int, choices=[1, 2], default=0,
                   help="demo sin API: 1 = falla y se recupera al reintentar, 2 = falla dos veces")
    args = p.parse_args()

    try:
        entrada = Entrada(consulta=args.consulta, cliente_id=args.cliente, canal=args.canal)
    except ValidationError as e:
        print(json.dumps({"error": {"tipo": "entrada_invalida",
                                    "campos": campos_que_fallaron(e)}},
                         ensure_ascii=False, indent=2))
        return 2

    resultado = motor(entrada, crear_proveedor(args.simulado, args.simular_fallas))
    print(json.dumps(resultado, ensure_ascii=False, indent=2))
    return 1 if "error" in resultado else 0


if __name__ == "__main__":
    sys.exit(main())
