# Infraestructura (IAM y despliegue)

## `iam/lambda-s3-policy.json`
Política IAM (administrada o en línea) que da a las Lambdas acceso al bucket de datos `falabella-radar-yeison`:
- `s3:ListBucket` sobre el bucket (para que el ETL pueda listar `raw/fecha=.../` con `list_objects_v2`).
- `s3:GetObject` / `s3:PutObject` sobre los objetos del bucket (lectura del `raw/` y escritura de `raw/` y `processed/dashboard_snapshot.json`).

Se adjunta al rol de ejecución tanto de `backend/src/scraper` como de `backend/src/etl`, ya que ambas Lambdas leen/escriben en el mismo bucket.

### ⚠️ Pendiente: permisos de DynamoDB para el scraper
Esta política **solo cubre S3**. La Lambda de `backend/src/scraper/lambda_function.py` también usa DynamoDB (`tabla.scan()` y `tabla.put_item()` sobre `TABLA_CATEGORIAS`), así que su rol de ejecución necesita además algo como:

```json
{
  "Effect": "Allow",
  "Action": [
    "dynamodb:Scan",
    "dynamodb:PutItem"
  ],
  "Resource": "arn:aws:dynamodb:<region>:<account-id>:table/<NOMBRE_TABLA_CATEGORIAS>"
}
```

Reemplaza `<region>`, `<account-id>` y `<NOMBRE_TABLA_CATEGORIAS>` por los valores reales y agrégalo como un statement adicional (o una política separada `lambda-dynamodb-policy.json`) cuando tengas el nombre/ARN definitivo de la tabla.

### Otros permisos base de Lambda
No olvides que el rol de ejecución también necesita la política administrada `AWSLambdaBasicExecutionRole` (o un statement equivalente de `logs:CreateLogGroup` / `logs:CreateLogStream` / `logs:PutLogEvents`) para poder escribir en CloudWatch Logs.

## Pendiente en esta carpeta
- Plantilla de despliegue (SAM `template.yaml`, CloudFormation o Terraform) que cree: el bucket S3, la tabla DynamoDB, las dos funciones Lambda (scraper y ETL), el rol IAM con las políticas de arriba, y la regla de EventBridge que dispare el scraper (y luego el ETL) de forma diaria.
- Definición de la orquestación (Step Functions, o simplemente dos reglas de EventBridge desfasadas: scraper primero, ETL un rato después).
