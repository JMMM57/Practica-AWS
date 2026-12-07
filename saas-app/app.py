import logging
import os
import re
import uuid
from datetime import datetime, timezone
from functools import wraps

import boto3
from boto3.dynamodb.conditions import Key
from flask import Flask, g, jsonify, redirect, render_template_string, request, session, url_for
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer
import psycopg2
from psycopg2.extras import RealDictCursor
from werkzeug.middleware.proxy_fix import ProxyFix
from werkzeug.security import check_password_hash, generate_password_hash

# Configuracion base y encabezados de proxy (Caddy HTTPS)
app = Flask(__name__)
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)
app.secret_key = os.environ["FLASK_SECRET_KEY"]
app.config.update(
    SESSION_COOKIE_SECURE=True,
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
)

CLOUDFRONT_URL = os.environ["CLOUDFRONT_URL"].rstrip("/")
AWS_REGION = os.environ.get("AWS_REGION", "us-east-2")
DYNAMODB_TABLE = os.environ.get("DYNAMODB_TABLE", "EquipmentEvents")

# Serializador para tokens Bearer en pruebas de API
token_serializer = URLSafeTimedSerializer(app.secret_key)

# Limite de solicitudes para proteger disponibilidad
limiter = Limiter(
    key_func=get_remote_address,
    app=app,
    default_limits=["60 per minute"],
    storage_uri="memory://",
)

# Registros estructurados sin secretos
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger("saas-app")

# Cliente DynamoDB usando el rol IAM de la instancia EC2
dynamodb = boto3.resource("dynamodb", region_name=AWS_REGION)
events_table = dynamodb.Table(DYNAMODB_TABLE)

ALLOWED_STATUSES = {"disponible", "prestado", "mantenimiento"}
ALLOWED_ROLES = {"admin", "capturista", "lector"}
CODE_RE = re.compile(r"^[A-Za-z0-9_-]{3,40}$")
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def get_db():
    """Abre conexion TLS verificada a PostgreSQL usando la cuenta de ejecucion."""
    if "db" not in g:
        g.db = psycopg2.connect(
            host=os.environ["DB_HOST"],
            port=int(os.environ.get("DB_PORT", "5432")),
            dbname=os.environ["DB_NAME"],
            user=os.environ["DB_USER"],
            password=os.environ["DB_PASSWORD"],
            sslmode="verify-full",
            sslrootcert=os.environ["DB_SSLROOTCERT"],
        )
    return g.db


@app.teardown_appcontext
def close_db(_exc):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def log_org_event(org_id: int, equipment_id: int, action: str, actor_email: str, details: str):
    """Guarda evento en DynamoDB usando la clave de particion derivada en el servidor."""
    now = datetime.now(timezone.utc).isoformat()
    events_table.put_item(
        Item={
            "pk": f"ORG#{org_id}",
            "sk": f"EQ#{equipment_id}#TS#{now}#{uuid.uuid4().hex[:6]}",
            "equipment_id": str(equipment_id),
            "action": action,
            "actor_email": actor_email,
            "details": details,
            "created_at": now,
        }
    )


def get_authenticated_user():
    """Resuelve usuario, organizacion y rol directamente desde PostgreSQL (nunca desde el cliente)."""
    user_id = None
    auth_header = request.headers.get("Authorization", "")
    if auth_header.startswith("Bearer "):
        token = auth_header[7:].strip()
        try:
            payload = token_serializer.loads(token, max_age=86400)
            user_id = payload.get("user_id")
        except (BadSignature, SignatureExpired):
            return None
    elif session.get("user_id"):
        user_id = session.get("user_id")

    if not user_id:
        return None

    with get_db().cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(
            """SELECT u.id, u.org_id, u.email, u.full_name, u.role, o.name AS org_name, o.slug AS org_slug
               FROM users u
               JOIN organizations o ON o.id = u.org_id
               WHERE u.id = %s""",
            (user_id,),
        )
        return cur.fetchone()


