"""
Conector de Promart.pe.

Verificado en vivo (diciembre 2026): a diferencia de Falabella/Sodimac,
Promart corre sobre VTEX y expone una API publica de busqueda que devuelve
JSON directo, sin necesidad de parsear HTML:

    GET https://www.promart.pe/api/catalog_system/pub/products/search/<termino>
        ?O=OrderByScoreDESC&_from=<inicio>&_to=<fin>

Cada producto trae `items[]` (SKUs) y cada item trae `sellers[]` con
`commertialOffer` (Price, ListPrice, AvailableQuantity, IsAvailable). Promart
no maneja "precio Tarjeta CMR" (eso es exclusivo del ecosistema Falabella), asi
que `precio_cmr` siempre queda en None para esta tienda. VTEX tampoco entrega
rating/numero de resenas en este endpoint publico, por lo que esos campos
quedan en None/0 (no se inventan).
"""
from curl_cffi import requests

from .common import calcular_mejor_precio_y_descuento, producto_base

TIENDA = "promart"
BASE_URL = "https://www.promart.pe/api/catalog_system/pub/products/search"
ITEMS_POR_PAGINA = 24


def buscar(busqueda, pagina=1):
    """Devuelve productos de Promart ya normalizados al esquema comun."""
    desde = (pagina - 1) * ITEMS_POR_PAGINA
    hasta = desde + ITEMS_POR_PAGINA - 1
    url = f"{BASE_URL}/{busqueda}?O=OrderByScoreDESC&_from={desde}&_to={hasta}"
    headers = {"Accept": "application/json", "Accept-Language": "es-PE,es;q=0.9"}

    resp = requests.get(url, headers=headers, impersonate="chrome", timeout=20)
    if resp.status_code not in (200, 206):
        resp.raise_for_status()
    productos = resp.json()

    resultado = []
    for i, prod in enumerate(productos):
        items = prod.get("items") or []
        if not items:
            continue
        item = items[0]
        sellers = item.get("sellers") or []
        if not sellers:
            continue
        oferta = sellers[0].get("commertialOffer", {})

        p_lista = oferta.get("ListPrice")
        p_venta = oferta.get("Price")
        mejor, descuento = calcular_mejor_precio_y_descuento(p_lista, p_venta, None)

        p = producto_base(TIENDA, busqueda, i + 1)
        p.update({
            "product_id": str(prod.get("productId", "")),
            "sku_id": str(item.get("itemId", "")),
            "nombre": item.get("nameComplete") or prod.get("productName"),
            "marca": prod.get("brand"),
            "seller": sellers[0].get("sellerName", "Promart"),
            "precio_normal": p_lista,
            "precio_web": p_venta,
            "precio_cmr": None,  # Promart no maneja Tarjeta CMR
            "mejor_precio": mejor,
            "descuento_real_pct": descuento,
            "promociones": [],  # VTEX no entrega badges de campana en este endpoint
            "disponible": bool(oferta.get("IsAvailable", oferta.get("AvailableQuantity", 0) > 0)),
            "rating": None,   # no disponible en el endpoint publico de busqueda de VTEX
            "resenas": 0,     # idem
            "url": prod.get("link"),
        })
        resultado.append(p)
    return resultado
