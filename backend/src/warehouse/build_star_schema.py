"""
Construye el MODELO ESTRELLA (star schema) del data warehouse de RetailPulse PE
a partir de los JSON crudos que ya escribe el scraper en S3 `raw/`.

Por que un modelo estrella aqui
--------------------------------
El MVP actual (backend/src/etl) guarda un unico documento JSON
(`processed/dashboard_snapshot.json`) pensado para que el dashboard lo lea de
un solo golpe. Eso es perfecto para la vista "hoy vs. ayer", pero es inutil
para preguntas historicas tipo "¿como vario el precio de este SKU en las
ultimas 4 semanas?" o "¿que marca bajo mas sus precios este mes en Sodimac?":
para eso hay que leer y re-sumar TODO el historico de JSON crudos cada vez.

Este modulo resuelve ese pendiente (citado en el informe y en la
presentacion como roadmap de "Parquet + Glue/Athena") transformando el
historico de `raw/` en:

    FACT_PRECIO_DIARIO   (una fila por producto x dia x tienda)
         FK -> DIM_PRODUCTO, DIM_TIENDA, DIM_MARCA, DIM_SELLER, DIM_FECHA

Guardado en Apache Parquet, particionado por fecha, para que Amazon Athena
(o pandas localmente) pueda correr SQL historico sin tener que reprocesar
JSON crudo en cada consulta.

Uso
---
    # Local (para pruebas, sin AWS): lee un directorio de JSON y escribe
    # Parquet en una carpeta local.
    python build_star_schema.py --local-raw ./raw --local-out ./warehouse

    # Lambda / AWS real: lee BUCKET_NAME/raw/ y escribe en
    # BUCKET_NAME/warehouse/ (variables de entorno BUCKET_NAME).
    python build_star_schema.py --fecha 2026-12-08
"""
import argparse
import json
import os
import re
import sys
from datetime import datetime

import pandas as pd

try:
    import boto3
except ImportError:  # el modo --local-raw no necesita boto3
    boto3 = None


# ---------------------------------------------------------------------------
# 1. Lectura de raw/ (local o S3) -> DataFrame "plano" de productos del dia
# ---------------------------------------------------------------------------

def _leer_raw_local(carpeta_fecha):
    """Lee todos los *.json bajo <carpeta_fecha>/tienda=*/categoria=*.json
    (o el layout viejo <carpeta_fecha>/categoria=*.json)."""
    filas = []
    for root, _dirs, files in os.walk(carpeta_fecha):
        for fn in files:
            if not fn.endswith(".json"):
                continue
            ruta = os.path.join(root, fn)
            tienda_match = re.search(r"tienda=([^/\\]+)", ruta)
            tienda_de_ruta = tienda_match.group(1) if tienda_match else None
            with open(ruta, encoding="utf-8") as f:
                productos = json.load(f)
            for p in productos:
                p.setdefault("tienda", tienda_de_ruta or "falabella")
                filas.append(p)
    return filas


def _leer_raw_s3(bucket, fecha_str):
    filas = []
    s3 = boto3.client("s3")
    paginator = s3.get_paginator("list_objects_v2")
    prefijo = f"raw/fecha={fecha_str}/"
    for page in paginator.paginate(Bucket=bucket, Prefix=prefijo):
        for obj in page.get("Contents", []):
            key = obj["Key"]
            if not key.endswith(".json"):
                continue
            tienda_match = re.search(r"tienda=([^/]+)/", key)
            tienda_de_ruta = tienda_match.group(1) if tienda_match else None
            body = s3.get_object(Bucket=bucket, Key=key)["Body"].read().decode("utf-8")
            productos = json.loads(body)
            for p in productos:
                p.setdefault("tienda", tienda_de_ruta or "falabella")
                filas.append(p)
    return filas


# ---------------------------------------------------------------------------
# 2. Construccion de dimensiones y tabla de hechos
# ---------------------------------------------------------------------------

def construir_modelo_estrella(filas, fecha_str):
    if not filas:
        return None
    df = pd.DataFrame(filas)
    df["fecha"] = fecha_str

    # --- DIM_FECHA ---------------------------------------------------------
    dt = datetime.strptime(fecha_str, "%Y-%m-%d")
    dim_fecha = pd.DataFrame([{
        "fecha": fecha_str,
        "anio": dt.year,
        "mes": dt.month,
        "dia": dt.day,
        "dia_semana": dt.strftime("%A"),
        "es_fin_de_semana": dt.weekday() >= 5,
    }])

    # --- DIM_TIENDA ----------------------------------------------------------
    dim_tienda = (
        df[["tienda"]].drop_duplicates().reset_index(drop=True)
        .assign(tienda_id=lambda d: d.index + 1)
    )

    # --- DIM_MARCA -----------------------------------------------------------
    df["marca"] = df["marca"].fillna("Sin marca")
    dim_marca = (
        df[["marca"]].drop_duplicates().reset_index(drop=True)
        .assign(marca_id=lambda d: d.index + 1)
    )

    # --- DIM_SELLER ------------------------------------------------------------
    df["seller"] = df["seller"].fillna("Desconocido")
    dim_seller = (
        df[["seller", "tienda"]].drop_duplicates().reset_index(drop=True)
        .assign(seller_id=lambda d: d.index + 1)
    )

    # --- DIM_PRODUCTO ----------------------------------------------------------
    # La clave natural de un producto es (tienda, sku_id); si no hay sku_id
    # se usa product_id, y en ultimo caso el nombre (algunas tiendas/VTEX no
    # separan product_id de sku_id).
    df["sku_id"] = df["sku_id"].fillna(df["product_id"]).fillna(df["nombre"])
    dim_producto = (
        df[["tienda", "sku_id", "product_id", "nombre", "categoria_busqueda"]]
        .drop_duplicates(subset=["tienda", "sku_id"])
        .reset_index(drop=True)
        .assign(producto_id=lambda d: d.index + 1)
        .rename(columns={"nombre": "nombre_producto"})
    )

    # --- FACT_PRECIO_DIARIO ------------------------------------------------
    hechos = df.merge(dim_producto[["tienda", "sku_id", "producto_id"]], on=["tienda", "sku_id"], how="left")
    hechos = hechos.merge(dim_tienda, on="tienda", how="left")
    hechos = hechos.merge(dim_marca, on="marca", how="left")
    hechos = hechos.merge(dim_seller, on=["seller", "tienda"], how="left")

    columnas_hechos = [
        "fecha", "producto_id", "tienda_id", "marca_id", "seller_id",
        "ranking", "precio_normal", "precio_web", "precio_cmr", "mejor_precio",
        "descuento_real_pct", "disponible", "rating", "resenas",
    ]
    fact_precio_diario = hechos[columnas_hechos].copy()

    return {
        "dim_fecha": dim_fecha,
        "dim_tienda": dim_tienda[["tienda_id", "tienda"]],
        "dim_marca": dim_marca[["marca_id", "marca"]],
        "dim_seller": dim_seller[["seller_id", "seller", "tienda"]],
        "dim_producto": dim_producto[["producto_id", "tienda", "sku_id", "product_id", "nombre_producto", "categoria_busqueda"]],
        "fact_precio_diario": fact_precio_diario,
    }