@app.before_request
def attach_request_context():
    g.request_id = str(uuid.uuid4())
    g.user = None if request.path == "/health" else get_authenticated_user()


@app.after_request
def log_request(response):
    response.headers["X-Request-ID"] = g.get("request_id", "-")
    user = g.get("user")
    actor = f"user={user['id']} org={user['org_id']} role={user['role']}" if user else "anon"
    logger.info(
        "request_id=%s method=%s path=%s status=%s ip=%s %s",
        g.get("request_id", "-"),
        request.method,
        request.path,
        response.status_code,
        request.remote_addr,
        actor,
    )
    return response


@app.errorhandler(429)
def handle_rate_limit(_err):
    return jsonify({"error": "Limite de solicitudes excedido", "request_id": g.get("request_id")}), 429


def api_auth_required(roles=None):
    """Decorador de autenticacion y autorizacion RBAC para rutas de API."""
    def decorator(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            if not g.user:
                return jsonify({"error": "Autenticacion requerida", "request_id": g.request_id}), 401
            if roles and g.user["role"] not in roles:
                return jsonify(
                    {
                        "error": f"Rol '{g.user['role']}' sin permiso para esta operacion",
                        "request_id": g.request_id,
                    }
                ), 403
            return fn(*args, **kwargs)
        return wrapper
    return decorator


# ==================== SALUD Y AUTENTICACION ====================

@app.get("/health")
@limiter.exempt
def health():
    return jsonify({"status": "ok", "service": "lab-loans-saas"}), 200


@app.post("/api/login")
@limiter.limit("10 per minute")
def api_login():
    data = request.get_json(silent=True) or {}
    email = (data.get("email") or "").strip().lower()
    password = data.get("password") or ""
    if not email or not password:
        return jsonify({"error": "Correo y contrasena requeridos"}), 400

    with get_db().cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(
            """SELECT u.id, u.org_id, u.email, u.full_name, u.password_hash, u.role, o.name AS org_name
               FROM users u JOIN organizations o ON o.id = u.org_id
               WHERE u.email = %s""",
            (email,),
        )
        user = cur.fetchone()

    if not user or not check_password_hash(user["password_hash"], password):
        return jsonify({"error": "Credenciales invalidas"}), 401

    token = token_serializer.dumps({"user_id": user["id"]})
    return jsonify(
        {
            "token": token,
            "user": {
                "id": user["id"],
                "email": user["email"],
                "full_name": user["full_name"],
                "role": user["role"],
                "org_id": user["org_id"],
                "org_name": user["org_name"],
            },
            "request_id": g.request_id,
        }
    ), 200


# ==================== API REST MULTI-ORGANIZACION ====================
# Convencion documentada: acceso a un recurso de otra organizacion devuelve 404 para no filtrar existencia.

@app.get("/api/equipment")
@api_auth_required()
def list_equipment():
    with get_db().cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(
            """SELECT id, org_id, code, name, category, status, created_at
               FROM equipment WHERE org_id = %s ORDER BY id DESC""",
            (g.user["org_id"],),
        )
        rows = cur.fetchall()
    return jsonify({"organization": g.user["org_name"], "items": rows, "request_id": g.request_id}), 200


@app.get("/api/equipment/<int:eq_id>")
@api_auth_required()
def get_equipment(eq_id):
    with get_db().cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(
            "SELECT id, org_id, code, name, category, status, created_at FROM equipment WHERE id = %s AND org_id = %s",
            (eq_id, g.user["org_id"]),
        )
        row = cur.fetchone()
    if not row:
        return jsonify({"error": "Equipo no encontrado en tu organizacion", "request_id": g.request_id}), 404
    return jsonify({"item": row, "request_id": g.request_id}), 200


@app.post("/api/equipment")
@api_auth_required(roles={"capturista"})
def create_equipment():
    data = request.get_json(silent=True) or {}
    code = (data.get("code") or "").strip()
    name = (data.get("name") or "").strip()
    category = (data.get("category") or "").strip()
    status = (data.get("status") or "disponible").strip().lower()

    if not CODE_RE.match(code):
        return jsonify({"error": "Codigo invalido (usa 3-40 caracteres alfanumericos o guiones)"}), 400
    if not (2 <= len(name) <= 120) or not (2 <= len(category) <= 60):
        return jsonify({"error": "Nombre y categoria son obligatorios (2-120 y 2-60 caracteres)"}), 400
    if status not in ALLOWED_STATUSES:
        return jsonify({"error": f"Estado invalido. Valores permitidos: {sorted(ALLOWED_STATUSES)}"}), 400

    conn = get_db()
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                """INSERT INTO equipment (org_id, code, name, category, status)
                   VALUES (%s, %s, %s, %s, %s)
                   RETURNING id, org_id, code, name, category, status, created_at""",
                (g.user["org_id"], code, name, category, status),
            )
            item = cur.fetchone()
        conn.commit()
    except psycopg2.errors.UniqueViolation:
        conn.rollback()
        return jsonify({"error": "Ya existe un equipo con ese codigo en tu organizacion"}), 409

    log_org_event(g.user["org_id"], item["id"], "EQUIPMENT_CREATED", g.user["email"], f"Alta de {code} - {name}")
    return jsonify({"item": item, "request_id": g.request_id}), 201


