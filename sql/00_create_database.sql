-- Chạy file này bằng tài khoản quản trị khi đang kết nối vào database postgres.
-- CREATE DATABASE không được chạy bên trong transaction block.
-- Nếu database analytics_demo đã tồn tại thì bỏ qua file này.

CREATE DATABASE analytics_demo
    WITH
    ENCODING = 'UTF8'
    TEMPLATE = template0;

