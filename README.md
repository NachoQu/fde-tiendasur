# fde-tiendasur

Motor LLM de Tienda Sur, del curso Forward Deployed Engineer (Coderhouse). Recibe la consulta de
un cliente, la clasifica con un modelo de lenguaje (por defecto, modelos gratis de OpenRouter con respaldo automático; también funciona con Claude), valida la respuesta contra un contrato de Pydantic y
devuelve el resultado con los tokens, el costo en USD y la latencia.

## Cómo correrlo desde un clon limpio

```bash
git clone https://github.com/NachoQu/fde-tiendasur.git
cd fde-tiendasur
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env          # y completá OPENROUTER_API_KEY
```

```bash
python src/motor.py "Hola, ¿cuánto debo de este mes?"            # una consulta
python src/motor.py --simulado "Hola, ¿cuánto debo?"              # sin API key
python src/motor.py --simular-fallas 2 "Hola, ¿cuánto debo?"      # demo: reintento y error estructurado
python src/medir.py                                               # las 5 consultas de la medición
pytest                                                            # tests, sin API key
```

Opciones de `motor.py`: `--cliente CLI-0042` y `--canal whatsapp|mail`.

## Estructura

```
src/
  contrato.py     Entrada y Salida (Pydantic) con sus reglas de validación
  prompts.py      plantillas del prompt de sistema, del usuario y de la corrección
  proveedores.py  OpenRouter, Anthropic y simulado con la misma interfaz, más los precios
  motor.py        orquesta: llama, valida, reintenta una vez, mide
  medir.py        corre las 5 consultas y escribe resultados/medicion.md
tests/            12 tests con el proveedor simulado
resultados/       salida de la última medición
```

## Contrato

| Entrada | Regla |
|---|---|
| `consulta` | texto de 5 a 2000 caracteres |
| `cliente_id` | patrón `CLI-0000` |
| `canal` | enum: `whatsapp`, `mail` |

| Salida | Regla |
|---|---|
| `categoria` | enum: `saldo`, `comprobante`, `medio_pago`, `aumento_cuota`, `bonificacion`, `otra` |
| `respuesta_sugerida` | texto de 20 a 800 caracteres |
| `requiere_humano` | booleano; **obligatorio `true`** si la categoría es `bonificacion` u `otra` |
| `confianza` | número entre 0 y 1 |

## Qué pasa cuando algo falla

- **Salida inválida:** se registra qué campo falló, se reintenta una vez mostrándole al modelo
  esos errores y, si vuelve a fallar, se devuelve `{"error": {"tipo": "salida_invalida", "campos": [...]}}`.
- **Errores de la API:** límite de uso, credenciales, falta de conexión o error del servidor
  vuelven como `{"error": {"tipo": "limite_de_uso" | "credenciales" | "sin_conexion" | "api_5xx", ...}}`.
- **Un modelo gratis se cae o está saturado:** el motor pasa al siguiente de la cadena
  (`MODELOS_GRATIS` en `proveedores.py`: Nemotron 3 Ultra, Nemotron 3.5, GLM 5.3, Intellect 4 y Gemma 4). Si se
  caen todos, devuelve `{"error": {"tipo": "todos_los_modelos_fallaron", "detalle": "<cada modelo y su error>"}}`.
  Con credenciales inválidas no prueba otros: la clave es la misma.
- **Rechazo del modelo:** vuelve `{"error": {"tipo": "rechazo"}}`.

## Cambiar de proveedor

En `.env`: `PROVEEDOR=openrouter` (por defecto) o `PROVEEDOR=anthropic`, y `MODELO=` para elegir
el modelo. El motor no cambia: solo conoce la interfaz `llamar` de `proveedores.py`.