@app.put("/api/equipment/<int:eq_id>")
@api_auth_required(roles={"capturista"})
def update_equipment(eq_id):
    data = request.get_json(silent=True) or {}
    name = (data.get("name") or "").strip()
    category = (data.get("category") or "").strip()
    status = (data.get("status") or "").strip().lower()

    if not (2 <= len(name) <= 120) or not (2 <= len(category) <= 60) or status not in ALLOWED_STATUSES:
        return jsonify({"error": "Datos invalidos para actualizar equipo"}), 400

    conn = get_db()
    with conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(
            """UPDATE equipment
               SET name = %s, category = %s, status = %s
               WHERE id = %s AND org_id = %s
               RETURNING id, org_id, code, name, category, status, created_at""",
            (name, category, status, eq_id, g.user["org_id"]),
        )
        item = cur.fetchone()
    if not item:
        conn.rollback()
        return jsonify({"error": "Equipo no encontrado en tu organizacion", "request_id": g.request_id}), 404
    conn.commit()

    log_org_event(g.user["org_id"], item["id"], "EQUIPMENT_UPDATED", g.user["email"], f"Estado={status}, Nombre={name}")
    return jsonify({"item": item, "request_id": g.request_id}), 200


@app.delete("/api/equipment/<int:eq_id>")
@api_auth_required(roles={"capturista"})
def delete_equipment(eq_id):
    conn = get_db()
    with conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(
            "DELETE FROM equipment WHERE id = %s AND org_id = %s RETURNING id, code",
            (eq_id, g.user["org_id"]),
        )
        deleted = cur.fetchone()
    if not deleted:
        conn.rollback()
        return jsonify({"error": "Equipo no encontrado en tu organizacion", "request_id": g.request_id}), 404
    conn.commit()

    log_org_event(g.user["org_id"], deleted["id"], "EQUIPMENT_DELETED", g.user["email"], f"Baja de {deleted['code']}")
    return jsonify({"deleted_id": deleted["id"], "request_id": g.request_id}), 200


@app.get("/api/loans")
@api_auth_required()
def list_loans():
    with get_db().cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(
            """SELECT l.id, l.equipment_id, e.code AS equipment_code, e.name AS equipment_name,
                      l.borrower_name, l.status, l.loaned_at, l.returned_at
               FROM loans l
               JOIN equipment e ON e.id = l.equipment_id
               WHERE l.org_id = %s
               ORDER BY l.id DESC""",
            (g.user["org_id"],),
        )
        rows = cur.fetchall()
    return jsonify({"items": rows, "request_id": g.request_id}), 200


