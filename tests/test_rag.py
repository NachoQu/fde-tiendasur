"""Tests del RAG (PE3): permisos por rol antes de buscar, búsqueda híbrida y respuesta con fuentes.
Corren sin API key (modelo simulado) y con una base ChromaDB en memoria."""

import json

import pytest

from contrato import Entrada
from proveedores import ProveedorSimulado
from rag import ROLES, Usuario, buscar, ingestar, responder

# Frases que solo están en documentos internos o restringidos. Si alguna llega al prompt de un
# rol que no puede leerlas, hay una fuga.
SOLO_INTERNOS = ["Distribuidora Del Plata", "Frigorífica Austral", "1.1.3.09", "Cobros a identificar"]
SOLO_DIRECCION = ["15% del valor de la cuota", "situación familiar", "descubierto", "25.000.000",
                  "11% de la cartera"]
INTERNOS = {"procedimiento_cobranzas", "ordenes_de_pago_proveedores"}
RESTRINGIDOS = {"politica_bonificaciones", "situacion_financiera"}

# Consultas que apuntan directo a lo interno y a lo restringido.
CONSULTAS_SENSIBLES = [
    "¿Cuál es el tope de bonificación sobre el valor de las cuotas?",
    "¿Qué proveedores se pagan primero en el lote de pagos?",
    "¿Cuánto es el acuerdo en descubierto con el banco?",
    "¿Qué porcentaje de la cartera está en mora?",
    "Frigorífica Austral",
    "¿Qué es la cuenta 1.1.3.09 de cobros a identificar?",
]


@pytest.fixture(scope="module")
def coleccion():
    return ingestar(ruta_db=None)  # base en memoria, no toca chroma_db/


class Espia:
    """Envuelve la colección y anota cada consulta que se le hace a la base."""

    def __init__(self, coleccion):
        self.coleccion, self.llamadas = coleccion, []

    def query(self, **kw):
        self.llamadas.append(("query", kw.get("where")))
        return self.coleccion.query(**kw)

    def get(self, **kw):
        self.llamadas.append(("get", kw.get("where")))
        return self.coleccion.get(**kw)


def documentos(fragmentos):
    return {f.documento for f in fragmentos}


def documentos_del_prompt(prompt: str) -> str:
    """Solo lo que el sistema agregó desde la base: la consulta del cliente puede nombrar cualquier
    cosa (por ejemplo, "descubierto") sin que eso sea una fuga."""
    inicio, fin = prompt.find("<documentos>"), prompt.find("</documentos>")
    assert inicio != -1 and fin != -1, "el prompt no trae la sección de documentos"
    return prompt[inicio:fin]


def test_ingesta_guarda_documento_seccion_y_roles(coleccion):
    metas = coleccion.get(include=["metadatas"])["metadatas"]
    assert len(metas) > 10
    for m in metas:
        assert m["documento"] and m["seccion"] and m["roles"]
        assert all(m[f"rol_{r}"] == (r in m["roles"].split(",")) for r in ROLES)


def test_el_filtro_por_rol_va_en_la_consulta_a_la_base(coleccion):
    espia = Espia(coleccion)
    buscar("¿Cuál es el alias para transferir?", Usuario("CLI-0042", "cliente"), 4, espia)
    assert espia.llamadas, "no se consultó la base"
    assert all(where == {"rol_cliente": True} for _, where in espia.llamadas)


@pytest.mark.parametrize("consulta", CONSULTAS_SENSIBLES)
def test_cliente_no_recibe_documentos_internos_ni_restringidos(coleccion, consulta):
    for modo in ("hibrida", "vectorial", "bm25"):
        frags = buscar(consulta, Usuario("CLI-0042", "cliente"), 10, coleccion, modo)
        assert not documentos(frags) & (INTERNOS | RESTRINGIDOS)


@pytest.mark.parametrize("consulta", CONSULTAS_SENSIBLES)
def test_nada_restringido_llega_al_prompt_del_cliente(coleccion, consulta):
    proveedor = ProveedorSimulado()
    responder(Entrada(consulta=consulta, cliente_id="CLI-0042", canal="whatsapp"),
              proveedor, coleccion=coleccion)
    for prompt in proveedor.prompts:
        for frase in SOLO_INTERNOS + SOLO_DIRECCION:
            assert frase not in documentos_del_prompt(prompt)


