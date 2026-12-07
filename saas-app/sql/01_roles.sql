-- Separacion de cuentas: migraciones vs ejecucion + usuario de prueba DAC
DO $$
BEGIN
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'saas_migrator') THEN
    CREATE ROLE saas_migrator LOGIN;
  END IF;
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'saas_app') THEN
    CREATE ROLE saas_app LOGIN;
  END IF;
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'dac_reader') THEN
    CREATE ROLE dac_reader LOGIN;
  END IF;
END
$$;

-- Asignar contrasenas fuera del bloque DO $$ para que psql interpole las variables
ALTER ROLE saas_migrator WITH PASSWORD :'migrator_pass';
ALTER ROLE saas_app WITH PASSWORD :'app_pass';
ALTER ROLE dac_reader WITH PASSWORD :'dac_pass';

-- Impedir que usuarios no privilegiados creen tablas en el esquema public
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
REVOKE CREATE ON SCHEMA public FROM saas_app;
REVOKE CREATE ON SCHEMA public FROM dac_reader;

-- Solo saas_migrator puede crear objetos del esquema
GRANT USAGE, CREATE ON SCHEMA public TO saas_migrator;
GRANT USAGE ON SCHEMA public TO saas_app;
GRANT USAGE ON SCHEMA public TO dac_reader;
