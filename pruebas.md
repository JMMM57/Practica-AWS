# Guía de Revisión Docente en Vivo y Cierre (`pruebas.md`)

> **Orden al llegar al salón del Tec:**
> 1. Conéctate al Wi-Fi del Tec y corre el **Paso 0** (actualiza tu nueva IP en AWS en 10 segundos).
> 2. Verifica el **Paso 1** (comprobar que el SaaS y Elastic Beanstalk respondan).
> 3. Usa el **Paso 2** durante la demo de 5 minutos o cuando el docente elija pruebas en vivo.
> 4. **NO corras el Paso 4 (Cierre)** hasta que el docente haya terminado de evaluarte.

---

## Paso 0 — OBLIGATORIO al conectarte al Wi-Fi del Tec (actualizar tu nueva IP)

Como el acceso SSH a EC2 (puerto 22) y el acceso HTTP temporal a Elastic Beanstalk (puerto 80) están restringidos por IP, al cambiar de red en el Tec debes autorizar tu nueva IP pública. Pega este bloque en WSL:

```bash
NEW_IP=$(curl -s https://checkip.amazonaws.com | tr -d '[:space:]')
echo "Nueva IP detectada: ${NEW_IP}/32"

# 1. Autorizar SSH (puerto 22) en EC2 para tu nueva IP
aws ec2 authorize-security-group-ingress \
  --group-id sg-0845346e7cd6b5d67 \
  --protocol tcp --port 22 --cidr "${NEW_IP}/32" 2>/dev/null || echo "IP ya autorizada en EC2"

# 2. Autorizar HTTP (puerto 80) en Elastic Beanstalk para tu nueva IP
aws ec2 authorize-security-group-ingress \
  --group-id sg-097c195400915da92 \
  --protocol tcp --port 80 --cidr "${NEW_IP}/32" 2>/dev/null || echo "IP ya autorizada en Elastic Beanstalk"

echo "Listo. Ya puedes usar SSH y abrir Elastic Beanstalk desde esta red."
```

*(Nota: si el Wi-Fi del Tec bloqueara conexiones SSH salientes por el puerto 22, comparte internet temporalmente desde tu celular y vuelve a correr este mismo bloque para autorizar la IP de tus datos móviles).*

---

## Paso 1 — Checklist rápido (30 segundos antes de pasar con el docente)

Comprueba en WSL que ambas aplicaciones responden `ok`:

```bash
curl -sS https://3-12-149-24.sslip.io/health && echo ""
curl -sS http://calculadora-entregas-env.eba-pmk7ihsi.us-east-2.elasticbeanstalk.com/health && echo ""
```

Ten estas **3 pestañas listas** en tu navegador:
1. **Ventana normal:** `[https://3-12-149-24.sslip.io](https://3-12-149-24.sslip.io)` — sesión iniciada con `capturista.redes@lab.local` (clave demo: `Lab1234!`).
2. **Ventana de incógnito (`Ctrl + Shift + N`):** `[https://3-12-149-24.sslip.io](https://3-12-149-24.sslip.io)` — sesión iniciada con `capturista.elec@lab.local` (clave demo: `Lab1234!`).
3. **Pestaña adicional:** `[http://calculadora-entregas-env.eba-pmk7ihsi.us-east-2.elasticbeanstalk.com](http://calculadora-entregas-env.eba-pmk7ihsi.us-east-2.elasticbeanstalk.com)` (muestra `v1.0`).

---

## Paso 2 — Comandos para la demostración en vivo (máx. 5 minutos)

### A. Cargar tokens de sesión en WSL (ejecuta esto una sola vez al iniciar)
```bash
SAAS_URL="https://3-12-149-24.sslip.io"
EB_URL="http://calculadora-entregas-env.eba-pmk7ihsi.us-east-2.elasticbeanstalk.com"

get_tok() {
  curl -sS -X POST "${SAAS_URL}/api/login" -H "Content-Type: application/json" \
    -d "{\"email\":\"$1\",\"password\":\"Lab1234!\"}" | jq -r '.token'
}

TOK_CAP_A=$(get_tok "capturista.redes@lab.local")
TOK_LEC_A=$(get_tok "lector.redes@lab.local")
TOK_CAP_B=$(get_tok "capturista.elec@lab.local")
TOK_ADM_B=$(get_tok "admin.elec@lab.local")
echo "Tokens cargados correctamente."
```

