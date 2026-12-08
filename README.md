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
│   │   ├── etl/             → (pendiente) Lambda de ETL/reglas: raw/ → processed/dashboard_snapshot.json
│   │   └── votos/           → (pendiente) Lambda/API de votos del roadmap, si se mueve de localStorage a backend
│   └── infra/                → (pendiente) plantilla de infraestructura como código (SAM/CloudFormation/Terraform)
├── frontend/
│   └── index.html            → Dashboard estático (Tailwind CDN) que lee processed/dashboard_snapshot.json desde S3
└── docs/                      → espacio para diagramas o notas técnicas específicas del código (no del informe)
```

A medida que lleguen más partes del proyecto, cada una va en su carpeta correspondiente:

| Parte que compartas | Dónde va |
|---|---|
| Lambda de extracción (scraper) | `backend/src/scraper/` *(ya está)* |
| Lambda de ETL / cálculo de métricas / generación del snapshot | `backend/src/etl/` |
| Lambda o API de votos / leads (si se implementa en backend) | `backend/src/votos/` |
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

**Pendiente (no está en este repo todavía):** la Lambda/proceso de ETL que agrega los `raw/*.json` del scraper y produce `processed/dashboard_snapshot.json` con la forma que este HTML espera (`categorias.<slug>.kpis`, `.participacion_marcas`, `.participacion_sellers`, `.productos[]`, incluyendo `es_falabella`, `auditoria_promo`, `score_demanda`, `delta_resenas`, `vendedores_mismo_modelo`, `rivales_banda_15`).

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
