"""
Orquestador del scraper multi-tienda.

Antes este Lambda sabia extraer solo de Falabella. Ahora delega la extraccion
real a un modulo por tienda (fuentes/falabella.py, fuentes/sodimac.py,
fuentes/promart.py), cada uno verificado contra el sitio real y responsable
de devolver productos ya normalizados al esquema comun de
`fuentes/common.py`. Este archivo solo orquesta: decide que tienda+categoria
tocan, reintenta paginas, y escribe el resultado en S3 + DynamoDB.

Variables de entorno requeridas: BUCKET_NAME, TABLA_CATEGORIAS.
"""
import json
import os
import time
import random
from datetime import datetime, timezone, timedelta
import boto3

from fuentes import falabella, sodimac, promart

s3 = boto3.client("s3")
dynamodb = boto3.resource("dynamodb")

BUCKET_NAME = os.environ["BUCKET_NAME"]
TABLA_CATEGORIAS = os.environ["TABLA_CATEGORIAS"]
PERU_TZ = timezone(timedelta(hours=-5))

FUENTES = {
    "falabella": falabella,
    "sodimac": sodimac,
    "promart": promart,
}

TIENDAS_POR_DEFECTO = ["falabella", "sodimac", "promart"]
CATEGORIAS_POR_DEFECTO = [
    "celulares", "televisores", "laptops", "freidora de aire", "zapatillas",
]


def procesar_tienda_categoria(tienda, busqueda, max_paginas=2):
    """Extrae una categoria de UNA tienda y la guarda en S3 raw/."""
    if tienda not in FUENTES:
        raise ValueError(f"Tienda no soportada: {tienda} (usar una de {list(FUENTES)})")
    conector = FUENTES[tienda]

    ahora = datetime.now(PERU_TZ)
    fecha_str = ahora.strftime("%Y-%m-%d")
    slug = busqueda.lower().strip().replace(" ", "_")

    catalogo = []
    for pag in range(1, max_paginas + 1):
        productos = conector.buscar(busqueda, pagina=pag)
        if not productos:
            break
        for p in productos:
            p["fecha_extraccion"] = ahora.isoformat()
            catalogo.append(p)
        if pag < max_paginas:
            time.sleep(random.uniform(1.2, 2.2))

    s3_key = f"raw/fecha={fecha_str}/tienda={tienda}/categoria={slug}.json"
    s3.put_object(
        Bucket=BUCKET_NAME,
        Key=s3_key,
        Body=json.dumps(catalogo, ensure_ascii=False),
        ContentType="application/json",
    )
    return {"tienda": tienda, "categoria": busqueda, "productos": len(catalogo), "s3_key": s3_key}


def _registrar_categoria(busqueda, tiendas, total_productos, ahora):
    slug = busqueda.lower().strip().replace(" ", "_")
    tabla = dynamodb.Table(TABLA_CATEGORIAS)
    tabla.put_item(Item={
        "categoria_slug": slug,
        "termino_busqueda": busqueda.lower().strip(),
        "tiendas": tiendas,
        "ultima_actualizacion": ahora.isoformat(),
        "total_productos": total_productos,
        "activa": True,
    })


def procesar_categoria(busqueda, tiendas=None, max_paginas=2):
    """Extrae una categoria en TODAS las tiendas indicadas (o las por defecto)."""
    tiendas = tiendas or TIENDAS_POR_DEFECTO
    ahora = datetime.now(PERU_TZ)
    resultados = []
    total = 0
    for tienda in tiendas:
        try:
            r = procesar_tienda_categoria(tienda, busqueda, max_paginas=max_paginas)
            total += r["productos"]
            resultados.append(r)
        except Exception as e:  # una tienda caida no debe tumbar a las demas
            resultados.append({"tienda": tienda, "categoria": busqueda, "error": str(e)})
        time.sleep(random.uniform(1.0, 2.0))
    _registrar_categoria(busqueda, tiendas, total, ahora)
    return {"categoria": busqueda, "tiendas": tiendas, "productos_total": total, "detalle": resultados}


def lambda_handler(event, context):
    event = event or {}

    # Invocacion puntual: una sola tienda + categoria.
    if "categoria" in event and "tienda" in event:
        paginas = int(event.get("paginas", 2))
        res = procesar_tienda_categoria(event["tienda"], event["categoria"], max_paginas=paginas)
        return {"statusCode": 200, "body": res}

    # Invocacion puntual: una categoria en todas sus tiendas configuradas.
    if "categoria" in event:
        paginas = int(event.get("paginas", 2))
        tiendas = event.get("tiendas")  # opcional: ["falabella", "sodimac"]
        res = procesar_categoria(event["categoria"], tiendas=tiendas, max_paginas=paginas)
        return {"statusCode": 200, "body": res}

    # Barrido completo: todas las categorias activas de DynamoDB, cada una en
    # las tiendas que tenga configuradas (o las 3 por defecto si es un
    # registro antiguo sin el campo "tiendas").
    tabla = dynamodb.Table(TABLA_CATEGORIAS)
    items = tabla.scan().get("Items", [])
    categorias = [
        (i["termino_busqueda"], i.get("tiendas", TIENDAS_POR_DEFECTO))
        for i in items if i.get("activa", True)
    ] or [(c, TIENDAS_POR_DEFECTO) for c in CATEGORIAS_POR_DEFECTO]

    resultados = []
    for termino, tiendas in categorias:
        resultados.append(procesar_categoria(termino, tiendas=tiendas, max_paginas=2))

    return {"statusCode": 200, "procesadas": len(resultados), "detalle": resultados}
