-- Chạy bằng tài khoản quản trị trên database analytics_demo.
-- Script không đặt password để tránh lưu password vào source code.

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'ai_analyst') THEN
        CREATE ROLE ai_analyst LOGIN;
    END IF;
END
$$;

ALTER ROLE ai_analyst
    NOSUPERUSER
    NOCREATEDB
    NOCREATEROLE
    NOREPLICATION
    NOBYPASSRLS;

GRANT CONNECT ON DATABASE analytics_demo TO ai_analyst;
GRANT USAGE ON SCHEMA analytics TO ai_analyst;
GRANT SELECT ON ALL TABLES IN SCHEMA analytics TO ai_analyst;

-- Các view analytics tạo trong tương lai bởi tài khoản đang chạy script
-- cũng tự động cấp SELECT cho ai_analyst.
ALTER DEFAULT PRIVILEGES IN SCHEMA analytics
GRANT SELECT ON TABLES TO ai_analyst;

REVOKE ALL ON SCHEMA demo_raw FROM ai_analyst;
REVOKE ALL PRIVILEGES ON ALL TABLES IN SCHEMA demo_raw FROM ai_analyst;
REVOKE ALL PRIVILEGES ON ALL SEQUENCES IN SCHEMA demo_raw FROM ai_analyst;
REVOKE CREATE ON SCHEMA public FROM ai_analyst;

ALTER ROLE ai_analyst SET default_transaction_read_only = on;
ALTER ROLE ai_analyst SET statement_timeout = '5s';
ALTER ROLE ai_analyst SET lock_timeout = '1s';

