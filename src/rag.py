"""RAG de Tienda Sur (PE3): ingesta, búsqueda híbrida con permisos por rol y respuesta con fuentes.

Uso:
    python src/rag.py ingestar [--config chico|grande]
    python src/rag.py buscar "consulta" [--rol cliente|administracion|direccion] [--solo-vectorial]
    python src/rag.py responder "consulta" [--cliente CLI-0042] [--simulado]

Regla de oro: el filtro por rol va DENTRO de la consulta a la base (ChromaDB `where`), tanto para la
búsqueda vectorial como para el corpus de BM25. Lo que un rol no puede leer nunca se recupera, así que
tampoco puede llegar al prompt.
"""

import argparse
import json
import logging
import re
import sys
import unicodedata
from dataclasses import asdict, dataclass
from pathlib import Path

import chromadb
from dotenv import load_dotenv
from rank_bm25 import BM25Okapi

from contrato import Canal, Entrada, Salida
from motor import crear_proveedor, motor
from prompts import FRAGMENTO, SISTEMA_RAG, USUARIO_RAG

log = logging.getLogger("rag")

RAIZ = Path(__file__).resolve().parent.parent
CARPETA_DOCUMENTOS = RAIZ / "documentos"
RUTA_DB = RAIZ / "chroma_db"

ROLES = ("cliente", "administracion", "direccion")

# Dos configuraciones de fragmentado para comparar:
# (tamaño máximo en caracteres, solapamiento en caracteres, ¿corta en cada sección?)
CONFIGS = {"chico": (300, 60, True), "grande": (600, 120, False)}
CONFIG_POR_DEFECTO = "grande"

K_POR_DEFECTO = 4
RRF_K = 60                 # constante de Reciprocal Rank Fusion
CANDIDATOS = 10            # cuántos trae cada buscador antes de fusionar
# Evidencia suficiente: el mejor fragmento se parece lo bastante (distancia coseno) o comparte
# términos poco comunes con la consulta (BM25). Calibrado con las preguntas de prueba.
UMBRAL_DISTANCIA = 0.42
UMBRAL_BM25 = 3.0

STOPWORDS = set("""a al algo algun alguna como con cual cuales cuando cuanto de del donde el ella
ellos en entre es esta este esto hay la las le les lo los me mi mis mas muy no nos o para pero por
que quien se si sin sobre su sus te tiene tienen tu un una uno unos y ya yo puedo puede pueden
hola quiero quisiera saber tengo""".split())


@dataclass
class Usuario:
    id: str
    rol: str

    def __post_init__(self):
        if self.rol not in ROLES:
            raise ValueError(f"rol desconocido: {self.rol}")


@dataclass
class Fragmento:
    documento: str
    fragmento_id: str
    seccion: str
    texto: str
    puntaje: float
    distancia: float | None = None   # búsqueda vectorial (coseno, menor es mejor)
    bm25: float | None = None        # búsqueda por palabras clave


# ---------- ingesta ----------

def leer_documento(ruta: Path) -> tuple[dict, str]:
    """Separa el encabezado (titulo, roles) del cuerpo en markdown."""
    crudo = ruta.read_text(encoding="utf-8")
    m = re.match(r"^---\n(.*?)\n---\n(.*)$", crudo, re.S)
    if not m:
        raise ValueError(f"{ruta.name}: falta el encabezado con titulo y roles")
    meta = dict(linea.split(":", 1) for linea in m.group(1).splitlines() if ":" in linea)
    meta = {k.strip(): v.strip() for k, v in meta.items()}
    roles = [r.strip() for r in meta.get("roles", "").split(",") if r.strip()]
    desconocidos = set(roles) - set(ROLES)
    if not roles or desconocidos:
        raise ValueError(f"{ruta.name}: roles inválidos {roles}")
    return {"titulo": meta.get("titulo", ruta.stem), "roles": roles}, m.group(2)


def limpiar(texto: str) -> str:
    texto = re.sub(r"[*_`]", "", texto)            # marcas de formato
    texto = re.sub(r"^\s*-\s+", "• ", texto, flags=re.M)
    texto = re.sub(r"[ \t]+", " ", texto)
    return re.sub(r"\n{2,}", "\n", texto).strip()


def secciones(cuerpo: str) -> list[tuple[str, str]]:
    """Corta el documento por títulos '## '. Cada sección es una unidad de sentido."""
    partes = re.split(r"^## +(.+)$", cuerpo, flags=re.M)
    resultado = []
    for i in range(1, len(partes), 2):
        texto = limpiar(partes[i + 1])
        if texto:
            resultado.append((partes[i].strip(), texto))
    return resultado


