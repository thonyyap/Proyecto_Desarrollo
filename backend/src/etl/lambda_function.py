import json
import os
import re
import statistics
from datetime import datetime, timezone, timedelta
import boto3

s3 = boto3.client("s3")
BUCKET_NAME = os.environ["BUCKET_NAME"]
PERU_TZ = timezone(timedelta(hours=-5))


def normalizar_modelo(nombre):
    if not nombre:
        return "sin-nombre"
    texto = nombre.lower()
    texto = re.sub(r"\b(celular|smartphone|libre|nuevo|sellado|garantia|5g|4g|dual sim)\b", "", texto)
    texto = re.sub(r"\b\d+\s*(gb|tb|ram)\b", "", texto)
    texto = re.sub(r"[^a-z0-9\s]", " ", texto)
    palabras = [p for p in texto.split() if len(p) > 1]
    return " ".join(palabras[:4]) if palabras else nombre.lower()[:30]


def obtener_fechas_disponibles():
    resp = s3.list_objects_v2(Bucket=BUCKET_NAME, Prefix="raw/", Delimiter="/")
    fechas = []
    for prefix in resp.get("CommonPrefixes", []):
        p = prefix.get("Prefix", "")
        match = re.search(r"fecha=(\d{4}-\d{2}-\d{2})", p)
        if match:
            fechas.append(match.group(1))
    return sorted(fechas)


def leer_categorias_de_fecha(fecha_str):
    """Lee raw/fecha=<fecha>/tienda=<t>/categoria=<slug>.json de TODAS las
    tiendas y junta los productos de una misma categoria en una sola lista,
    para poder comparar precios entre tiendas (rivales_banda_15,
    vendedores_mismo_modelo). Tambien soporta el layout antiguo sin
    "tienda=" (raw/fecha=<fecha>/categoria=<slug>.json), por compatibilidad
    con datos ya guardados antes de este cambio."""
    prefijo = f"raw/fecha={fecha_str}/"
    paginator = s3.get_paginator("list_objects_v2")
    datos_por_cat = {}
    for page in paginator.paginate(Bucket=BUCKET_NAME, Prefix=prefijo):
        for obj in page.get("Contents", []):
            key = obj["Key"]
            if not key.endswith(".json"):
                continue
            match = re.search(r"categoria=([^.]+)\.json$", key)
            slug = match.group(1) if match else key
            cuerpo = s3.get_object(Bucket=BUCKET_NAME, Key=key)["Body"].read().decode("utf-8")
            productos = json.loads(cuerpo)
            tienda_match = re.search(r"tienda=([^/]+)/", key)
            if tienda_match:
                tienda = tienda_match.group(1)
                for p in productos:
                    p.setdefault("tienda", tienda)
            datos_por_cat.setdefault(slug, []).extend(productos)
    return datos_por_cat


def auditar_promocion(item, prev_item):
    p_norm = item.get("precio_normal")
    p_web = item.get("precio_web")
    p_cmr = item.get("precio_cmr")
    mejor = item.get("mejor_precio")

    if prev_item and prev_item.get("mejor_precio") and mejor:
        diff = mejor - prev_item["mejor_precio"]
        if diff <= -20:
            return "Bajada real reciente"
        if diff >= 20:
            return "Subida de precio reciente"

    if p_cmr and p_web and (p_web - p_cmr) >= 40:
        return "Descuento CMR agresivo"
    if p_norm and mejor and ((p_norm - mejor) / p_norm) >= 0.25:
        return "Descuento fuerte sobre lista"
    if p_norm and mejor and p_norm > mejor:
        return "Rebaja web estándar"
    return "Precio regular"


