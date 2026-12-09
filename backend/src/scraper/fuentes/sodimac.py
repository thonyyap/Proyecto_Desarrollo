"""
Conector de Sodimac.com.pe.

Verificado en vivo (diciembre 2026): Sodimac Peru corre sobre la MISMA
plataforma que Falabella (Falabella Retail / businessUnit "falabella"),
con el mismo bloque <script id="__NEXT_DATA__"> y el mismo esquema de
producto (productId, skuId, displayName, prices[], totalReviews, rating...).
La unica diferencia real es la URL: Sodimac usa la ruta en espanol
"/sodimac-pe/buscar" en vez de "/falabella-pe/search".

Por eso este conector simplemente reutiliza toda la logica de falabella.py
y solo cambia BASE_URL y el nombre de tienda/seller por defecto.
"""
from . import falabella
from .common import calcular_mejor_precio_y_descuento, limpiar_numero, producto_base

TIENDA = "sodimac"
BASE_URL = "https://www.sodimac.com.pe/sodimac-pe/buscar"


def _descargar_pagina(busqueda, pagina):
    # Next_Data con la misma forma que Falabella; solo cambia la URL/parametro de ruta.
    url = f"{BASE_URL}?Ntt={busqueda}&page={pagina}"
    headers = {
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "es-PE,es;q=0.9,en;q=0.8",
        "Referer": "https://www.sodimac.com.pe/sodimac-pe",
    }
    from curl_cffi import requests
    from bs4 import BeautifulSoup
    import json

    resp = requests.get(url, headers=headers, impersonate="chrome", timeout=20)
    resp.raise_for_status()
    soup = BeautifulSoup(resp.text, "html.parser")
    script_tag = soup.find("script", id="__NEXT_DATA__")
    if not script_tag:
        return []
    raw_json = json.loads(script_tag.string)
    return falabella._buscar_lista_productos(raw_json)


def buscar(busqueda, pagina=1):
    """Devuelve productos de Sodimac ya normalizados al esquema comun."""
    productos_raw = _descargar_pagina(busqueda, pagina)
    resultado = []
    for i, item in enumerate(productos_raw):
        precios, promos = falabella._extraer_precios_y_promos(item)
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
            "seller": item.get("sellerName", "Sodimac"),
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