# ---------------------------------------------------------------------------
# 3. Escritura en Parquet (particionado por fecha para la tabla de hechos)
# ---------------------------------------------------------------------------

def escribir_local(tablas, fecha_str, carpeta_salida):
    for nombre, df in tablas.items():
        if nombre == "fact_precio_diario":
            destino = os.path.join(carpeta_salida, nombre, f"fecha={fecha_str}")
        else:
            destino = os.path.join(carpeta_salida, nombre)
        os.makedirs(destino, exist_ok=True)
        df.to_parquet(os.path.join(destino, "part-0000.parquet"), index=False)
        print(f"  {nombre}: {len(df)} filas -> {destino}")


def escribir_s3(tablas, fecha_str, bucket, prefijo="warehouse"):
    import io
    s3 = boto3.client("s3")
    for nombre, df in tablas.items():
        buf = io.BytesIO()
        df.to_parquet(buf, index=False)
        buf.seek(0)
        if nombre == "fact_precio_diario":
            key = f"{prefijo}/{nombre}/fecha={fecha_str}/part-0000.parquet"
        else:
            # las dimensiones se sobrescriben completas en cada corrida
            # (son pequenas; simplifica no tener que hacer upserts)
            key = f"{prefijo}/{nombre}/part-0000.parquet"
        s3.put_object(Bucket=bucket, Key=key, Body=buf.getvalue())
        print(f"  {nombre}: {len(df)} filas -> s3://{bucket}/{key}")


# ---------------------------------------------------------------------------
# 4. Entradas: CLI local y Lambda
# ---------------------------------------------------------------------------

def main_local(carpeta_raw_fecha, carpeta_salida, fecha_str):
    filas = _leer_raw_local(carpeta_raw_fecha)
    print(f"Leidos {len(filas)} productos de {carpeta_raw_fecha}")
    tablas = construir_modelo_estrella(filas, fecha_str)
    if not tablas:
        print("No hay datos para esa fecha.")
        return
    escribir_local(tablas, fecha_str, carpeta_salida)


def lambda_handler(event, context):
    """Pensado para invocarse DESPUES del ETL diario (backend/src/etl), con
    {"fecha": "AAAA-MM-DD"} o sin argumentos (usa la fecha de hoy, Peru)."""
    from datetime import timezone, timedelta
    bucket = os.environ["BUCKET_NAME"]
    fecha_str = (event or {}).get("fecha")
    if not fecha_str:
        fecha_str = datetime.now(timezone(timedelta(hours=-5))).strftime("%Y-%m-%d")

    filas = _leer_raw_s3(bucket, fecha_str)
    if not filas:
        return {"statusCode": 404, "body": f"No hay datos raw/ para fecha={fecha_str}"}

    tablas = construir_modelo_estrella(filas, fecha_str)
    escribir_s3(tablas, fecha_str, bucket)
    return {"statusCode": 200, "body": {"fecha": fecha_str, "filas_hechos": len(tablas["fact_precio_diario"])}}


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--local-raw", help="Carpeta local con fecha=AAAA-MM-DD/tienda=*/categoria=*.json")
    ap.add_argument("--local-out", default="./warehouse", help="Carpeta local de salida (Parquet)")
    ap.add_argument("--fecha", help="AAAA-MM-DD (si no se da, se intenta inferir de --local-raw o se usa hoy)")
    args = ap.parse_args()

    if args.local_raw:
        fecha = args.fecha or re.search(r"fecha=([\d-]+)", args.local_raw)
        fecha = fecha if isinstance(fecha, str) else (fecha.group(1) if fecha else datetime.now().strftime("%Y-%m-%d"))
        main_local(args.local_raw, args.local_out, fecha)
    else:
        print("Modo AWS: este script tambien se puede desplegar como Lambda")
        print("(usa lambda_handler) o ejecutarse con credenciales de AWS")
        print("configuradas y --fecha para la corrida de un dia puntual.")
        sys.exit(0)
