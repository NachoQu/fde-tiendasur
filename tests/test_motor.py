import json
import sys
from pathlib import Path

import pytest
from pydantic import ValidationError

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from contrato import Entrada, Salida  # noqa: E402
from motor import motor  # noqa: E402
from proveedores import ErrorProveedor, ProveedorSimulado, costo_usd  # noqa: E402

ENTRADA = Entrada(consulta="¿Cuánto debo de este mes?", cliente_id="CLI-0042", canal="whatsapp")
VALIDA = json.dumps({"categoria": "saldo", "respuesta_sugerida": "Te confirmamos el saldo hoy mismo.",
                     "requiere_humano": False, "confianza": 0.9})
INVALIDA = json.dumps({"categoria": "saldo", "respuesta_sugerida": "ok",
                       "requiere_humano": False, "confianza": 1.7})


def test_entrada_rechaza_cliente_mal_formado():
    with pytest.raises(ValidationError):
        Entrada(consulta="hola hola", cliente_id="42", canal="whatsapp")


def test_entrada_rechaza_canal_desconocido():
    with pytest.raises(ValidationError):
        Entrada(consulta="hola hola", cliente_id="CLI-0042", canal="telegram")


def test_bonificacion_sin_humano_es_invalida():
    with pytest.raises(ValidationError, match="requiere_humano"):
        Salida(categoria="bonificacion", respuesta_sugerida="Te damos el 50% de descuento.",
               requiere_humano=False, confianza=0.8)


def test_salida_valida_trae_medicion():
    r = motor(ENTRADA, ProveedorSimulado([VALIDA]))
    assert r["salida"]["categoria"] == "saldo"
    assert r["intentos"] == 1
    assert r["tokens"] == {"entrada": 120, "salida": 40}
    assert r["latencia_ms"] >= 0


def test_reintenta_una_vez_y_se_recupera():
    p = ProveedorSimulado([INVALIDA, VALIDA])
    r = motor(ENTRADA, p)
    assert "salida" in r and r["intentos"] == 2 and p.llamadas == 2
    assert r["tokens"]["entrada"] == 240  # suma los dos intentos


def test_dos_fallos_devuelven_error_con_campos():
    p = ProveedorSimulado([INVALIDA, INVALIDA])
    r = motor(ENTRADA, p)
    assert r["error"]["tipo"] == "salida_invalida"
    assert {c["campo"] for c in r["error"]["campos"]} == {"respuesta_sugerida", "confianza"}
    assert p.llamadas == 2


def test_json_roto_tambien_se_reporta():
    r = motor(ENTRADA, ProveedorSimulado(["no es json", "tampoco"]))
    assert r["error"]["tipo"] == "salida_invalida"


def test_error_de_api_es_estructurado():
    p = ProveedorSimulado(errores=[ErrorProveedor("limite_de_uso", "429")])
    r = motor(ENTRADA, p)
    assert r["error"] == {"tipo": "limite_de_uso", "detalle": "429", "intentos": 1}


def test_costo_con_precios_publicados():
    assert costo_usd("claude-opus-5-5", 1_000_000, 1_000_000) == pytest.approx(24.0)
    assert costo_usd("modelo-desconocido", 100, 100) == 0.0
    assert costo_usd("z-ai/glm-5.3:free", 1_000_000, 0) == 0.0
    assert costo_usd("z-ai/glm-5.3:free", 1_000_000, 0, referencia=True) == pytest.approx(0.077)