def procesar_categoria(slug, items_hoy, items_ayer):
    mapa_ayer = {}
    for it in items_ayer:
        ident = it.get("sku_id") or it.get("product_id") or it.get("nombre")
        if ident:
            clave = (it.get("tienda"), ident)
            mapa_ayer[clave] = it

    precios_validos = [i["mejor_precio"] for i in items_hoy if i.get("mejor_precio")]
    brechas_cmr = [
        (i["precio_web"] - i["precio_cmr"])
        for i in items_hoy
        if i.get("precio_web") and i.get("precio_cmr") and i["precio_web"] > i["precio_cmr"]
    ]

    total = len(items_hoy)
    con_cmr = sum(1 for i in items_hoy if i.get("precio_cmr"))
    agotados = sum(1 for i in items_hoy if not i.get("disponible", True))

    def _es_tienda_propia(it):
        # "Tercero" = un seller marketplace distinto al dueño de la tienda
        # donde se encontro el producto (p. ej. un seller en Falabella que
        # no es la propia Falabella). Antes esto solo comparaba contra
        # "falabella", lo que marcaba como "tercero" el 100% de Sodimac y
        # Promart apenas se sumaron esas tiendas.
        tienda = str(it.get("tienda") or "falabella").lower()
        seller = str(it.get("seller") or "").lower()
        return tienda in seller or seller in tienda

    terceros = sum(1 for i in items_hoy if not _es_tienda_propia(i))

    conteo_marcas = {}
    conteo_sellers = {}
    conteo_tiendas = {}
    grupos_modelo = {}

    for it in items_hoy:
        marca = (it.get("marca") or "Sin marca").strip().upper()
        seller = (it.get("seller") or "Falabella").strip()
        tienda = (it.get("tienda") or "falabella").strip()
        precio = it.get("mejor_precio")

        conteo_tiendas.setdefault(tienda, {"tienda": tienda, "cantidad": 0, "precios": []})
        conteo_tiendas[tienda]["cantidad"] += 1
        if precio:
            conteo_tiendas[tienda]["precios"].append(precio)

        conteo_marcas.setdefault(marca, {"marca": marca, "cantidad": 0, "precios": []})
        conteo_marcas[marca]["cantidad"] += 1
        if precio:
            conteo_marcas[marca]["precios"].append(precio)

        # La MISMA razon social puede aparecer como seller en mas de una
        # tienda (p. ej. "Sodimac" vendiendo en su propia tienda y tambien
        # de marketplace dentro de Falabella), asi que se agrupa por
        # (tienda, seller) y no solo por seller, para no mezclar esos casos.
        clave_seller = (tienda, seller)
        conteo_sellers.setdefault(clave_seller, {
            "seller": seller,
            "cantidad": 0,
            "es_tienda_propia": _es_tienda_propia(it)
        })
        conteo_sellers[clave_seller]["cantidad"] += 1

        mod_key = normalizar_modelo(it.get("nombre"))
        grupos_modelo.setdefault(mod_key, []).append(it)

    participacion_marcas = sorted([
        {
            "marca": v["marca"],
            "cantidad": v["cantidad"],
            "porcentaje": round((v["cantidad"] / total) * 100, 1) if total else 0,
            "precio_promedio": round(statistics.mean(v["precios"]), 2) if v["precios"] else None
        }
        for v in conteo_marcas.values()
    ], key=lambda x: x["cantidad"], reverse=True)

    participacion_sellers = sorted([
        {
            "seller": v["seller"],
            "cantidad": v["cantidad"],
            "porcentaje": round((v["cantidad"] / total) * 100, 1) if total else 0,
            "es_tienda_propia": v["es_tienda_propia"]
        }
        for v in conteo_sellers.values()
    ], key=lambda x: x["cantidad"], reverse=True)

    participacion_tiendas = sorted([
        {
            "tienda": v["tienda"],
            "cantidad": v["cantidad"],
            "porcentaje": round((v["cantidad"] / total) * 100, 1) if total else 0,
            "precio_promedio": round(statistics.mean(v["precios"]), 2) if v["precios"] else None,
        }
        for v in conteo_tiendas.values()
    ], key=lambda x: x["cantidad"], reverse=True)

    productos_enriquecidos = []
    for it in items_hoy:
        ident = it.get("sku_id") or it.get("product_id") or it.get("nombre")
        clave = (it.get("tienda"), ident)
        prev = mapa_ayer.get(clave)

        resenas_hoy = it.get("resenas") or 0
        resenas_ayer = prev.get("resenas", resenas_hoy) if prev else resenas_hoy
        delta_resenas = max(0, resenas_hoy - resenas_ayer)

        precio_hoy = it.get("mejor_precio")
        precio_ayer = prev.get("mejor_precio", precio_hoy) if prev else precio_hoy
        cambio_precio = round(precio_hoy - precio_ayer, 2) if (precio_hoy and precio_ayer) else 0.0

        quiebre_nuevo = bool(prev and prev.get("disponible", True) and not it.get("disponible", True))

        ranking = it.get("ranking") or 50
        rating = it.get("rating") or 0
        score = min(100, round(
            (delta_resenas * 12) +
            min(40, resenas_hoy * 0.4) +
            max(0, 35 - ranking * 0.6) +
            (15 if not it.get("disponible", True) else 0) +
            (rating * 2),
            1
        ))

        rivales_banda = []
        if precio_hoy:
            p_min_b = precio_hoy * 0.85
            p_max_b = precio_hoy * 1.15
            for otro in items_hoy:
                if (otro.get("tienda") == it.get("tienda")
                        and otro.get("sku_id") == it.get("sku_id")
                        and otro.get("nombre") == it.get("nombre")):
                    continue
                p_otro = otro.get("mejor_precio")
                if p_otro and p_min_b <= p_otro <= p_max_b:
                    rivales_banda.append({
                        "nombre": otro.get("nombre"),
                        "marca": otro.get("marca"),
                        "tienda": otro.get("tienda"),
                        "seller": otro.get("seller"),
                        "mejor_precio": p_otro,
                        "precio_cmr": otro.get("precio_cmr"),
                        "descuento_real_pct": otro.get("descuento_real_pct"),
                        "rating": otro.get("rating"),
                        "resenas": otro.get("resenas"),
                        "disponible": otro.get("disponible")
                    })
            rivales_banda = sorted(rivales_banda, key=lambda r: r.get("resenas") or 0, reverse=True)[:8]

        mod_key = normalizar_modelo(it.get("nombre"))
        mismo_modelo = sorted([
            {
                "tienda": m.get("tienda"),
                "seller": m.get("seller"),
                "mejor_precio": m.get("mejor_precio"),
                "precio_cmr": m.get("precio_cmr"),
                "disponible": m.get("disponible"),
                "nombre": m.get("nombre")
            }
            for m in grupos_modelo.get(mod_key, [])
        ], key=lambda x: x["mejor_precio"] or 999999)

        brecha_cmr = (
            round(it["precio_web"] - it["precio_cmr"], 2)
            if it.get("precio_web") and it.get("precio_cmr") and it["precio_web"] > it["precio_cmr"]
            else 0.0
        )

        productos_enriquecidos.append({
            **it,
            "es_tienda_propia": _es_tienda_propia(it),
            "brecha_cmr_soles": brecha_cmr,
            "auditoria_promo": auditar_promocion(it, prev),
            "score_demanda": score,
            "delta_resenas": delta_resenas,
            "cambio_precio": cambio_precio,
            "quiebre_nuevo": quiebre_nuevo,
            "rivales_banda_15": rivales_banda,
            "vendedores_mismo_modelo": mismo_modelo
        })

    productos_enriquecidos.sort(key=lambda x: x["score_demanda"], reverse=True)

    return {
        "slug": slug,
        "nombre_visible": slug.replace("_", " ").title(),
        "kpis": {
            "total_publicaciones": total,
            "modelos_unicos": len(grupos_modelo),
            "precio_promedio": round(statistics.mean(precios_validos), 2) if precios_validos else 0,
            "precio_mediana": round(statistics.median(precios_validos), 2) if precios_validos else 0,
            "precio_min": min(precios_validos) if precios_validos else 0,
            "precio_max": max(precios_validos) if precios_validos else 0,
            "pct_con_cmr": round((con_cmr / total) * 100, 1) if total else 0,
            "ahorro_promedio_cmr": round(statistics.mean(brechas_cmr), 2) if brechas_cmr else 0,
            "pct_agotados": round((agotados / total) * 100, 1) if total else 0,
            "pct_sellers_terceros": round((terceros / total) * 100, 1) if total else 0,
            "total_sellers": len(conteo_sellers),
            "total_marcas": len(conteo_marcas),
            "total_tiendas": len(conteo_tiendas)
        },
        "participacion_marcas": participacion_marcas,
        "participacion_sellers": participacion_sellers,
        "participacion_tiendas": participacion_tiendas,
        "productos": productos_enriquecidos
    }


