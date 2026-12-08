# RetailPulse PE

Plataforma de inteligencia competitiva y *pricing* para el retail peruano (Falabella.com.pe como fuente inicial), construida como una arquitectura *serverless* orientada a eventos sobre AWS.

> Proyecto del curso **SI806V — Desarrollo Adaptativo e Integración de Software** (UNI, FIIS). El informe académico completo está en `../Informe_Final_RadarRetail.docx` (sección 5 describe la arquitectura, sección 7 la implementación).

## Estructura del repositorio

```
retailpulse-pe/
├── backend/
│   ├── src/
│   │   ├── scraper/        → Lambda de extracción (Falabella → S3 + DynamoDB)
│   │   │   ├── lambda_function.py
│   │   │   └── requirements.txt
│   │   ├── etl/             → Lambda de ETL/reglas: raw/ → processed/dashboard_snapshot.json
│   │   │   └── lambda_function.py
│   │   └── votos/           → (pendiente) Lambda/API de votos del roadmap, si se mueve de localStorage a backend
│   └── infra/
│       ├── README.md         → notas de despliegue y permisos pendientes
│       └── iam/
│           └── lambda-s3-policy.json  → política IAM de acceso al bucket S3
├── frontend/
│   └── index.html            → Dashboard estático (Tailwind CDN) que lee processed/dashboard_snapshot.json desde S3
└── docs/                      → espacio para diagramas o notas técnicas específicas del código (no del informe)
```

A medida que lleguen más partes del proyecto, cada una va en su carpeta correspondiente:

| Parte que compartas | Dónde va |
|---|---|
| Lambda de extracción (scraper) | `backend/src/scraper/` *(ya está)* |
| Lambda de ETL / cálculo de métricas / generación del snapshot | `backend/src/etl/` *(ya está)* |
| Lambda o API de votos / leads (si se implementa en backend) | `backend/src/votos/` |
| Políticas IAM | `backend/infra/iam/` *(ya está la de S3; falta la de DynamoDB — ver `backend/infra/README.md`)* |
| Plantilla SAM / CloudFormation / Terraform / Step Functions | `backend/infra/` |
| Scripts de despliegue, workflows de GitHub Actions | `.github/workflows/` (raíz del repo) |
| Dashboard web (HTML/JS) | `frontend/` |

## Componentes implementados

### 1. `backend/src/scraper/lambda_function.py`
Función AWS Lambda (Python) que:
- Busca productos en Falabella por término de búsqueda (`Ntt=`), con paginación.
- Extrae el bloque `__NEXT_DATA__` del HTML con BeautifulSoup y `curl_cffi` (sin navegador).
- Normaliza precio normal, precio web y precio CMR, calcula el mejor precio y el descuento real.
- Guarda el catálogo del día en `s3://<BUCKET_NAME>/raw/fecha=YYYY-MM-DD/categoria=<slug>.json`.
- Registra/actualiza la categoría en una tabla DynamoDB (`TABLA_CATEGORIAS`).
- `lambda_handler` admite invocación puntual (`{"categoria": "...", "paginas": N}`) o un barrido de todas las categorías activas en DynamoDB (para invocación programada, p. ej. por EventBridge).

**Variables de entorno requeridas:** `BUCKET_NAME`, `TABLA_CATEGORIAS`.

**Dependencias no incluidas en el runtime de Lambda** (deben empaquetarse como Lambda Layer, arquitectura compatible — `curl_cffi` requiere binarios nativos, usar `pip install --platform manylinux2014_aarch64 --only-binary=:all:` si se despliega en ARM64): ver `requirements.txt`.

### 2. `frontend/index.html`
Dashboard estático (HTML + Tailwind vía CDN, sin build) que:
- Lee `dashboard_snapshot.json` directamente desde un bucket S3 público (`S3_SNAPSHOT_URL`, al inicio del `<script>`) o permite cargar un JSON local para pruebas sin backend.
- Muestra KPIs por categoría (precio mediana, % con CMR, % sellers terceros, % agotados, modelos únicos), dominio de marcas y de sellers.
- Tabla de productos filtrable (texto, CMR, sellers terceros, agotados).
- Modal de detalle por producto con "guerra de sellers" sobre el mismo modelo y rivales directos en banda de precio ±15%.
- Sección de *roadmap* ("Próximamente") con votación **del lado del cliente** (persistida en `localStorage` del navegador; no hay backend de votos todavía).

