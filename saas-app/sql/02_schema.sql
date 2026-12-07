-- Organizaciones del SaaS multi-tenant
CREATE TABLE IF NOT EXISTS organizations (
  id SERIAL PRIMARY KEY,
  slug VARCHAR(50) UNIQUE NOT NULL,
  name VARCHAR(120) NOT NULL,
  created_at TIMESTAMPTZ DEFAULT NOW()
);

-- Usuarios con membresia a una organizacion y rol RBAC
CREATE TABLE IF NOT EXISTS users (
  id SERIAL PRIMARY KEY,
  org_id INTEGER NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
  email VARCHAR(120) UNIQUE NOT NULL,
  full_name VARCHAR(120) NOT NULL,
  password_hash TEXT NOT NULL,
  role VARCHAR(20) NOT NULL CHECK (role IN ('admin', 'capturista', 'lector')),
  created_at TIMESTAMPTZ DEFAULT NOW()
);

-- Equipos de laboratorio aislados por organizacion
CREATE TABLE IF NOT EXISTS equipment (
  id SERIAL PRIMARY KEY,
  org_id INTEGER NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
  code VARCHAR(40) NOT NULL,
  name VARCHAR(120) NOT NULL,
  category VARCHAR(60) NOT NULL,
  status VARCHAR(20) NOT NULL DEFAULT 'disponible'
    CHECK (status IN ('disponible', 'prestado', 'mantenimiento')),
  created_at TIMESTAMPTZ DEFAULT NOW(),
  UNIQUE (org_id, code)
);

-- Prestamos relacionados a equipos y organizacion
CREATE TABLE IF NOT EXISTS loans (
  id SERIAL PRIMARY KEY,
  org_id INTEGER NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
  equipment_id INTEGER NOT NULL REFERENCES equipment(id) ON DELETE CASCADE,
  borrower_name VARCHAR(120) NOT NULL,
  status VARCHAR(20) NOT NULL DEFAULT 'activo'
    CHECK (status IN ('activo', 'devuelto')),
  loaned_at TIMESTAMPTZ DEFAULT NOW(),
  returned_at TIMESTAMPTZ
);

-- Tabla dedicada a la demostracion de control de acceso discrecional (DAC)
CREATE TABLE IF NOT EXISTS dac_test (
  id SERIAL PRIMARY KEY,
  note TEXT NOT NULL,
  created_at TIMESTAMPTZ DEFAULT NOW()
);

-- Permisos de minimo privilegio para la cuenta de ejecucion (sin DDL/CREATE)
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO saas_app;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO saas_app;
REVOKE ALL ON TABLE dac_test FROM dac_reader;