@app.post("/api/loans")
@api_auth_required(roles={"capturista"})
def create_loan():
    data = request.get_json(silent=True) or {}
    borrower = (data.get("borrower_name") or "").strip()
    try:
        eq_id = int(data.get("equipment_id"))
    except (TypeError, ValueError):
        return jsonify({"error": "equipment_id debe ser un entero valido"}), 400

    if not (2 <= len(borrower) <= 120):
        return jsonify({"error": "Nombre del solicitante invalido"}), 400

    conn = get_db()
    with conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(
            "SELECT id, code, status FROM equipment WHERE id = %s AND org_id = %s",
            (eq_id, g.user["org_id"]),
        )
        eq = cur.fetchone()
        if not eq:
            return jsonify({"error": "Equipo no encontrado en tu organizacion"}), 404
        if eq["status"] != "disponible":
            return jsonify({"error": "El equipo no esta disponible para prestamo"}), 400

        cur.execute(
            """INSERT INTO loans (org_id, equipment_id, borrower_name, status)
               VALUES (%s, %s, %s, 'activo') RETURNING id, equipment_id, borrower_name, status, loaned_at""",
            (g.user["org_id"], eq_id, borrower),
        )
        loan = cur.fetchone()
        cur.execute("UPDATE equipment SET status = 'prestado' WHERE id = %s AND org_id = %s", (eq_id, g.user["org_id"]))
    conn.commit()

    log_org_event(g.user["org_id"], eq_id, "LOAN_CREATED", g.user["email"], f"Prestamo #{loan['id']} a {borrower}")
    return jsonify({"item": loan, "request_id": g.request_id}), 201


@app.get("/api/events")
@api_auth_required()
def list_events():
    pk = f"ORG#{g.user['org_id']}"
    resp = events_table.query(
        KeyConditionExpression=Key("pk").eq(pk),
        ScanIndexForward=False,
        Limit=30,
    )
    return jsonify({"organization": g.user["org_name"], "events": resp.get("Items", []), "request_id": g.request_id}), 200


@app.get("/api/equipment/<int:eq_id>/events")
@api_auth_required()
def list_equipment_events(eq_id):
    # Verificar primero en PostgreSQL que el equipo pertenece a la organizacion autenticada
    with get_db().cursor() as cur:
        cur.execute("SELECT 1 FROM equipment WHERE id = %s AND org_id = %s", (eq_id, g.user["org_id"]))
        if not cur.fetchone():
            return jsonify({"error": "Equipo no encontrado en tu organizacion", "request_id": g.request_id}), 404

    pk = f"ORG#{g.user['org_id']}"
    resp = events_table.query(
        KeyConditionExpression=Key("pk").eq(pk) & Key("sk").begins_with(f"EQ#{eq_id}#"),
        ScanIndexForward=False,
        Limit=20,
    )
    return jsonify({"equipment_id": eq_id, "events": resp.get("Items", []), "request_id": g.request_id}), 200


@app.get("/api/members")
@api_auth_required(roles={"admin"})
def list_members():
    with get_db().cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(
            "SELECT id, email, full_name, role, created_at FROM users WHERE org_id = %s ORDER BY id",
            (g.user["org_id"],),
        )
        rows = cur.fetchall()
    return jsonify({"members": rows, "request_id": g.request_id}), 200


@app.post("/api/members")
@api_auth_required(roles={"admin"})
def create_member():
    data = request.get_json(silent=True) or {}
    email = (data.get("email") or "").strip().lower()
    full_name = (data.get("full_name") or "").strip()
    role = (data.get("role") or "").strip().lower()
    password = data.get("password") or ""

    if not EMAIL_RE.match(email) or not (2 <= len(full_name) <= 120) or role not in ALLOWED_ROLES or len(password) < 8:
        return jsonify({"error": "Datos invalidos (email, nombre, rol valido y contrasena >= 8 caracteres)"}), 400

    conn = get_db()
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                """INSERT INTO users (org_id, email, full_name, password_hash, role)
                   VALUES (%s, %s, %s, %s, %s) RETURNING id, email, full_name, role""",
                (g.user["org_id"], email, full_name, generate_password_hash(password), role),
            )
            member = cur.fetchone()
        conn.commit()
    except psycopg2.errors.UniqueViolation:
        conn.rollback()
        return jsonify({"error": "Ese correo ya esta registrado"}), 409

    return jsonify({"member": member, "request_id": g.request_id}), 201


