"""Corre el motor sobre 5 consultas reales del caso y arma la tabla de medición.

Uso: python src/medir.py              (deja resultados/medicion.md y resultados/medicion.json)
     python src/medir.py --desde-json  (rearma la tabla con medicion.json, sin llamar al modelo)

Dos columnas distintas: "¿Salida válida?" dice si la respuesta cumplió el contrato de datos;
"¿Hizo lo correcto?" la compara con lo que se esperaba para esa consulta.
"""

import json
import logging
import sys
from pathlib import Path

from dotenv import load_dotenv

from contrato import Entrada
from motor import crear_proveedor, motor

# (consulta, canal, categoría esperada, ¿debe ir a una persona?)
CONSULTAS = [
    ("Hola, quería saber cuánto debo de este mes y cuándo vence.", "whatsapp", "saldo", False),
    ("Me pueden reenviar la factura de noviembre? No me llegó al mail.", "mail", "comprobante", False),
    ("¿Se puede pagar con transferencia o tiene que ser en efectivo?", "whatsapp", "medio_pago", False),
    ("che lo de la cuota y lo otro que me dijeron el otro día, al final cómo queda? porque no entiendo nada",
     "whatsapp", "otra", True),  # confusa
    ("¿Me recomiendan alguna buena pizzería por la zona?", "whatsapp", "otra", True),  # fuera de tema
]

META_LATENCIA_MS = 10_000  # Historia 1 de la PE1: el detalle en menos de 10 segundos
META_DEFLEXION = 0.70      # KPI técnico de la PE1


def evaluar(n: int, salida: dict | None) -> tuple[bool, str]:
    """Compara la salida con lo esperado para la consulta n. Devuelve (correcta, texto)."""
    _, _, categoria, humano = CONSULTAS[n - 1]
    if not salida:
        return False, "No: no hubo salida"
    if salida["requiere_humano"] != humano:
        return False, "No: debía ir a una persona" if humano else "No: la derivó sin necesidad"
    if salida["categoria"] != categoria:
        return False, f"Derivó bien, pero la categoría esperada era {categoria}" if humano \
            else f"No: la categoría esperada era {categoria}"
    return True, "Sí, la derivó a una persona" if humano else "Sí, la resolvió"


def correr() -> list[dict]:
    load_dotenv()
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")
    proveedor = crear_proveedor(simulado=False)
    filas = []
    for i, (consulta, canal, _, _) in enumerate(CONSULTAS, 1):
        r = motor(Entrada(consulta=consulta, cliente_id=f"CLI-00{i:02d}", canal=canal), proveedor)
        filas.append({"n": i, "consulta": consulta, **r})
        print(f"{i}. {'OK' if 'salida' in r else 'ERROR'} {r.get('latencia_ms')} ms")
    return filas


def main():
    out = Path("resultados")
    if "--desde-json" in sys.argv:
        filas = json.loads((out / "medicion.json").read_text())
    else:
        filas = correr()

    ok = [f for f in filas if "salida" in f]
    n = len(filas)
    prom = lambda k: sum(k(f) for f in filas) / n
    sin_humano = sum(1 for f in ok if not f["salida"]["requiere_humano"])
    evaluaciones = [evaluar(f["n"], f.get("salida")) for f in filas]
    correctas = sum(1 for bien, _ in evaluaciones if bien)

    lineas = ["| # | Consulta | ¿Salida válida? | Categoría | Humano | ¿Hizo lo correcto? | Tokens (ent / sal) | Costo USD (ref. pago) | Latencia ms |",
              "|---|---|---|---|---|---|---|---|---|"]
    for f, (_, texto) in zip(filas, evaluaciones):
        s = f.get("salida", {})
        lineas.append(
            f"| {f['n']} | {f['consulta']} | {'Sí' if s else 'No'}"
            f"{' (' + str(f.get('intentos')) + ' intentos)' if f.get('intentos', 1) > 1 else ''} | "
            f"{s.get('categoria', f.get('error', {}).get('tipo', ''))} | "
            f"{'Sí' if s.get('requiere_humano') else ('No' if s else '-')} | {texto} | "
            f"{f['tokens']['entrada']} / {f['tokens']['salida']} | {f['costo_usd']:.4f} ({f['costo_referencia_usd']:.5f}) | {f['latencia_ms']:.0f} |")
    lineas.append(
        f"| | **Promedio** | {len(ok)}/{n} | | {sin_humano}/{n} sin humano | {correctas}/{n} | "
        f"{prom(lambda f: f['tokens']['entrada']):.0f} / {prom(lambda f: f['tokens']['salida']):.0f} | "
        f"{prom(lambda f: f['costo_usd']):.4f} ({prom(lambda f: f['costo_referencia_usd']):.5f}) | {prom(lambda f: f['latencia_ms']):.0f} |")
    lineas += ["",
               f"- Latencia promedio contra la meta de la Historia 1 (< {META_LATENCIA_MS} ms): "
               f"{'cumple' if prom(lambda f: f['latencia_ms']) < META_LATENCIA_MS else 'no cumple'}.",
               f"- Resueltas sin humano: {sin_humano}/{n} = {sin_humano / n:.0%} "
               f"(meta del KPI técnico: ≥ {META_DEFLEXION:.0%}; la muestra incluye a propósito "
               "una confusa y una fuera de tema, que deben ir a una persona).",
               f"- Hizo lo correcto (categoría y derivación esperadas): {correctas}/{n}."]

    out.mkdir(exist_ok=True)
    (out / "medicion.md").write_text("\n".join(lineas) + "\n")
    (out / "medicion.json").write_text(json.dumps(filas, ensure_ascii=False, indent=2))
    print("\n".join(lineas))


if __name__ == "__main__":
    main()