def oraciones(texto: str) -> list[str]:
    return [o.strip() for o in re.split(r"(?<=[.:;])\s+|\n", texto) if o.strip()]


def fragmentar(unidades: list[tuple[str, str]], tamano: int,
               solapamiento: int) -> list[tuple[str, str]]:
    """Recibe (sección, oración) en orden y junta oraciones hasta `tamano` caracteres sin cortar
    ninguna. El fragmento siguiente arranca repitiendo las últimas oraciones hasta `solapamiento`
    caracteres. Devuelve (secciones que abarca, texto)."""
    def cerrar(partes):
        secs = list(dict.fromkeys(s for s, _ in partes))
        return " / ".join(secs), " ".join(o for _, o in partes)

    fragmentos, actual = [], []
    for unidad in unidades:
        if actual and len(" ".join(o for _, o in actual + [unidad])) > tamano:
            fragmentos.append(cerrar(actual))
            arrastre = []
            for u in reversed(actual):
                if len(" ".join(o for _, o in [u] + arrastre)) > solapamiento:
                    break
                arrastre.insert(0, u)
            actual = arrastre
        actual.append(unidad)
    if actual:
        fragmentos.append(cerrar(actual))
    return fragmentos


def _cliente_db(ruta_db: Path | None):
    return chromadb.PersistentClient(path=str(ruta_db)) if ruta_db else chromadb.EphemeralClient()


def ingestar(carpeta: Path = CARPETA_DOCUMENTOS, config: str = CONFIG_POR_DEFECTO,
             ruta_db: Path | None = RUTA_DB):
    """Lee los documentos, los limpia, los fragmenta y los guarda en ChromaDB con metadatos.
    Devuelve la colección. Rehace la colección de cero en cada corrida (es idempotente)."""
    tamano, solapamiento, por_seccion = CONFIGS[config]
    cliente = _cliente_db(ruta_db)
    nombre = f"tiendasur-{config}"
    if nombre in [c.name for c in cliente.list_collections()]:
        cliente.delete_collection(nombre)
    coleccion = cliente.create_collection(
        nombre, metadata={"hnsw:space": "cosine", "tamano": tamano, "solapamiento": solapamiento})

    ids, textos, metadatos = [], [], []
    for ruta in sorted(Path(carpeta).glob("*.md")):
        meta, cuerpo = leer_documento(ruta)
        unidades = [[(sec, o) for o in oraciones(texto)] for sec, texto in secciones(cuerpo)]
        # chico: cada sección se fragmenta por separado; grande: el documento entero de corrido.
        grupos = unidades if por_seccion else [sum(unidades, [])]
        n = 0
        for grupo in grupos:
            for seccion, parte in fragmentar(grupo, tamano, solapamiento):
                n += 1
                ids.append(f"{ruta.stem}#{n:02d}")
                # El texto indexado lleva el título y la sección: el fragmento se entiende solo.
                textos.append(f"{meta['titulo']}. {seccion}. {parte}")
                metadatos.append({
                    "documento": ruta.stem,
                    "titulo": meta["titulo"],
                    "seccion": seccion,
                    "roles": ",".join(meta["roles"]),
                    # Chroma no filtra por listas: un booleano por rol permite where={"rol_x": True}.
                    **{f"rol_{r}": r in meta["roles"] for r in ROLES},
                })
        log.info("%s: %d fragmentos, roles=%s", ruta.stem, n, ",".join(meta["roles"]))
    coleccion.add(ids=ids, documents=textos, metadatas=metadatos)
    return coleccion


def abrir(config: str = CONFIG_POR_DEFECTO, ruta_db: Path = RUTA_DB):
    return _cliente_db(ruta_db).get_collection(f"tiendasur-{config}")


# ---------- búsqueda ----------

def filtro_rol(usuario: Usuario) -> dict:
    return {f"rol_{usuario.rol}": True}


def tokenizar(texto: str) -> list[str]:
    """Minúsculas y sin tildes; conserva códigos como ts-4471 o plan-c12 enteros."""
    texto = unicodedata.normalize("NFKD", texto.lower())
    texto = "".join(c for c in texto if not unicodedata.combining(c))
    return [t for t in re.findall(r"[a-z0-9]+(?:[-.][a-z0-9]+)*", texto) if t not in STOPWORDS]


