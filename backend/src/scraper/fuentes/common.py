"""
Utilidades compartidas por los conectores de cada tienda (fuentes/*.py).

Cada conector expone una sola funcion publica:

    def buscar(busqueda: str, pagina: int) -> list[dict]

que devuelve una lista de productos YA NORMALIZADOS con el esquema comun
definido en `PRODUCTO_VACIO`, listo para que el orquestador
(backend/src/scraper/lambda_function.py) lo guarde en S3.

Mantener el esquema comun es lo que permite que el ETL (backend/src/etl)
y el frontend (frontend/index.html) funcionen igual sin importar de que
tienda vino el producto.
"""

PRODUCTO_VACIO = {
    "tienda": None,            # "falabella" | "sodimac" | "promart"
    "fecha_extraccion": None,  # se completa en el orquestador
    "categoria_busqueda": None,
    "ranking": None,
    "product_id": None,
    "sku_id": None,
    "nombre": None,
    "marca": None,
    "seller": None,
    "precio_normal": None,
    "precio_web": None,
    "precio_cmr": None,        # None en tiendas que no tienen Tarjeta CMR (p. ej. Promart)
    "mejor_precio": None,
    "descuento_real_pct": None,
    "promociones": [],
    "disponible": True,
    "rating": None,
    "resenas": None,
    "url": None,
}


def limpiar_numero(valor, es_entero=False):
    """Convierte '1,299.90', 'S/ 199', 199.9, etc. a float/int. None si no se puede."""
    if valor is None:
        return None
    try:
        limpio = str(valor).replace("S/", "").replace(",", "").strip()
        if limpio == "":
            return None
        return int(float(limpio)) if es_entero else round(float(limpio), 2)
    except (ValueError, TypeError):
        return None


def calcular_mejor_precio_y_descuento(p_normal, p_web, p_cmr):
    candidatos = [p for p in [p_normal, p_web, p_cmr] if p is not None]
    mejor = min(candidatos) if candidatos else None
    descuento = (
        round(((p_normal - mejor) / p_normal) * 100, 1)
        if p_normal and mejor and p_normal > mejor
        else 0.0
    )
    return mejor, descuento


def producto_base(tienda, categoria_busqueda, ranking):
    p = dict(PRODUCTO_VACIO)
    p["tienda"] = tienda
    p["categoria_busqueda"] = categoria_busqueda
    p["ranking"] = ranking
    p["promociones"] = []
    return p
