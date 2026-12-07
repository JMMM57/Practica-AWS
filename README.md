# Práctica Integradora: SaaS Seguro y Aplicación PaaS en AWS

Proyecto final de la materia **Infraestructura de Servicios** (Instituto Tecnológico de Morelia). Implementa dos aplicaciones independientes en AWS (`us-east-2`):

1. **Actividad A (`saas-app/`):** Sistema SaaS multi-organización de **Préstamos de Equipos de Laboratorio** desplegado en **Amazon EC2 (IaaS)** con HTTPS (Caddy + Let's Encrypt), archivos estáticos en **Amazon S3 privado + CloudFront (OAC)**, datos transaccionales en **Amazon RDS para PostgreSQL 18** privado con TLS y bitácora de eventos en **Amazon DynamoDB** particionada por organización.
2. **Actividad B (`paas-app/`):** Aplicación independiente sin base de datos (**Calculadora de Tiempos de Entrega**) desplegada en **AWS Elastic Beanstalk (PaaS)** para demostrar el ciclo `v1.0 -> v2.0 -> v1.0`, monitoreo de salud `/health` y medición del tiempo de recuperación.

---

## Estructura del repositorio

```text
.
├── saas-app/                 # Actividad A: SaaS multi-organización (Flask + Gunicorn)
│   ├── app.py                # API REST + Interfaz web + RBAC + Rate Limit + Logs
│   ├── seed.py               # Carga inicial idempotente de organizaciones, usuarios y equipos
│   ├── requirements.txt      # Dependencias Python
│   ├── .env.example          # Plantilla de variables de entorno (sin secretos)
│   ├── static/style.css      # Hoja de estilos distribuida por S3 privado + CloudFront OAC
│   └── sql/
│       ├── 01_roles.sql      # Separación de cuentas SQL (saas_migrator, saas_app, dac_reader)
│       └── 02_schema.sql     # Esquema relacional + permisos de mínimo privilegio
├── paas-app/                 # Actividad B: Calculadora PaaS (Elastic Beanstalk)
│   ├── v1/                   # Versión v1.0 (regla base + /health)
│   └── v2/                   # Versión v2.0 (manejo especial >20kg, tarifa y envío exprés)
├── evidencias/               # Inventarios y salidas de pruebas P01–P11 (sin credenciales)
├── pruebas.md                # Guía operativa para revisión docente, cambio de IP y cierre
├── .gitignore                # Exclusión estricta de secretos, llaves .pem y scripts locales
└── README.md
```

---

## Modelo de datos

### Base relacional — Amazon RDS PostgreSQL (`saasdb`)
Definido en `saas-app/sql/02_schema.sql`:

* `organizations`: catálogo de laboratorios (`Lab-Redes`, `Lab-Electronica`).
* `users`: membresía por `org_id` y rol RBAC restringido (`admin`, `capturista`, `lector`).
* `equipment`: inventario de equipos con unicidad `(org_id, code)` y llave foránea hacia `organizations`.
* `loans`: préstamos relacionados a `equipment` y `organizations`.
* `dac_test`: tabla auxiliar para demostrar control de acceso discrecional (`GRANT` y `REVOKE SELECT`).

**Separación de cuentas SQL (`01_roles.sql`):**
* `saas_migrator`: ejecuta DDL y migraciones en el esquema `public`.
* `saas_app`: cuenta de ejecución usada por la aplicación (solo `SELECT`, `INSERT`, `UPDATE`, `DELETE`; sin permiso de `CREATE TABLE`).
* `dac_reader`: cuenta de verificación DAC sin permisos iniciales.

### Base no relacional — Amazon DynamoDB (`EquipmentEvents`)
* **Clave de partición (`HASH`):** `pk` (String) con formato `ORG#<org_id>`, construida siempre en el servidor a partir de la sesión autenticada.
* **Clave de ordenamiento (`RANGE`):** `sk` (String) con formato `EQ#<equipment_id>#TS#<timestamp_iso>#<hex>`.
* **Patrón de consulta:** historial cronológico inverso por organización (`pk = ORG#<id>`) o por equipo específico (`pk = ORG#<id>` y `begins_with(sk, "EQ#<eq_id>#")`).
* **Política IAM de mínimo privilegio (`ec2-saas-role`):** concede únicamente `dynamodb:PutItem` y `dynamodb:Query` sobre `EquipmentEvents`, bloqueando acciones fuera de alcance como `dynamodb:DeleteItem`.

---

## Instrucciones de despliegue reproducible (sin secretos)

### 1. Requisitos previos
* Cuenta AWS configurada en `us-east-2` con AWS CLI v2 (`aws configure`).
* Python 3, `postgresql-client` y `jq`.

### 2. Despliegue de Actividad A (SaaS en IaaS + servicios administrados)
1. **RDS PostgreSQL privado:** crear instancia `db.t4g.micro` con `PubliclyAccessible=False`, almacenamiento cifrado y Security Group (`rds-saas-sg`) aceptando puerto `5432` únicamente desde el Security Group de EC2.
2. **DynamoDB e IAM:** crear la tabla `EquipmentEvents` (`pk` HASH, `sk` RANGE) y adjuntar a EC2 el rol `ec2-saas-role` con permisos exclusivos de `dynamodb:PutItem` y `dynamodb:Query`.
3. **S3 + CloudFront OAC:** crear dos buckets privados con bloqueo de acceso público y cifrado `AES256` (uno para `style.css` y otro separado para respaldos `pg_dump`). Configurar CloudFront con Origin Access Control (`sigv4`) y política de bucket permitiendo `s3:GetObject` únicamente desde el ARN de la distribución.
4. **EC2 (Ubuntu 24.04):**
   * Restringir SSH (`22`) a la IP administrativa autorizada; habilitar `80` y `443` para HTTPS con Caddy.
   * Descargar el certificado raíz oficial de RDS en `/etc/ssl/certs/rds-global-bundle.pem`.
   * Crear usuario del sistema sin privilegios (`saasapp`, shell `/usr/sbin/nologin`).
   * Copiar `saas-app/.env.example` a `/etc/saas-app.env` (`chmod 640`, `root:saasapp`) y llenar los valores reales fuera del repositorio.
   * Ejecutar `01_roles.sql` (con usuario maestro), `02_schema.sql` (con `saas_migrator`) y `seed.py` (con `saas_app`).
   * Levantar Gunicorn vía `systemd` bajo `saasapp` (`127.0.0.1:8000`) detrás de Caddy con terminación TLS.

### 3. Despliegue de Actividad B (PaaS en Elastic Beanstalk)
1. Comprimir el contenido de `paas-app/v1/` en `paas-v1.zip` y el de `paas-app/v2/` en `paas-v2.zip`.
2. Crear la aplicación `calculadora-entregas-paas` y el entorno de instancia única `calculadora-entregas-env` (`t3.micro`, Amazon Linux 2023 Python 3, health check en `/health`) desplegando `v1.0`.
3. Restringir el puerto `80` del Security Group de la instancia de Beanstalk a la IP autorizada para pruebas temporales.
4. Actualizar el entorno a `v2.0` (`update-environment --version-label v2.0`), verificar el cambio de regla de negocio y restaurar `v1.0` (`update-environment --version-label v1.0`) midiendo el tiempo de recuperación.

---

## Seguridad y pruebas
* Las pruebas de verificación docente (`P01` a `P11`), el ajuste de IP para redes externas y los comandos de retiro final de recursos se encuentran en [`pruebas.md`](pruebas.md).
* Ninguna contraseña real de base de datos, llave privada `.pem` ni credencial de AWS se almacena en este repositorio.