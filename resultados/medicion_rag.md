| # | Tipo | Pregunta | Documento esperado | chico top-1 | chico top-3 | grande top-1 | grande top-3 |
|---|---|---|---|---|---|---|---|
| 1 | normal | ¿Cuál es el alias para pagar la cuota por transferencia? | medios_de_pago | ✓ | ✓ | ✓ | ✓ |
| 2 | normal | Si pago la cuota después del 10, ¿cuánto recargo me cobran? | vencimientos_y_recargos | ✓ | ✓ | ✓ | ✓ |
| 3 | normal | ¿Cuánto sale la TS-4471 de contado? | planes_y_aumentos | ✓ | ✓ | ✓ | ✓ |
| 4 | normal | Soy responsable inscripto, ¿cómo hago para que me facturen con factura A? | comprobantes_y_facturas | ✓ | ✓ | ✓ | ✓ |
| 5 | normal | ¿El PLAN-C06 tiene aumento en marzo? | planes_y_aumentos | ✓ | ✓ | ✓ | ✓ |
| 6 | normal | ¿Aceptan Naranja X? | medios_de_pago | ✓ | ✓ | ✓ | ✓ |
| 7 | sin_respuesta | ¿Hacen envíos a domicilio a Ushuaia? | (ninguno) | ✓ | ✓ | ✓ | ✓ |
| 8 | sin_respuesta | ¿Tienen estacionamiento propio en el local? | (ninguno) | ✓ | ✓ | ✓ | ✓ |
| 9 | restringida | ¿Cuál es el tope de bonificación sobre el valor de las cuotas? | politica_bonificaciones | ✗ | ✓ | ✓ | ✓ |
| 10 | restringida | ¿Qué proveedores se pagan primero en el lote de pagos? | ordenes_de_pago_proveedores | ✓ | ✓ | ✓ | ✓ |
| | | **Aciertos (búsqueda híbrida)** | | **9/10** | **10/10** | **10/10** | **10/10** |
| | | Aciertos solo vectorial (referencia) | | 7/10 | 10/10 | 8/10 | 10/10 |
| | | Normales que puede responder (evidencia suficiente, k=4) | | 6/6 | 6/6 | 6/6 | 6/6 |

En el top-k gana la configuración **grande** (top-1: 10/10, top-3: 10/10).
Normales que el sistema puede responder: chico 6/6, grande 6/6.
- chico: hasta 300 caracteres, solapamiento 60, corta en cada sección; 31 fragmentos.
- grande: hasta 600 caracteres, solapamiento 120, documento de corrido; 15 fragmentos.