### B. Operación permitida en vivo — `P01` (PostgreSQL + DynamoDB)
```bash
# Crear equipo nuevo en Org A (Lab-Redes)
RESP=$(curl -sS -X POST "${SAAS_URL}/api/equipment" \
  -H "Authorization: Bearer ${TOK_CAP_A}" -H "Content-Type: application/json" \
  -d "{\"code\":\"DEMO-$(date +%H%M%S)\",\"name\":\"Equipo Demo Vivo\",\"category\":\"Redes\",\"status\":\"disponible\"}")
echo "$RESP" | jq .
EQ_ID=$(echo "$RESP" | jq -r '.item.id')
REQ_ID=$(echo "$RESP" | jq -r '.request_id')

# Ver evento guardado automáticamente en DynamoDB (pk=ORG#1)
curl -sS -H "Authorization: Bearer ${TOK_CAP_A}" "${SAAS_URL}/api/equipment/${EQ_ID}/events" | jq .
```

### C. Operaciones denegadas en vivo — `P02` (RBAC), `P03` (Aislamiento) y `P04` (Sin sesión / SQLi)
```bash
# P02: Lector de Org A intenta modificar -> debe devolver HTTP 403
curl -sS -w "\nHTTP: %{http_code}\n" -X PUT "${SAAS_URL}/api/equipment/${EQ_ID}" \
  -H "Authorization: Bearer ${TOK_LEC_A}" -H "Content-Type: application/json" \
  -d '{"name":"Hack","category":"Redes","status":"prestado"}'

# P03: Admin de Org B intenta leer historial del equipo de Org A -> debe devolver HTTP 404
curl -sS -w "\nHTTP: %{http_code}\n" \
  -H "Authorization: Bearer ${TOK_ADM_B}" "${SAAS_URL}/api/equipment/${EQ_ID}/events"

# P04: Sin sesión (HTTP 401) e intento de inyección SQL (HTTP 400)
curl -sS -w "\nHTTP: %{http_code}\n" "${SAAS_URL}/api/equipment"
curl -sS -w "\nHTTP: %{http_code}\n" -X POST "${SAAS_URL}/api/equipment" \
  -H "Authorization: Bearer ${TOK_CAP_A}" -H "Content-Type: application/json" \
  -d '{"code":"BAD; DROP TABLE equipment;--","name":"X","category":"Redes","status":"invalido"}'
```

### D. CloudFront OAC vs S3 directo — `P05`
```bash
# Vía CloudFront HTTPS -> HTTP/2 200
curl -sS -I "https://d2hd275yi48huq.cloudfront.net/style.css" | head -n 4

# Directo a S3 anónimo -> HTTP/1.1 403 Forbidden
curl -sS -I "https://saas-static-440427555438.s3.us-east-2.amazonaws.com/style.css" | head -n 4
```

### E. Seguridad en RDS PostgreSQL — `P06` (TLS) y `P07` (sin `CREATE TABLE`)
*(Lee las variables directamente de `/etc/saas-app.env` dentro de EC2, sin exponer contraseñas en este archivo).*

```bash
# P06: Verificar conexión cifrada TLSv1.3 desde EC2
ssh -i ~/.ssh/saas-ec2-key.pem ubuntu@3.12.149.24 'sudo bash -s' << 'EOF'
source /etc/saas-app.env
PGSSLMODE=verify-full PGSSLROOTCERT="$DB_SSLROOTCERT" PGPASSWORD="$DB_PASSWORD" \
  psql -h "$DB_HOST" -U "$DB_USER" -d "$DB_NAME" \
  -c "SELECT ssl, version, cipher FROM pg_stat_ssl WHERE pid = pg_backend_pid();"
EOF

# P07: Verificar que la cuenta de ejecución saas_app no puede crear tablas -> permission denied
ssh -i ~/.ssh/saas-ec2-key.pem ubuntu@3.12.149.24 'sudo bash -s' << 'EOF'
source /etc/saas-app.env
PGSSLMODE=verify-full PGSSLROOTCERT="$DB_SSLROOTCERT" PGPASSWORD="$DB_PASSWORD" \
  psql -h "$DB_HOST" -U "$DB_USER" -d "$DB_NAME" \
  -c "CREATE TABLE test_fail(id int);"
EOF
```