def lambda_handler(event, context):
    ahora = datetime.now(PERU_TZ)
    fechas = obtener_fechas_disponibles()
    if not fechas:
        return {"statusCode": 404, "body": "No hay datos crudos en S3 todavia."}

    fecha_hoy = fechas[-1]
    fecha_ayer = fechas[-2] if len(fechas) >= 2 else None

    datos_hoy = leer_categorias_de_fecha(fecha_hoy)
    datos_ayer = leer_categorias_de_fecha(fecha_ayer) if fecha_ayer else {}

    categorias_procesadas = {}
    todos_productos = []

    for slug, items_hoy in datos_hoy.items():
        items_ayer = datos_ayer.get(slug, [])
        cat_info = procesar_categoria(slug, items_hoy, items_ayer)
        categorias_procesadas[slug] = cat_info
        todos_productos.extend(cat_info["productos"])

    top_oportunidades = sorted(todos_productos, key=lambda x: x["score_demanda"], reverse=True)[:15]

    snapshot = {
        "generado_en": ahora.isoformat(),
        "fecha_datos": fecha_hoy,
        "comparado_contra": fecha_ayer,
        "resumen_global": {
            "total_categorias": len(categorias_procesadas),
            "total_productos": len(todos_productos),
            "productos_con_cmr": sum(1 for p in todos_productos if p.get("precio_cmr")),
            "productos_agotados": sum(1 for p in todos_productos if not p.get("disponible", True))
        },
        "radar_oportunidades_globales": top_oportunidades,
        "categorias": categorias_procesadas
    }

    s3.put_object(
        Bucket=BUCKET_NAME,
        Key="processed/dashboard_snapshot.json",
        Body=json.dumps(snapshot, ensure_ascii=False),
        ContentType="application/json"
    )

    return {
        "statusCode": 200,
        "body": {
            "fecha_procesada": fecha_hoy,
            "categorias": list(categorias_procesadas.keys()),
            "total_productos": len(todos_productos),
            "archivo_salida": "processed/dashboard_snapshot.json"
        }
    }