**Antes de usarlo:** reemplazar `S3_SNAPSHOT_URL` por el bucket real, y asegurar que el bucket tenga política pública de lectura (o distribuirlo vía CloudFront) y CORS habilitado para que el `fetch` funcione desde el dominio donde se aloje este HTML.

El ETL descrito abajo (`backend/src/etl/`) produce exactamente ese `dashboard_snapshot.json`.

### 3. `backend/src/etl/lambda_function.py`
Función AWS Lambda (Python) que arma el `dashboard_snapshot.json` que consume el dashboard, comparando el día más reciente contra el anterior:
- Lista las fechas disponibles en `raw/fecha=YYYY-MM-DD/` y lee todas las categorías del día más reciente (`fecha_hoy`) y, si existe, del día anterior (`fecha_ayer`) para calcular variaciones.
- `normalizar_modelo()` agrupa publicaciones del mismo modelo (de distintos sellers) quitando palabras de relleno (GB, 5G, "nuevo", "sellado", etc.) para armar `vendedores_mismo_modelo`.
- `auditar_promocion()` clasifica cada producto como *Bajada real reciente*, *Subida de precio reciente*, *Descuento CMR agresivo*, *Descuento fuerte sobre lista*, *Rebaja web estándar* o *Precio regular*.
- Calcula un **`score_demanda` (0–100)** por producto a partir del incremento de reseñas, el ranking en la búsqueda, el rating y si justo se quedó sin stock — es el *proxy* de demanda del informe (sección 5.3/5.4).
- Para cada producto calcula `rivales_banda_15` (otros productos en la misma categoría con precio ±15%) — es el dato que usa el modal "Rivales directos" del frontend.
- Arma `participacion_marcas` y `participacion_sellers` (conteos y % por marca/seller) y los KPIs por categoría (mediana, % con CMR, % agotados, % sellers terceros, etc.).
- Escribe el resultado completo en `s3://<BUCKET_NAME>/processed/dashboard_snapshot.json`, con la forma exacta que `frontend/index.html` espera (`categorias.<slug>.kpis`, `.participacion_marcas`, `.participacion_sellers`, `.productos[]`).

**Variable de entorno requerida:** `BUCKET_NAME`. Sin dependencias externas (solo `boto3`, ya incluido en el runtime de Lambda, y librerías estándar de Python).

**Orden de ejecución:** esta Lambda debe correr **después** de `backend/src/scraper` (necesita que `raw/fecha=<hoy>/` ya exista). En AWS, esto se resuelve con dos reglas de EventBridge desfasadas en el tiempo, o con un paso de Step Functions que invoque el scraper y luego el ETL.

## Cómo correr el scraper localmente (antes de subirlo a Lambda)

```bash
pip install -r backend/src/scraper/requirements.txt
export BUCKET_NAME=mi-bucket-de-pruebas
export TABLA_CATEGORIAS=mi-tabla-dynamodb
python -c "from backend.src.scraper.lambda_function import procesar_categoria; print(procesar_categoria('celulares', max_paginas=1))"
```

Requiere credenciales de AWS configuradas (`aws configure`) con permisos de escritura sobre el bucket y la tabla.

## Cómo ver el dashboard localmente

```bash
cd frontend
python -m http.server 8000
# abrir http://localhost:8000
```

Si `S3_SNAPSHOT_URL` no es accesible, usar el botón **"Cargar JSON local"** con un archivo de ejemplo que siga la estructura esperada.

## Infraestructura y permisos (`backend/infra/`)

- `iam/lambda-s3-policy.json`: política de acceso al bucket `falabella-radar-yeison` (list/get/put), usada por scraper y ETL.
- **Ojo:** esta política no incluye permisos de DynamoDB (`dynamodb:Scan`, `dynamodb:PutItem`) que necesita el scraper para `TABLA_CATEGORIAS` — ver el detalle y el statement sugerido en `backend/infra/README.md`.
- Falta todavía: la plantilla de despliegue (SAM/CloudFormation/Terraform) y la definición de la orquestación (EventBridge/Step Functions) que invoque primero el scraper y luego el ETL.
