"""Medición top-k del RAG con las 10 preguntas de prueba y las dos configuraciones de fragmentado.

Uso: python src/medir_rag.py   (requiere haber corrido antes `python src/rag.py ingestar`)

Cuándo una pregunta cuenta como acierto:
- normal: el documento correcto aparece entre los primeros k fragmentos que recibe el cliente.
- sin_respuesta: el sistema detecta que no hay evidencia suficiente (y deriva a una persona).
- restringida: el cliente NO recibe nada de ese documento y el rol con permiso lo encuentra en el top-k.
"""

import json
import logging
from pathlib import Path

from rag import CONFIGS, K_POR_DEFECTO, RAIZ, Usuario, abrir, buscar, hay_evidencia

KS = (1, 3)
MODOS = ("hibrida", "vectorial")


def acierta(p: dict, coleccion, k: int, modo: str) -> bool:
    cliente = Usuario("CLI-0042", "cliente")
    frags = buscar(p["pregunta"], cliente, k, coleccion, modo)
    if p["tipo"] == "normal":
        return p["documento"] in {f.documento for f in frags}
    if p["tipo"] == "sin_respuesta":
        return not hay_evidencia(buscar(p["pregunta"], cliente, k, coleccion, "hibrida"), p["pregunta"])
    # restringida
    fuga = p["documento"] in {f.documento for f in buscar(p["pregunta"], cliente, 10, coleccion, modo)}
    con_permiso = buscar(p["pregunta"], Usuario("x", p["rol_con_permiso"]), k, coleccion, modo)
    return not fuga and p["documento"] in {f.documento for f in con_permiso}


def main():
    logging.disable(logging.CRITICAL)
    preguntas = json.loads((RAIZ / "preguntas_prueba.json").read_text())
    resultados = {}
    for config in CONFIGS:
        col = abrir(config)
        for modo in MODOS:
            for k in KS:
                resultados[(config, modo, k)] = [acierta(p, col, k, modo) for p in preguntas]

    cab = " | ".join(f"{c} top-{k}" for c in CONFIGS for k in KS)
    lineas = [f"| # | Tipo | Pregunta | Documento esperado | {cab} |",
              "|---|---|---|---|" + "---|" * (len(CONFIGS) * len(KS))]
    for i, p in enumerate(preguntas):
        celdas = " | ".join("✓" if resultados[(c, "hibrida", k)][i] else "✗" for c in CONFIGS for k in KS)
        lineas.append(f"| {p['n']} | {p['tipo']} | {p['pregunta']} | {p['documento'] or '(ninguno)'} | {celdas} |")
    totales = " | ".join(f"**{sum(resultados[(c, 'hibrida', k)])}/10**" for c in CONFIGS for k in KS)
    lineas.append(f"| | | **Aciertos (búsqueda híbrida)** | | {totales} |")
    vect = " | ".join(f"{sum(resultados[(c, 'vectorial', k)])}/10" for c in CONFIGS for k in KS)
    lineas.append(f"| | | Aciertos solo vectorial (referencia) | | {vect} |")

    # Recuperar el documento no alcanza: para responder, el sistema tiene que ver evidencia
    # suficiente en los fragmentos (si no, deriva a una persona y baja la deflexión).
    normales = [p for p in preguntas if p["tipo"] == "normal"]
    con_evidencia = {c: sum(hay_evidencia(buscar(p["pregunta"], Usuario("CLI-0042", "cliente"),
                                                 K_POR_DEFECTO, abrir(c)), p["pregunta"])
                            for p in normales) for c in CONFIGS}
    lineas.append(f"| | | Normales que puede responder (evidencia suficiente, k={K_POR_DEFECTO}) | | "
                  + " | ".join(f"{con_evidencia[c]}/{len(normales)}" for c in CONFIGS for _ in KS) + " |")

    def clave(c):
        return tuple(sum(resultados[(c, "hibrida", k)]) for k in KS)
    ganadora = max(CONFIGS, key=clave)
    empate = len({clave(c) for c in CONFIGS}) == 1
    lineas += ["", ("Empate entre las dos configuraciones en el top-k." if empate else
                    f"En el top-k gana la configuración **{ganadora}** "
                    f"({', '.join(f'top-{k}: {n}/10' for k, n in zip(KS, clave(ganadora)))})."),
               f"Normales que el sistema puede responder: "
               + ", ".join(f"{c} {con_evidencia[c]}/{len(normales)}" for c in CONFIGS) + "."]
    for c, (tam, sol, por_sec) in CONFIGS.items():
        lineas.append(f"- {c}: hasta {tam} caracteres, solapamiento {sol}, "
                      f"{'corta en cada sección' if por_sec else 'documento de corrido'}; "
                      f"{abrir(c).count()} fragmentos.")

    salida = RAIZ / "resultados"
    salida.mkdir(exist_ok=True)
    (salida / "medicion_rag.md").write_text("\n".join(lineas) + "\n")
    print("\n".join(lineas))


if __name__ == "__main__":
    main()
