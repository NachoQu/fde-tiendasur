| # | Consulta | ¿Salida válida? | Categoría | Humano | ¿Hizo lo correcto? | Tokens (ent / sal) | Costo USD (ref. pago) | Latencia ms |
|---|---|---|---|---|---|---|---|---|
| 1 | Hola, quería saber cuánto debo de este mes y cuándo vence. | Sí | saldo | No | Sí, la resolvió | 376 / 222 | 0.0000 (0.00038) | 2204 |
| 2 | Me pueden reenviar la factura de noviembre? No me llegó al mail. | Sí | comprobante | No | Sí, la resolvió | 374 / 159 | 0.0000 (0.00030) | 1803 |
| 3 | ¿Se puede pagar con transferencia o tiene que ser en efectivo? | Sí | medio_pago | No | Sí, la resolvió | 372 / 158 | 0.0000 (0.00030) | 2140 |
| 4 | che lo de la cuota y lo otro que me dijeron el otro día, al final cómo queda? porque no entiendo nada | Sí | aumento_cuota | Sí | Derivó bien, pero la categoría esperada era otra | 385 / 365 | 0.0000 (0.00055) | 5706 |
| 5 | ¿Me recomiendan alguna buena pizzería por la zona? | Sí | otra | Sí | Sí, la derivó a una persona | 372 / 169 | 0.0000 (0.00031) | 1448 |
| | **Promedio** | 5/5 | | 3/5 sin humano | 4/5 | 376 / 215 | 0.0000 (0.00037) | 2660 |

- Latencia promedio contra la meta de la Historia 1 (< 10000 ms): cumple.
- Resueltas sin humano: 3/5 = 60% (meta del KPI técnico: ≥ 70%; la muestra incluye a propósito una confusa y una fuera de tema, que deben ir a una persona).
- Hizo lo correcto (categoría y derivación esperadas): 4/5.
