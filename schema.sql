CREATE SCHEMA IF NOT EXISTS `project-72eb0aff-1f57-42cd-9a6.data_analytics`
OPTIONS (
  location = "asia-southeast1",
  description = "Dữ liệu khách hàng và chi tiết bán hàng cho Analytics Agent"
);

CREATE TABLE IF NOT EXISTS `project-72eb0aff-1f57-42cd-9a6.data_analytics.customers`
(
  id INT64 NOT NULL,
  phone STRING,
  loai_khach STRING,
  khong_phan_tich BOOL,
  gioi_tinh STRING,
  ngay_sinh DATE,
  ngay_tao_khach DATETIME,
  tinh_thanh STRING,
  tinh_thanh_moi STRING,
  synced_at TIMESTAMP NOT NULL,

  CONSTRAINT pk_customers
    PRIMARY KEY (id) NOT ENFORCED
);

CREATE TABLE IF NOT EXISTS `project-72eb0aff-1f57-42cd-9a6.data_analytics.order_items`
(
  id INT64 NOT NULL,
  ma_don STRING NOT NULL,
  order_source STRING,
  order_id INT64 NOT NULL,
  line_id INT64 NOT NULL,
  ngay_gio_don TIMESTAMP NOT NULL,
  kenh STRING,
  cua_hang STRING,
  loai_don STRING,
  is_ban_si BOOL,
  ma_don_goc STRING,
  ma_voucher STRING,

  ma_bien_the INT64,
  SKU STRING,
  size STRING,
  mau STRING,
  qty NUMERIC,
  gia_ban NUMERIC,
  thanh_tien NUMERIC,
  la_qua_tang BOOL,
  la_dich_vu BOOL,
  brand STRING,
  category STRING,
  parent_category STRING,
  chat_lieu STRING,
  nha_cung_cap STRING,
  ngay_tao_sp TIMESTAMP,
  ngay_ra_mat DATE,
  nvbh STRING,
  point NUMERIC,

  synced_at TIMESTAMP NOT NULL,

  CONSTRAINT pk_order_items
    PRIMARY KEY (order_id, line_id) NOT ENFORCED,

  CONSTRAINT fk_order_items_customer
    FOREIGN KEY (id)
    REFERENCES `project-72eb0aff-1f57-42cd-9a6.data_analytics.customers` (id)
    NOT ENFORCED
)
CLUSTER BY cua_hang, loai_don, brand, kenh;

-- Bổ sung cột cho các bảng đã tồn tại.
ALTER TABLE `project-72eb0aff-1f57-42cd-9a6.data_analytics.customers`
ADD COLUMN IF NOT EXISTS khong_phan_tich BOOL;

ALTER TABLE `project-72eb0aff-1f57-42cd-9a6.data_analytics.order_items`
ADD COLUMN IF NOT EXISTS is_ban_si BOOL;
