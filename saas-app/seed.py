import os
import psycopg2
from werkzeug.security import generate_password_hash

conn = psycopg2.connect(
    host=os.environ["DB_HOST"],
    port=int(os.environ.get("DB_PORT", "5432")),
    dbname=os.environ["DB_NAME"],
    user=os.environ["DB_USER"],
    password=os.environ["DB_PASSWORD"],
    sslmode="verify-full",
    sslrootcert=os.environ["DB_SSLROOTCERT"],
)
conn.autocommit = True

with conn.cursor() as cur:
    # Crear las dos organizaciones de prueba
    orgs = [("lab-redes", "Lab-Redes"), ("lab-electronica", "Lab-Electronica")]
    for slug, name in orgs:
        cur.execute(
            "INSERT INTO organizations (slug, name) VALUES (%s, %s) ON CONFLICT (slug) DO NOTHING",
            (slug, name),
        )

    cur.execute("SELECT slug, id FROM organizations")
    org_map = dict(cur.fetchall())

    # Usuarios iniciales con los 3 roles RBAC en cada organizacion (clave demo: Lab1234!)
    pwd_hash = generate_password_hash("Lab1234!")
    users = [
        (org_map["lab-redes"], "admin.redes@lab.local", "Admin Redes", pwd_hash, "admin"),
        (org_map["lab-redes"], "capturista.redes@lab.local", "Capturista Redes", pwd_hash, "capturista"),
        (org_map["lab-redes"], "lector.redes@lab.local", "Lector Redes", pwd_hash, "lector"),
        (org_map["lab-electronica"], "admin.elec@lab.local", "Admin Electronica", pwd_hash, "admin"),
        (org_map["lab-electronica"], "capturista.elec@lab.local", "Capturista Electronica", pwd_hash, "capturista"),
        (org_map["lab-electronica"], "lector.elec@lab.local", "Lector Electronica", pwd_hash, "lector"),
    ]
    for u in users:
        cur.execute(
            """INSERT INTO users (org_id, email, full_name, password_hash, role)
               VALUES (%s, %s, %s, %s, %s) ON CONFLICT (email) DO NOTHING""",
            u,
        )

    # Equipos iniciales separados por organizacion
    equipos = [
        (org_map["lab-redes"], "RED-001", "Switch Cisco 2960", "Redes", "disponible"),
        (org_map["lab-redes"], "RED-002", "Router MikroTik hEX", "Redes", "disponible"),
        (org_map["lab-electronica"], "ELEC-001", "Osciloscopio Rigol DS1054Z", "Medicion", "disponible"),
        (org_map["lab-electronica"], "ELEC-002", "Multimetro Fluke 117", "Medicion", "disponible"),
    ]
    for eq in equipos:
        cur.execute(
            """INSERT INTO equipment (org_id, code, name, category, status)
               VALUES (%s, %s, %s, %s, %s) ON CONFLICT (org_id, code) DO NOTHING""",
            eq,
        )

    # Registro inicial para la prueba DAC
    cur.execute("SELECT COUNT(*) FROM dac_test")
    if cur.fetchone()[0] == 0:
        cur.execute("INSERT INTO dac_test (note) VALUES (%s)", ("Registro de prueba para GRANT/REVOKE DAC",))

conn.close()
print("Datos iniciales verificados correctamente.")
