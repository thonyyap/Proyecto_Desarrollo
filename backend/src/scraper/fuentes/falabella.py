"""
Conector de Falabella.com.pe.

Verificado contra el sitio real: las paginas de busqueda incrustan un bloque
<script id="__NEXT_DATA__"> con el JSON de productos (Next.js). Se extrae con
curl_cffi (para no necesitar navegador) y se busca recursivamente la lista de
productos, en vez de asumir una ruta fija, porque Falabella cambia la forma
exacta del JSON de tanto en tanto.
"""
import json
from bs4 import BeautifulSoup
from curl_cffi import requests

from .common import limpiar_numero, calcular_mejor_precio_y_descuento, producto_base

TIENDA = "falabella"
BASE_URL = "https://www.falabella.com.pe/falabella-pe/search"


def _buscar_lista_productos(data):
    if isinstance(data, dict):
        if "results" in data and isinstance(data["results"], list) and len(data["results"]) > 0:
            primero = data["results"][0]
            if isinstance(primero, dict) and ("displayName" in primero or "productId" in primero):
                return data["results"]
        for value in data.values():
            encontrado = _buscar_lista_productos(value)
            if encontrado:
                return encontrado
    elif isinstance(data, list):
        for item in data:
            encontrado = _buscar_lista_productos(item)
            if encontrado:
                return encontrado
    return []


def _extraer_precios_y_promos(item):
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


def _descargar_pagina(busqueda, pagina):
    url = f"{BASE_URL}?Ntt={busqueda}&page={pagina}"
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
    return _buscar_lista_productos(raw_json)


def buscar(busqueda, pagina=1):
    """Devuelve productos de Falabella ya normalizados al esquema comun."""
    productos_raw = _descargar_pagina(busqueda, pagina)
    resultado = []
    for i, item in enumerate(productos_raw):
        precios, promos = _extraer_precios_y_promos(item)
        p_norm = precios["normal"]
        p_web = precios["internet"] or p_norm
        p_cmr = precios["cmr"]
        mejor, descuento = calcular_mejor_precio_y_descuento(p_norm, p_web, p_cmr)

        p = producto_base(TIENDA, busqueda, i + 1)
        p.update({
            "product_id": str(item.get("productId", "")),
            "sku_id": str(item.get("skuId", "")),
            "nombre": item.get("displayName"),
            "marca": item.get("brand"),
            "seller": item.get("sellerName", "Falabella"),
            "precio_normal": p_norm,
            "precio_web": p_web,
            "precio_cmr": p_cmr,
            "mejor_precio": mejor,
            "descuento_real_pct": descuento,
            "promociones": promos,
            "disponible": not bool(item.get("isOutOfStock", False)),
            "rating": limpiar_numero(item.get("rating")),
            "resenas": limpiar_numero(item.get("totalReviews"), es_entero=True) or 0,
            "url": item.get("url"),
        })
        resultado.append(p)
    return resultado
