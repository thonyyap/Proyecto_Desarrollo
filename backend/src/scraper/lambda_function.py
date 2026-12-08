import json
import os
import time
import random
from datetime import datetime, timezone, timedelta
import boto3
from bs4 import BeautifulSoup
from curl_cffi import requests

s3 = boto3.client("s3")
dynamodb = boto3.resource("dynamodb")

BUCKET_NAME = os.environ["BUCKET_NAME"]
TABLA_CATEGORIAS = os.environ["TABLA_CATEGORIAS"]
PERU_TZ = timezone(timedelta(hours=-5))

def limpiar_numero(valor, es_entero=False):
    if valor is None:
        return None
    try:
        limpio = str(valor).replace("S/", "").replace(",", "").strip()
        return int(float(limpio)) if es_entero else round(float(limpio), 2)
    except (ValueError, TypeError):
        return None

def buscar_lista_productos(data):
    if isinstance(data, dict):
        if "results" in data and isinstance(data["results"], list) and len(data["results"]) > 0:
            primero = data["results"][0]
            if isinstance(primero, dict) and ("displayName" in primero or "productId" in primero):
                return data["results"]
        for value in data.values():
            encontrado = buscar_lista_productos(value)
            if encontrado:
                return encontrado
    elif isinstance(data, list):
        for item in data:
            encontrado = buscar_lista_productos(item)
            if encontrado:
                return encontrado
    return []

def extraer_precios_y_promos(item):
    precios = {"normal": None, "internet": None, "cmr": None}
    for p in item.get("prices", []):
        tipo = str(p.get("type", "")).lower()
        valores = p.get("price", [])
        raw_val = valores[0] if isinstance(valores, list) and valores else valores
        val = limpiar_numero(raw_val)

        if "cmr" in tipo or "card" in tipo:
            precios["cmr"] = val
        elif "internet" in tipo or "event" in tipo:
            precios["internet"] = val
        elif "normal" in tipo:
            precios["normal"] = val

    promos = []
    if item.get("discountBadge") and item["discountBadge"].get("label"):
        promos.append(item["discountBadge"]["label"])
    for badge in item.get("multipurposeBadges", []) + item.get("badges", []):
        if isinstance(badge, dict) and badge.get("label"):
            promos.append(badge["label"])

    return precios, [pr for pr in promos if pr]

def scrapear_pagina(busqueda, pagina=1):
    url = f"https://www.falabella.com.pe/falabella-pe/search?Ntt={busqueda}&page={pagina}"
    headers = {
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "es-PE,es;q=0.9,en;q=0.8",
        "Referer": "https://www.falabella.com.pe/falabella-pe",
    }
    resp = requests.get(url, headers=headers, impersonate="chrome", timeout=20)
    resp.raise_for_status()

    soup = BeautifulSoup(resp.text, "html.parser")
    script_tag = soup.find("script", id="__NEXT_DATA__")
    if not script_tag:
        return []

    raw_json = json.loads(script_tag.string)
    return buscar_lista_productos(raw_json)

def procesar_categoria(busqueda, max_paginas=2):
    ahora = datetime.now(PERU_TZ)
    fecha_str = ahora.strftime("%Y-%m-%d")
    slug = busqueda.lower().strip().replace(" ", "_")

    catalogo = []
    ranking = 1

    for pag in range(1, max_paginas + 1):
        productos_raw = scrapear_pagina(busqueda, pagina=pag)
        if not productos_raw:
            break

        for item in productos_raw:
            precios, promos = extraer_precios_y_promos(item)
            p_norm = precios["normal"]
            p_web = precios["internet"] or p_norm
            p_cmr = precios["cmr"]

            mejor_precio = min([p for p in [p_norm, p_web, p_cmr] if p is not None], default=None)
            descuento_pct = (
                round(((p_norm - mejor_precio) / p_norm) * 100, 1)
                if p_norm and mejor_precio and p_norm > mejor_precio
                else 0.0
            )

            catalogo.append({
                "fecha_extraccion": ahora.isoformat(),
                "categoria_busqueda": busqueda.lower().strip(),
                "ranking": ranking,
                "product_id": str(item.get("productId", "")),
                "sku_id": str(item.get("skuId", "")),
                "nombre": item.get("displayName"),
                "marca": item.get("brand"),
                "seller": item.get("sellerName", "Falabella"),
                "precio_normal": p_norm,
                "precio_web": p_web,
                "precio_cmr": p_cmr,
                "mejor_precio": mejor_precio,
                "descuento_real_pct": descuento_pct,
                "promociones": promos,
                "disponible": not bool(item.get("isOutOfStock", False)),
                "rating": limpiar_numero(item.get("rating")),
                "resenas": limpiar_numero(item.get("totalReviews"), es_entero=True) or 0,
                "url": item.get("url")
            })
            ranking += 1

        if pag < max_paginas:
            time.sleep(random.uniform(1.5, 2.5))

    s3_key = f"raw/fecha={fecha_str}/categoria={slug}.json"
    s3.put_object(
        Bucket=BUCKET_NAME,
        Key=s3_key,
        Body=json.dumps(catalogo, ensure_ascii=False),
        ContentType="application/json"
    )

    tabla = dynamodb.Table(TABLA_CATEGORIAS)
    tabla.put_item(
        Item={
            "categoria_slug": slug,
            "termino_busqueda": busqueda.lower().strip(),
            "ultima_actualizacion": ahora.isoformat(),
            "total_productos": len(catalogo),
            "activa": True
        }
    )

    return {"categoria": busqueda, "productos": len(catalogo), "s3_key": s3_key}

def lambda_handler(event, context):
    if "categoria" in event:
        paginas = int(event.get("paginas", 2))
        res = procesar_categoria(event["categoria"], max_paginas=paginas)
        return {"statusCode": 200, "body": res}

    tabla = dynamodb.Table(TABLA_CATEGORIAS)
    items = tabla.scan().get("Items", [])
    categorias = [i["termino_busqueda"] for i in items if i.get("activa", True)] or [
        "celulares", "televisores", "laptops", "freidora de aire", "zapatillas"
    ]

    resultados = []
    for cat in categorias:
        resultados.append(procesar_categoria(cat, max_paginas=2))
        time.sleep(random.uniform(2.0, 3.5))

    return {"statusCode": 200, "procesadas": len(resultados), "detalle": resultados}
