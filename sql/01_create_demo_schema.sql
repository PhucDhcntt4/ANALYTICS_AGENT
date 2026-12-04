-- Chạy bằng tài khoản quản trị trên database analytics_demo.
-- demo_raw mô phỏng dữ liệu nguồn; AI sẽ không được cấp quyền đọc schema này.

CREATE SCHEMA IF NOT EXISTS demo_raw;
CREATE SCHEMA IF NOT EXISTS analytics;

CREATE TABLE IF NOT EXISTS demo_raw.stores (
    id bigint PRIMARY KEY,
    store_name text NOT NULL UNIQUE
);

CREATE TABLE IF NOT EXISTS demo_raw.orders (
    id bigint PRIMARY KEY,
    location_id bigint NOT NULL REFERENCES demo_raw.stores(id),
    date_order timestamptz NOT NULL,
    amount_total numeric(18, 2) NOT NULL CHECK (amount_total >= 0),
    state text NOT NULL CHECK (state IN ('paid', 'cancelled'))
);

CREATE TABLE IF NOT EXISTS demo_raw.products (
    id bigint PRIMARY KEY,
    product_name text NOT NULL,
    category_name text NOT NULL
);

CREATE TABLE IF NOT EXISTS demo_raw.order_items (
    id bigint PRIMARY KEY,
    order_id bigint NOT NULL REFERENCES demo_raw.orders(id),
    product_id bigint NOT NULL REFERENCES demo_raw.products(id),
    qty numeric(12, 2) NOT NULL CHECK (qty > 0),
    price_unit numeric(18, 2) NOT NULL CHECK (price_unit >= 0)
);

INSERT INTO demo_raw.stores (id, store_name) VALUES
    (1, 'Cửa hàng A'),
    (2, 'Cửa hàng B')
ON CONFLICT (id) DO UPDATE
SET store_name = EXCLUDED.store_name;

INSERT INTO demo_raw.products (id, product_name, category_name) VALUES
    (101, 'Sản phẩm Alpha', 'Danh mục 1'),
    (102, 'Sản phẩm Beta', 'Danh mục 1'),
    (103, 'Sản phẩm Gamma', 'Danh mục 2')
ON CONFLICT (id) DO UPDATE
SET product_name = EXCLUDED.product_name,
    category_name = EXCLUDED.category_name;

INSERT INTO demo_raw.orders (id, location_id, date_order, amount_total, state) VALUES
    (1001, 1, '2026-10-05 09:00:00+07', 1500000.00, 'paid'),
    (1002, 1, '2026-10-20 14:30:00+07', 2000000.00, 'paid'),
    (1003, 1, '2026-10-22 10:15:00+07',  900000.00, 'cancelled'),
    (1004, 2, '2026-10-10 16:00:00+07', 4000000.00, 'paid'),
    (1005, 1, '2026-09-28 11:00:00+07',  700000.00, 'paid')
ON CONFLICT (id) DO UPDATE
SET location_id = EXCLUDED.location_id,
    date_order = EXCLUDED.date_order,
    amount_total = EXCLUDED.amount_total,
    state = EXCLUDED.state;

-- Đơn 1001 cố ý có hai dòng sản phẩm. Điều này giúp kiểm thử lỗi nhân đôi
-- doanh thu khi JOIN orders với order_items rồi SUM(amount_total).
INSERT INTO demo_raw.order_items (id, order_id, product_id, qty, price_unit) VALUES
    (5001, 1001, 101, 1, 1000000.00),
    (5002, 1001, 102, 1,  500000.00),
    (5003, 1002, 103, 2, 1000000.00),
    (5004, 1003, 102, 1,  900000.00),
    (5005, 1004, 101, 4, 1000000.00),
    (5006, 1005, 102, 1,  700000.00)
ON CONFLICT (id) DO UPDATE
SET order_id = EXCLUDED.order_id,
    product_id = EXCLUDED.product_id,
    qty = EXCLUDED.qty,
    price_unit = EXCLUDED.price_unit;

CREATE OR REPLACE VIEW analytics.stores AS
SELECT id, store_name
FROM demo_raw.stores;

CREATE OR REPLACE VIEW analytics.orders AS
SELECT id, location_id, date_order, amount_total, state
FROM demo_raw.orders;

CREATE OR REPLACE VIEW analytics.products AS
SELECT id, product_name, category_name
FROM demo_raw.products;

CREATE OR REPLACE VIEW analytics.order_items AS
SELECT id, order_id, product_id, qty, price_unit
FROM demo_raw.order_items;

COMMENT ON VIEW analytics.stores IS 'Danh sách cửa hàng được phép dùng cho phân tích';
COMMENT ON VIEW analytics.orders IS 'Một dòng tương ứng một đơn hàng';
COMMENT ON VIEW analytics.products IS 'Danh mục sản phẩm dùng cho phân tích';
COMMENT ON VIEW analytics.order_items IS 'Các dòng sản phẩm thuộc đơn hàng';

COMMENT ON COLUMN analytics.orders.amount_total IS 'Tổng giá trị của toàn bộ đơn hàng, đơn vị VND';
COMMENT ON COLUMN analytics.orders.date_order IS 'Thời điểm ghi nhận đơn hàng';
COMMENT ON COLUMN analytics.orders.state IS 'Trạng thái đơn: paid hoặc cancelled';