def _a_fragmento(fid: str, texto: str, meta: dict, puntaje: float, **extra) -> Fragmento:
    return Fragmento(documento=meta["documento"], fragmento_id=fid, seccion=meta["seccion"],
                     texto=texto, puntaje=round(puntaje, 4), **extra)


def buscar_vectorial(coleccion, consulta: str, usuario: Usuario, n: int) -> list[Fragmento]:
    where = filtro_rol(usuario)
    permitidos = len(coleccion.get(where=where, include=[])["ids"])
    if not permitidos:
        return []
    r = coleccion.query(query_texts=[consulta], n_results=min(n, permitidos), where=where)
    return [_a_fragmento(fid, txt, meta, 1 - dist, distancia=round(dist, 4))
            for fid, txt, meta, dist in zip(r["ids"][0], r["documents"][0], r["metadatas"][0],
                                             r["distances"][0])]


def buscar_bm25(coleccion, consulta: str, usuario: Usuario, n: int) -> list[Fragmento]:
    # El corpus de BM25 se arma SOLO con lo que el rol puede leer: el filtro va antes de buscar.
    datos = coleccion.get(where=filtro_rol(usuario), include=["documents", "metadatas"])
    if not datos["ids"]:
        return []
    bm25 = BM25Okapi([tokenizar(t) for t in datos["documents"]])
    puntajes = bm25.get_scores(tokenizar(consulta))
    orden = sorted(range(len(puntajes)), key=lambda i: -puntajes[i])[:n]
    return [_a_fragmento(datos["ids"][i], datos["documents"][i], datos["metadatas"][i],
                         puntajes[i], bm25=round(float(puntajes[i]), 3))
            for i in orden if puntajes[i] > 0]


def buscar(consulta: str, usuario: Usuario, k: int = K_POR_DEFECTO, coleccion=None,
           modo: str = "hibrida") -> list[Fragmento]:
    """Devuelve hasta k fragmentos que el usuario puede leer. modo: hibrida | vectorial | bm25."""
    coleccion = coleccion or abrir()
    vectorial = buscar_vectorial(coleccion, consulta, usuario, CANDIDATOS) if modo != "bm25" else []
    palabras = buscar_bm25(coleccion, consulta, usuario, CANDIDATOS) if modo != "vectorial" else []
    if modo == "vectorial":
        return vectorial[:k]
    if modo == "bm25":
        return palabras[:k]

    # Reciprocal Rank Fusion: suma 1/(60 + posición) de cada ranking. No mezcla puntajes de
    # escalas distintas (distancia coseno contra BM25), solo posiciones.
    fusion: dict[str, Fragmento] = {}
    for ranking in (vectorial, palabras):
        for pos, f in enumerate(ranking, 1):
            previo = fusion.get(f.fragmento_id)
            if previo is None:
                previo = fusion[f.fragmento_id] = Fragmento(**{**asdict(f), "puntaje": 0.0})
            previo.puntaje += 1 / (RRF_K + pos)
            previo.distancia = previo.distancia if f.distancia is None else f.distancia
            previo.bm25 = previo.bm25 if f.bm25 is None else f.bm25
    resultado = sorted(fusion.values(), key=lambda f: -f.puntaje)[:k]
    for f in resultado:
        f.puntaje = round(f.puntaje, 4)
    return resultado


def codigos(texto: str) -> set[str]:
    """Términos con números (TS-4471, PLAN-C12, CLI-0042): si coinciden, coinciden exactos."""
    return {t for t in tokenizar(texto) if any(c.isdigit() for c in t) and len(t) >= 4}


def hay_evidencia(fragmentos: list[Fragmento], consulta: str = "") -> bool:
    """Hay evidencia si el mejor fragmento se parece lo bastante a la consulta, si comparte con ella
    términos poco comunes (BM25) o si contiene tal cual un código que la consulta nombra."""
    if not fragmentos:
        return False
    distancias = [f.distancia for f in fragmentos if f.distancia is not None]
    bm25 = [f.bm25 for f in fragmentos if f.bm25 is not None]
    buscados = codigos(consulta)
    return bool((distancias and min(distancias) <= UMBRAL_DISTANCIA)
                or (bm25 and max(bm25) >= UMBRAL_BM25)
                or (buscados and any(buscados & set(tokenizar(f.texto)) for f in fragmentos)))


# ---------- respuesta ----------