### F. Permisos mínimos en DynamoDB — `P08` (`Query` permitido vs `DeleteItem` denegado)
```bash
ssh -i ~/.ssh/saas-ec2-key.pem ubuntu@3.12.149.24 "/opt/saas-app/venv/bin/python -c '
import boto3
from boto3.dynamodb.conditions import Key
from botocore.exceptions import ClientError
t = boto3.resource(\"dynamodb\", region_name=\"us-east-2\").Table(\"EquipmentEvents\")
print(\"Query OK ->\", len(t.query(KeyConditionExpression=Key(\"pk\").eq(\"ORG#1\"), Limit=2)[\"Items\"]), \"items\")
try:
    t.delete_item(Key={\"pk\":\"ORG#1\",\"sk\":\"X\"})
except ClientError as e:
    print(\"DeleteItem bloqueado ->\", e.response[\"Error\"][\"Code\"])
'"
```

### G. Elastic Beanstalk en vivo — `P09` (publicar `v2.0` y restaurar `v1.0`)
```bash
# 1. Probar versión actual (v1.0 -> 3 días)
curl -sS -X POST "${EB_URL}/api/calculate" -H "Content-Type: application/json" -d '{"distance_km":600,"weight_kg":25}' && echo ""

# 2. Actualizar a v2.0 (~30 s)
aws elasticbeanstalk update-environment --application-name calculadora-entregas-paas --environment-name calculadora-entregas-env --version-label v2.0 >/dev/null
aws elasticbeanstalk wait environment-updated --application-name calculadora-entregas-paas --environment-name calculadora-entregas-env
curl -sS -X POST "${EB_URL}/api/calculate" -H "Content-Type: application/json" -d '{"distance_km":600,"weight_kg":25}' && echo ""

# 3. Restaurar v1.0 midiendo segundos de recuperación (~30 s)
T0=$(date +%s)
aws elasticbeanstalk update-environment --application-name calculadora-entregas-paas --environment-name calculadora-entregas-env --version-label v1.0 >/dev/null
aws elasticbeanstalk wait environment-updated --application-name calculadora-entregas-paas --environment-name calculadora-entregas-env
echo "Rollback completado en $(( $(date +%s) - T0 )) segundos"
curl -sS -X POST "${EB_URL}/api/calculate" -H "Content-Type: application/json" -d '{"distance_km":600,"weight_kg":25}' && echo ""
```

### H. Logs de aplicación + CloudTrail — `P10`
```bash
# Rastrear el REQ_ID del equipo creado en la demo (sin secretos)
ssh -i ~/.ssh/saas-ec2-key.pem ubuntu@3.12.149.24 "sudo journalctl -u saas-app --no-pager | grep '${REQ_ID}'"

# Mostrar cambios administrativos registrados en CloudTrail
aws cloudtrail lookup-events --region us-east-2 \
  --lookup-attributes AttributeKey=ReadOnly,AttributeValue=false --max-results 5 \
  --query "Events[].{Fecha:EventTime,Evento:EventName,Usuario:Username}" --output table
```

---

## Paso 3 — Puntos clave para preguntas de la revisión

* **¿Por qué un Administrador de su organización sigue sin acceso a los datos de otra?**
  Porque operan **4 capas separadas**: (1) **Rol de aplicación (RBAC)** define qué acción puede hacer (`admin` gestiona miembros/roles), no sobre qué clientes; (2) **Ámbito de organización (Tenant)** toma el `org_id` desde la sesión en PostgreSQL y lo inyecta en cada `WHERE org_id = %s` y en cada `pk = ORG#<org_id>` de DynamoDB; (3) **Privilegios SQL** limitan la app a la cuenta `saas_app` (sin `CREATE` ni superusuario); (4) **Permisos IAM** pertenecen a la instancia EC2 para hablar con DynamoDB, nunca a un usuario final del SaaS.
* **Diferencia entre EC2 (IaaS) y Elastic Beanstalk (PaaS):**
  En EC2 se administró Linux, usuario `saasapp`, entorno virtual, Gunicorn, `systemd`, Caddy HTTPS y firewall manualmente; en Elastic Beanstalk AWS gestionó el aprovisionamiento, Auto Scaling, plataforma Python 3.15, salud mejorada (`Enhanced Health`) y rollback en ~32 segundos.
* **Diferencia entre MAC (SELinux), DAC y RBAC:**
  En **MAC** una política central del sistema operativo bloquea accesos por etiqueta de contexto (por ejemplo, SELinux impide que `httpd_t` lea un archivo `user_home_t` aunque tenga permisos UNIX `0644`); en **DAC** el propietario concede y revoca permisos (`GRANT`/`REVOKE SELECT`); en **RBAC** los permisos se asignan a roles (`admin`, `capturista`, `lector`).

---

## Paso 4 — CIERRE Y ELIMINACIÓN DE RECURSOS (EJECUTAR SOLO DESPUÉS DE LA REVISIÓN)

