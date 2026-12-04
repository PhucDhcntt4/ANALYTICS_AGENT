-- Kết quả chuẩn dùng để kiểm tra dữ liệu và công thức nghiệp vụ.

-- Kỳ vọng: Cửa hàng A | 2 đơn | 3.500.000 VND
SELECT
    s.store_name,
    COUNT(o.id) AS total_orders,
    SUM(o.amount_total) AS total_revenue
FROM analytics.orders AS o
JOIN analytics.stores AS s ON s.id = o.location_id
WHERE s.store_name = 'Cửa hàng A'
  AND o.date_order >= TIMESTAMPTZ '2026-10-01 00:00:00+07'
  AND o.date_order <  TIMESTAMPTZ '2026-11-01 00:00:00+07'
  AND o.state = 'paid'
GROUP BY s.store_name;

-- Kỳ vọng: Cửa hàng B | 1 đơn | 4.000.000 VND
SELECT
    s.store_name,
    COUNT(o.id) AS total_orders,
    SUM(o.amount_total) AS total_revenue
FROM analytics.orders AS o
JOIN analytics.stores AS s ON s.id = o.location_id
WHERE s.store_name = 'Cửa hàng B'
  AND o.date_order >= TIMESTAMPTZ '2026-10-01 00:00:00+07'
  AND o.date_order <  TIMESTAMPTZ '2026-11-01 00:00:00+07'
  AND o.state = 'paid'
GROUP BY s.store_name;

-- Phải trả về 0 dòng: role AI không được có quyền trên demo_raw.
SELECT table_schema, table_name, privilege_type
FROM information_schema.role_table_grants
WHERE grantee = 'ai_analyst'
  AND table_schema = 'demo_raw';