SIN_EVIDENCIA = Salida(
    categoria="otra",
    respuesta_sugerida="Gracias por tu consulta. No tengo información sobre ese tema, así que se "
                       "la paso a administración para que te responda una persona.",
    requiere_humano=True,
    confianza=0.0,
)


def responder(entrada: Entrada, proveedor=None, usuario: Usuario | None = None,
              k: int = K_POR_DEFECTO, coleccion=None) -> dict:
    """Recibe la Entrada de la PE2 y devuelve la Salida más la lista de fuentes.
    Quien escribe es un cliente: por defecto busca con el rol cliente."""
    usuario = usuario or Usuario(entrada.cliente_id, "cliente")
    fragmentos = buscar(entrada.consulta, usuario, k, coleccion)
    fuentes = [{"documento": f.documento, "seccion": f.seccion, "fragmento_id": f.fragmento_id}
               for f in fragmentos]

    if not hay_evidencia(fragmentos, entrada.consulta):
        # Sin evidencia no se llama al modelo: no hay nada que citar y no se paga por inventar.
        log.info("sin evidencia suficiente: se deriva a una persona")
        return {"salida": SIN_EVIDENCIA.model_dump(mode="json"), "fuentes": [],
                "motivo": "sin_evidencia", "tokens": {"entrada": 0, "salida": 0},
                "costo_usd": 0.0, "latencia_ms": 0.0}

    contexto = "\n\n".join(FRAGMENTO.format(documento=f.documento, seccion=f.seccion, texto=f.texto)
                           for f in fragmentos)
    resultado = motor(entrada, proveedor or crear_proveedor(simulado=False),
                      sistema=SISTEMA_RAG, usuario=USUARIO_RAG, contexto=contexto)
    return {**resultado, "fuentes": fuentes}


# ---------- línea de comandos ----------

def main():
    load_dotenv(RAIZ / ".env")
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    for ruidoso in ("httpx", "httpx2", "chromadb", "openai"):
        logging.getLogger(ruidoso).setLevel(logging.WARNING)
    p = argparse.ArgumentParser(description="RAG de Tienda Sur")
    sub = p.add_subparsers(dest="comando", required=True)
    i = sub.add_parser("ingestar")
    i.add_argument("--config", choices=CONFIGS, default=CONFIG_POR_DEFECTO)
    b = sub.add_parser("buscar")
    b.add_argument("consulta")
    b.add_argument("--rol", choices=ROLES, default="cliente")
    b.add_argument("-k", type=int, default=K_POR_DEFECTO)
    b.add_argument("--solo-vectorial", action="store_true")
    r = sub.add_parser("responder")
    r.add_argument("consulta")
    r.add_argument("--cliente", default="CLI-0042")
    r.add_argument("--canal", choices=[c.value for c in Canal], default="whatsapp")
    r.add_argument("--simulado", action="store_true")
    a = p.parse_args()

    if a.comando == "ingestar":
        for config in CONFIGS:  # se indexan las dos configuraciones para poder compararlas
            col = ingestar(config=config)
            tamano, solapamiento, por_seccion = CONFIGS[config]
            print(f"config {config} (hasta {tamano} caracteres, solapamiento {solapamiento}, "
                  f"{'corta en cada sección' if por_seccion else 'documento de corrido'}): "
                  f"{col.count()} fragmentos en la colección {col.name}")
        ejemplo = abrir(a.config).get(limit=1, include=["metadatas", "documents"])
        print("ejemplo de fragmento:")
        print(json.dumps({"id": ejemplo["ids"][0], "metadatos": ejemplo["metadatas"][0],
                          "texto": ejemplo["documents"][0]}, ensure_ascii=False, indent=2))
    elif a.comando == "buscar":
        frags = buscar(a.consulta, Usuario("cli", a.rol), a.k,
                       modo="vectorial" if a.solo_vectorial else "hibrida")
        for f in frags:
            print(f"{f.puntaje:.4f}  {f.fragmento_id:38} dist={f.distancia}  bm25={f.bm25}")
        print("evidencia suficiente:", "sí" if hay_evidencia(frags, a.consulta) else "no")
    else:
        try:
            entrada = Entrada(consulta=a.consulta, cliente_id=a.cliente, canal=a.canal)
        except Exception as e:
            print(e)
            sys.exit(2)
        proveedor = crear_proveedor(simulado=a.simulado)
        print(json.dumps(responder(entrada, proveedor), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