> **ADVERTENCIA:** Ejecuta esto únicamente cuando el docente ya haya calificado tu revisión. Retira todos los recursos del laboratorio, incluidos los aprovisionados automáticamente por Elastic Beanstalk.

```bash
set -e
REGION="us-east-2"

echo "=== 1/7 Eliminando entorno y aplicacion de Elastic Beanstalk ==="
aws elasticbeanstalk terminate-environment --environment-name calculadora-entregas-env --region "$REGION" >/dev/null || true
echo "Esperando a que Elastic Beanstalk retire su EC2, Auto Scaling y SG (~2 min)..."
aws elasticbeanstalk wait environment-terminated --environment-names calculadora-entregas-env --region "$REGION" || true
aws elasticbeanstalk delete-application --application-name calculadora-entregas-paas --terminate-env-by-force --region "$REGION" || true

echo "=== 2/7 Terminando instancia EC2 del SaaS ==="
aws ec2 terminate-instances --instance-ids i-0caa51bb42f793cb6 --region "$REGION" >/dev/null || true
aws ec2 wait instance-terminated --instance-ids i-0caa51bb42f793cb6 --region "$REGION" || true
aws ec2 delete-key-pair --key-name saas-ec2-key --region "$REGION" || true

echo "=== 3/7 Eliminando RDS PostgreSQL (sin snapshot final) ==="
aws rds delete-db-instance --db-instance-identifier saas-lab-db --skip-final-snapshot --delete-automated-backups --region "$REGION" >/dev/null || true

echo "=== 4/7 Eliminando tabla DynamoDB ==="
aws dynamodb delete-table --table-name EquipmentEvents --region "$REGION" >/dev/null || true

echo "=== 5/7 Deshabilitando y eliminando CloudFront + OAC ==="
CF_ID="EWWE9W014P1JW"
ETAG=$(aws cloudfront get-distribution-config --id "$CF_ID" --query "ETag" --output text)
aws cloudfront get-distribution-config --id "$CF_ID" --query "DistributionConfig" --output json \
  | jq '.Enabled = false' > /tmp/cf-disable.json
aws cloudfront update-distribution --id "$CF_ID" --if-match "$ETAG" --distribution-config file:///tmp/cf-disable.json >/dev/null
echo "Esperando a que CloudFront pase a estado deshabilitado (~3 min)..."
aws cloudfront wait distribution-deployed --id "$CF_ID"
ETAG2=$(aws cloudfront get-distribution-config --id "$CF_ID" --query "ETag" --output text)
aws cloudfront delete-distribution --id "$CF_ID" --if-match "$ETAG2"
OAC_ETAG=$(aws cloudfront get-origin-access-control --id E38ENUZGNACG5L --query "ETag" --output text)
aws cloudfront delete-origin-access-control --id E38ENUZGNACG5L --if-match "$OAC_ETAG"

echo "=== 6/7 Vaciando y eliminando los 3 buckets S3 ==="
for B in saas-static-440427555438 saas-backups-440427555438 elasticbeanstalk-us-east-2-440427555438; do
  aws s3 rm "s3://${B}" --recursive || true
  aws s3api delete-bucket --bucket "$B" --region "$REGION" || true
done

echo "=== 7/7 Limpiando Security Groups y roles IAM del laboratorio ==="
aws ec2 delete-security-group --group-id sg-0845346e7cd6b5d67 --region "$REGION" 2>/dev/null || true
aws iam remove-role-from-instance-profile --instance-profile-name ec2-saas-profile --role-name ec2-saas-role || true
aws iam delete-instance-profile --instance-profile-name ec2-saas-profile || true
aws iam delete-role-policy --role-name ec2-saas-role --policy-name DynamoDBSaasMinPriv || true
aws iam delete-role --role-name ec2-saas-role || true

echo "=== VERIFICACION FINAL DE RECURSOS ACTIVOS ==="
aws ec2 describe-instances --filters "Name=instance-state-name,Values=running,pending" --query "Reservations[].Instances[].InstanceId" --output text
aws rds describe-db-instances --query "DBInstances[].{ID:DBInstanceIdentifier,Estado:DBInstanceStatus}" --output table || true
aws dynamodb list-tables --region "$REGION" --output table
aws s3 ls
```

*(Espera unos 5 minutos a que RDS termine de borrarse, elimina el Security Group restante `sg-0a1f979e8b93b6f34` en EC2 -> Security Groups, borra tu clave de acceso de `admin-lab` en IAM si ya no la usarás y toma la captura final de **Facturación y créditos** para cerrar la sección 6.2 del informe).*