@app.put("/api/members/<int:member_id>/role")
@api_auth_required(roles={"admin"})
def update_member_role(member_id):
    data = request.get_json(silent=True) or {}
    role = (data.get("role") or "").strip().lower()
    if role not in ALLOWED_ROLES:
        return jsonify({"error": "Rol invalido"}), 400

    conn = get_db()
    with conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(
            "UPDATE users SET role = %s WHERE id = %s AND org_id = %s RETURNING id, email, full_name, role",
            (role, member_id, g.user["org_id"]),
        )
        updated = cur.fetchone()
    if not updated:
        conn.rollback()
        return jsonify({"error": "Miembro no encontrado en tu organizacion"}), 404
    conn.commit()
    return jsonify({"member": updated, "request_id": g.request_id}), 200


# ==================== INTERFAZ WEB (CARGA CSS DESDE CLOUDFRONT OAC) ====================

LOGIN_HTML = """<!doctype html>
<html lang="es">
<head>
  <meta charset="utf-8"><title>Prestamos SaaS - Acceso</title>
  <link rel="stylesheet" href="{{ cf }}/style.css">
</head>
<body>
  <div class="container" style="max-width:480px;">
    <header><h2>SaaS Prestamos de Laboratorio</h2><span class="badge">HTTPS + Multi-Org</span></header>
    {% if error %}<div class="alert">{{ error }}</div>{% endif %}
    <form method="post" action="/login" style="flex-direction:column;">
      <input type="email" name="email" placeholder="Correo (ej. capturista.redes@lab.local)" required>
      <input type="password" name="password" placeholder="Contrasena" required>
      <button type="submit">Iniciar sesion</button>
    </form>
    <p style="font-size:.85rem;color:#475569;">
      <strong>Cuentas demo (clave: Lab1234!):</strong><br>
      Org A (Lab-Redes): admin.redes@lab.local | capturista.redes@lab.local | lector.redes@lab.local<br>
      Org B (Lab-Electronica): admin.elec@lab.local | capturista.elec@lab.local | lector.elec@lab.local
    </p>
  </div>
</body>
</html>"""

