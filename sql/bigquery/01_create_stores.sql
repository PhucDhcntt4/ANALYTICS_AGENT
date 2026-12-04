CREATE TABLE IF NOT EXISTS
  `analytics-ai-platform-515102.retail_analytics.stores`
(
  id INT64 NOT NULL,
  store_code STRING NOT NULL,
  store_name STRING NOT NULL,

  province_id INT64,
  province_code STRING,
  province_name STRING,

  manager_id INT64,
  manager_code STRING,
  manager_name STRING,

  address STRING,
  phone STRING,
  opened_at DATE,
  status STRING NOT NULL,

  created_at TIMESTAMP,
  updated_at TIMESTAMP,

  etl_loaded_at TIMESTAMP NOT NULL,
  etl_run_id STRING
)
CLUSTER BY province_id, status
OPTIONS (
  description = 'Danh sách cửa hàng đã chuẩn hóa, bổ sung tỉnh thành và thông tin quản lý'
);