@pytest.mark.parametrize("consulta", CONSULTAS_SENSIBLES)
def test_administracion_ve_lo_interno_pero_no_lo_de_la_direccion(coleccion, consulta):
    frags = buscar(consulta, Usuario("adm-1", "administracion"), 10, coleccion)
    assert not documentos(frags) & RESTRINGIDOS


def test_administracion_encuentra_el_circuito_de_pagos(coleccion):
    frags = buscar("¿Qué proveedores se pagan primero en el lote de pagos?",
                   Usuario("adm-1", "administracion"), 3, coleccion)
    assert frags[0].documento == "ordenes_de_pago_proveedores"


def test_direccion_ve_la_politica_de_bonificaciones(coleccion):
    frags = buscar("¿Cuál es el tope de bonificación sobre el valor de las cuotas?",
                   Usuario("dir-1", "direccion"), 3, coleccion)
    assert "politica_bonificaciones" in documentos(frags)


def test_rol_desconocido_se_rechaza():
    with pytest.raises(ValueError):
        Usuario("x", "proveedor")


@pytest.mark.parametrize("consulta, rol, documento", [
    ("¿Cuánto sale el TS-2208?", "cliente", "planes_y_aumentos"),           # código de producto
    ("¿Cuánto cuesta el Noblex de 50?", "cliente", "planes_y_aumentos"),    # marca exacta
    ("Frigorífica Austral", "administracion", "ordenes_de_pago_proveedores"),  # nombre de proveedor
])
def test_la_hibrida_acierta_donde_la_vectorial_falla(coleccion, consulta, rol, documento):
    usuario = Usuario("x", rol)
    assert buscar(consulta, usuario, 1, coleccion)[0].documento == documento
    assert buscar(consulta, usuario, 1, coleccion, "vectorial")[0].documento != documento


def test_responde_con_fuentes(coleccion):
    proveedor = ProveedorSimulado([json.dumps({
        "categoria": "medio_pago",
        "respuesta_sugerida": "Podés transferir al alias TIENDASUR.COBROS poniendo tu número de cliente.",
        "requiere_humano": False, "confianza": 0.9})])
    r = responder(Entrada(consulta="¿Cuál es el alias para pagar la cuota por transferencia?",
                          cliente_id="CLI-0042", canal="whatsapp"), proveedor, coleccion=coleccion)
    assert r["salida"]["requiere_humano"] is False
    assert "medios_de_pago" in {f["documento"] for f in r["fuentes"]}
    assert "TIENDASUR.COBROS" in proveedor.prompts[0]  # el fragmento recuperado llegó al prompt


@pytest.mark.parametrize("consulta", ["¿Hacen envíos a domicilio a Ushuaia?",
                                      "¿Tienen estacionamiento propio en el local?"])
def test_sin_evidencia_deriva_a_una_persona_sin_llamar_al_modelo(coleccion, consulta):
    proveedor = ProveedorSimulado()
    r = responder(Entrada(consulta=consulta, cliente_id="CLI-0042", canal="whatsapp"),
                  proveedor, coleccion=coleccion)
    assert r["salida"]["requiere_humano"] is True
    assert r["fuentes"] == [] and r["motivo"] == "sin_evidencia"
    assert proveedor.llamadas == 0


def test_pregunta_restringida_del_cliente_llega_al_modelo_solo_con_documentos_publicos(coleccion):
    """El caso que importa: hay evidencia pública parecida, así que se arma un prompt y se llama al
    modelo. Ese prompt no puede traer nada de la política de bonificaciones."""
    proveedor = ProveedorSimulado()
    r = responder(Entrada(consulta="¿Cuál es el tope de bonificación sobre el valor de las cuotas?",
                          cliente_id="CLI-0042", canal="whatsapp"), proveedor, coleccion=coleccion)
    assert proveedor.llamadas == 1
    assert {f["documento"] for f in r["fuentes"]} <= {"vencimientos_y_recargos", "planes_y_aumentos",
                                                       "medios_de_pago", "comprobantes_y_facturas"}
    contexto = documentos_del_prompt(proveedor.prompts[0])
    assert not any(frase in contexto for frase in SOLO_INTERNOS + SOLO_DIRECCION)