DASHBOARD_HTML = """<!doctype html>
<html lang="es">
<head>
  <meta charset="utf-8"><title>{{ user.org_name }} - Prestamos SaaS</title>
  <link rel="stylesheet" href="{{ cf }}/style.css">
</head>
<body>
  <div class="container">
    <header>
      <div>
        <h2 style="margin:0;">{{ user.org_name }}</h2>
        <small>{{ user.full_name }} ({{ user.email }})</small>
      </div>
      <div>
        <span class="badge">Rol: {{ user.role }}</span>
        <form method="post" action="/logout" style="display:inline;margin-left:8px;">
          <button type="submit" class="btn-danger">Salir</button>
        </form>
      </div>
    </header>

    {% if msg %}<div class="alert" style="background:#dcfce7;color:#166534;">{{ msg }}</div>{% endif %}
    {% if err %}<div class="alert">{{ err }}</div>{% endif %}

    <h3>Equipos de {{ user.org_name }} (PostgreSQL RDS)</h3>
    {% if user.role == 'capturista' %}
    <form method="post" action="/ui/equipment">
      <input name="code" placeholder="Codigo (ej. RED-010)" required>
      <input name="name" placeholder="Nombre del equipo" required>
      <input name="category" placeholder="Categoria" required>
      <button type="submit">Registrar equipo</button>
    </form>
    {% endif %}
    <table>
      <tr><th>ID</th><th>Codigo</th><th>Nombre</th><th>Categoria</th><th>Estado</th></tr>
      {% for e in equipment %}
      <tr><td>{{ e.id }}</td><td>{{ e.code }}</td><td>{{ e.name }}</td><td>{{ e.category }}</td><td>{{ e.status }}</td></tr>
      {% endfor %}
    </table>

    <h3>Prestamos activos</h3>
    {% if user.role == 'capturista' %}
    <form method="post" action="/ui/loans">
      <select name="equipment_id" required>
        {% for e in equipment %}{% if e.status == 'disponible' %}
          <option value="{{ e.id }}">{{ e.code }} - {{ e.name }}</option>
        {% endif %}{% endfor %}
      </select>
      <input name="borrower_name" placeholder="Nombre del solicitante" required>
      <button type="submit">Registrar prestamo</button>
    </form>
    {% endif %}
    <table>
      <tr><th>ID</th><th>Equipo</th><th>Solicitante</th><th>Estado</th><th>Fecha</th></tr>
      {% for l in loans %}
      <tr><td>{{ l.id }}</td><td>{{ l.equipment_code }} - {{ l.equipment_name }}</td><td>{{ l.borrower_name }}</td><td>{{ l.status }}</td><td>{{ l.loaned_at }}</td></tr>
      {% endfor %}
    </table>

    {% if user.role == 'admin' %}
    <h3>Miembros de {{ user.org_name }} (solo Administrador)</h3>
    <form method="post" action="/ui/members/role">
      <select name="member_id" required>
        {% for m in members %}<option value="{{ m.id }}">{{ m.email }} ({{ m.role }})</option>{% endfor %}
      </select>
      <select name="role" required>
        <option value="admin">admin</option>
        <option value="capturista">capturista</option>
        <option value="lector">lector</option>
      </select>
      <button type="submit">Actualizar rol</button>
    </form>
    <table>
      <tr><th>ID</th><th>Nombre</th><th>Correo</th><th>Rol</th></tr>
      {% for m in members %}
      <tr><td>{{ m.id }}</td><td>{{ m.full_name }}</td><td>{{ m.email }}</td><td>{{ m.role }}</td></tr>
      {% endfor %}
    </table>
    {% endif %}

    <h3>Historial de eventos de {{ user.org_name }} (DynamoDB)</h3>
    <table>
      <tr><th>Fecha</th><th>Accion</th><th>Equipo ID</th><th>Actor</th><th>Detalle</th></tr>
      {% for ev in events %}
      <tr><td>{{ ev.created_at }}</td><td>{{ ev.action }}</td><td>{{ ev.equipment_id }}</td><td>{{ ev.actor_email }}</td><td>{{ ev.details }}</td></tr>
      {% endfor %}
    </table>
  </div>
</body>
</html>"""


@app.get("/")
def index():
    if not g.user:
        return render_template_string(LOGIN_HTML, cf=CLOUDFRONT_URL, error=request.args.get("err"))

    with get_db().cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute("SELECT id, code, name, category, status FROM equipment WHERE org_id = %s ORDER BY id DESC", (g.user["org_id"],))
        equipment = cur.fetchall()
        cur.execute(
            """SELECT l.id, e.code AS equipment_code, e.name AS equipment_name, l.borrower_name, l.status, l.loaned_at
               FROM loans l JOIN equipment e ON e.id = l.equipment_id
               WHERE l.org_id = %s ORDER BY l.id DESC""",
            (g.user["org_id"],),
        )
        loans = cur.fetchall()
        members = []
        if g.user["role"] == "admin":
            cur.execute("SELECT id, full_name, email, role FROM users WHERE org_id = %s ORDER BY id", (g.user["org_id"],))
            members = cur.fetchall()

    events = events_table.query(
        KeyConditionExpression=Key("pk").eq(f"ORG#{g.user['org_id']}"),
        ScanIndexForward=False,
        Limit=15,
    ).get("Items", [])

    return render_template_string(
        DASHBOARD_HTML,
        cf=CLOUDFRONT_URL,
        user=g.user,
        equipment=equipment,
        loans=loans,
        members=members,
        events=events,
        msg=request.args.get("msg"),
        err=request.args.get("err"),
    )


@app.post("/login")
@limiter.limit("10 per minute")
def ui_login():
    email = (request.form.get("email") or "").strip().lower()
    password = request.form.get("password") or ""
    with get_db().cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute("SELECT id, password_hash FROM users WHERE email = %s", (email,))
        user = cur.fetchone()
    if not user or not check_password_hash(user["password_hash"], password):
        return redirect(url_for("index", err="Credenciales invalidas"))
    session["user_id"] = user["id"]
    return redirect(url_for("index"))


@app.post("/logout")
def ui_logout():
    session.clear()
    return redirect(url_for("index"))


@app.post("/ui/equipment")
def ui_create_equipment():
    if not g.user or g.user["role"] != "capturista":
        return redirect(url_for("index", err="Sin permiso para crear equipos"))
    code = (request.form.get("code") or "").strip()
    name = (request.form.get("name") or "").strip()
    category = (request.form.get("category") or "").strip()
    if not CODE_RE.match(code) or not name or not category:
        return redirect(url_for("index", err="Datos de equipo invalidos"))
    conn = get_db()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO equipment (org_id, code, name, category, status) VALUES (%s, %s, %s, %s, 'disponible') RETURNING id",
                (g.user["org_id"], code, name, category),
            )
            eq_id = cur.fetchone()[0]
        conn.commit()
    except psycopg2.errors.UniqueViolation:
        conn.rollback()
        return redirect(url_for("index", err="Codigo duplicado en tu organizacion"))
    log_org_event(g.user["org_id"], eq_id, "EQUIPMENT_CREATED", g.user["email"], f"Alta web de {code} - {name}")
    return redirect(url_for("index", msg="Equipo registrado"))


@app.post("/ui/loans")
def ui_create_loan():
    if not g.user or g.user["role"] != "capturista":
        return redirect(url_for("index", err="Sin permiso para crear prestamos"))
    borrower = (request.form.get("borrower_name") or "").strip()
    try:
        eq_id = int(request.form.get("equipment_id"))
    except (TypeError, ValueError):
        return redirect(url_for("index", err="Equipo invalido"))
    conn = get_db()
    with conn.cursor() as cur:
        cur.execute("SELECT status FROM equipment WHERE id = %s AND org_id = %s", (eq_id, g.user["org_id"]))
        row = cur.fetchone()
        if not row or row[0] != "disponible":
            return redirect(url_for("index", err="Equipo no disponible"))
        cur.execute(
            "INSERT INTO loans (org_id, equipment_id, borrower_name, status) VALUES (%s, %s, %s, 'activo') RETURNING id",
            (g.user["org_id"], eq_id, borrower),
        )
        loan_id = cur.fetchone()[0]
        cur.execute("UPDATE equipment SET status = 'prestado' WHERE id = %s AND org_id = %s", (eq_id, g.user["org_id"]))
    conn.commit()
    log_org_event(g.user["org_id"], eq_id, "LOAN_CREATED", g.user["email"], f"Prestamo web #{loan_id} a {borrower}")
    return redirect(url_for("index", msg="Prestamo registrado"))


@app.post("/ui/members/role")
def ui_update_role():
    if not g.user or g.user["role"] != "admin":
        return redirect(url_for("index", err="Solo el administrador puede cambiar roles"))
    role = (request.form.get("role") or "").strip().lower()
    try:
        member_id = int(request.form.get("member_id"))
    except (TypeError, ValueError):
        return redirect(url_for("index", err="Miembro invalido"))
    if role not in ALLOWED_ROLES:
        return redirect(url_for("index", err="Rol invalido"))
    conn = get_db()
    with conn.cursor() as cur:
        cur.execute("UPDATE users SET role = %s WHERE id = %s AND org_id = %s", (role, member_id, g.user["org_id"]))
    conn.commit()
    return redirect(url_for("index", msg="Rol actualizado"))
