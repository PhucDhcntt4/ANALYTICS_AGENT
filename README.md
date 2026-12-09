# Analytics MCP Agent

Analytics MCP Agent cho phép người dùng đặt câu hỏi phân tích bằng tiếng Việt.
Hệ thống dùng Gemini hoặc OpenAI để lập kế hoạch phân tích, kiểm tra SQL qua lớp bảo vệ,
truy vấn trực tiếp Google BigQuery và diễn giải kết quả trên giao diện web.

## 1. Kiến trúc hiện tại

```text
Người dùng
    |
    v
Analytics Client UI (:8200)
    |
    v
MCP Server (:8003/mcp)
    |
    v
Analytics Agent
    |-- Unified Planner + Semantic Catalog + Request Policy
    |-- Strategy Compiler hoặc GoogleSQL read-only linh hoạt
    |-- BigQuery SQL Guard + BigQuery Dry Run
    |-- Independent Reviewer + Result Contract
    |-- Risk Engine -> đối chiếu Grouped/Scalar khi rủi ro cao
    |-- BigQuery Runtime
    `-- Answerer + Gemini/OpenAI
             |
             v
Google BigQuery
project.DATASET: data_analytics
tables: customers, order_items
```

BigQuery là nguồn truy vấn duy nhất khi Agent hoạt động.

Runtime chỉ dùng Pipeline v2. Hệ thống có bốn vai trò AI: `planner`, `reviewer`,
`reference` và `answerer`. Các quyết định
an toàn, mức rủi ro, giới hạn dòng và phạm vi đối chiếu do Python quyết định,
không giao cho prompt.

Trong v2, Reviewer chỉ duyệt logic nghiệp vụ: metric, filter, scope,
thời gian, numerator và denominator. Reviewer không sinh metadata trình bày.
Sau khi BigQuery trả kết quả, Python tự tạo `columns`, data type, `grain`,
`source_field` và `filterable` từ schema thực tế và Semantic Catalog.
Vì vậy lỗi biểu diễn metadata không thể làm hỏng một SQL đúng
nghiệp vụ.

## 2. Hệ thống làm được gì?

- Hiểu câu hỏi phân tích bằng tiếng Việt.
- Sinh GoogleSQL có parameter thay vì ghép trực tiếp giá trị người dùng.
- Tính doanh thu, số đơn, số lượng, AOV và điểm tích lũy.
- Phân tích theo thời gian, khách hàng, cửa hàng, kênh, thương hiệu,
  danh mục, nhân viên và các thuộc tính sản phẩm.
- Trả lời kèm SQL, parameters, dữ liệu truy vấn và cách tính.
- Tự chọn biểu đồ cột, đường, tròn hoặc kết hợp trên Client UI.
- Hiển thị thời gian xử lý Planner, BigQuery, Answerer và tổng thời gian.

## 3. Mô hình dữ liệu

Dataset BigQuery mặc định là `data_analytics` và có hai bảng được
Agent cho phép truy cập.

### `customers`

Mỗi dòng là một khách hàng.

| Nhóm dữ liệu | Cột tiêu biểu |
|---|---|
| Định danh | `id`, `phone` |
| Phân loại | `loai_khach`, `gioi_tinh` |
| Thời gian | `ngay_sinh`, `ngay_tao_khach` |
| Khu vực | `tinh_thanh`, `tinh_thanh_moi` |
| Kỹ thuật | `synced_at` |

### `order_items`

Mỗi dòng là một sản phẩm trong đơn hàng. Một đơn có thể có
nhiều dòng sản phẩm.

| Nhóm dữ liệu | Cột tiêu biểu |
|---|---|
| Khóa và đơn hàng | `id`, `order_id`, `line_id`, `ma_don`, `ma_don_goc` |
| Thời gian | `ngay_gio_don`, `ngay_tao_sp`, `ngay_ra_mat` |
| Nguồn bán | `order_source`, `kenh`, `cua_hang`, `loai_don` |
| Sản phẩm | `SKU`, `ma_bien_the`, `brand`, `category`, `size`, `mau` |
| Giá trị | `qty`, `gia_ban`, `thanh_tien` |
| Nghiệp vụ | `nvbh`, `point`, `ma_voucher`, `la_qua_tang`, `la_dich_vu` |
| Kỹ thuật | `synced_at` |

Quan hệ hiện tại:

```text
order_items.id (nhiều) -> customers.id (một)
```

Lưu ý: trong `order_items`, `id` là mã khách hàng. Khóa phân biệt
dòng hàng là cặp `order_id`, `line_id`.

Schema BigQuery đầy đủ nằm trong [`schema.sql`](schema.sql).

## 4. Quy tắc nghiệp vụ và KPI

Semantic Catalog nằm trong
[`semantics/data_analytics_catalog.yaml`](semantics/data_analytics_catalog.yaml).

Quy tắc hiện tại:

- Tiền tệ: VND.
- Múi giờ nghiệp vụ: `Asia/Ho_Chi_Minh`.
- Khoảng thời gian dùng điều kiện nửa kín:
  `start_date <= time < end_date`.
- Nguồn hiện tại chỉ chứa đơn đã thanh toán.
- Doanh thu là tổng `thanh_tien` trong phạm vi câu hỏi; không tự lọc `loai_don = 'Bán'` và không cộng `gia_ban`.
- Chỉ số nói rõ đơn Bán, số lượng bán hoặc khách đã mua vẫn dùng `loai_don = 'Bán'`.
- Số đơn dùng `COUNT(DISTINCT ma_don)`.
- `point` được lưu ở cấp dòng sản phẩm.
- `nvbh` là nhân viên bán hàng của đơn.

KPI đã khai báo:

| KPI | Ý nghĩa |
|---|---|
| `paid_sales_revenue` | Tổng `thanh_tien` trên nguồn đã thanh toán |
| `sales_amount` | Tổng `thanh_tien` trong phạm vi phân tích |
| `order_count` | Số mã đơn Bán phân biệt |
| `total_quantity` | Tổng số lượng sản phẩm Bán |
| `average_order_value` | Doanh thu chia số đơn Bán |
| `total_points` | Tổng điểm phát sinh |
| `orders_with_points` | Số đơn Bán có phát sinh điểm |
| `average_points_per_earning_order` | Điểm trung bình trên đơn có điểm |

## 5. Luồng xử lý một câu hỏi

```text
1. Client gửi câu hỏi đến MCP tool ask_analytics.
2. Unified Planner tạo đúng một QueryPlan và chọn compiler hoặc SQL linh hoạt.
3. Strategy Compiler xử lý dạng chuẩn; dạng phức tạp dùng GoogleSQL read-only.
4. SQL Guard kiểm tra SQL chỉ đọc, bảng, cột và parameter được phép.
5. BigQuery Dry Run kiểm tra cú pháp, alias, chữ ký hàm và tương thích kiểu dữ liệu mà không đọc kết quả.
6. Nếu Guard hoặc Dry Run lỗi kỹ thuật, SQL Repair sửa có mục tiêu trên SQL gần nhất rồi chạy lại Guard và Dry Run.
7. Reviewer độc lập kiểm tra nghiệp vụ, grain, thời gian và join.
8. BigQuery Runtime bind parameter và thực thi truy vấn đã qua kiểm tra; lỗi kỹ thuật khi thực thi cũng đi qua SQL Repair.
9. Risk Engine chỉ yêu cầu reference query cho báo cáo rủi ro cao phù hợp; reference cũng phải qua Guard, Dry Run và vòng sửa cục bộ riêng.
10. Scalar đơn giản được định dạng trực tiếp; báo cáo phức tạp qua Answerer.
11. Client hiển thị câu trả lời, bảng, SQL, thời gian và biểu đồ.
```

### SQL Self-Repair của pipeline v2

- Phân loại riêng lỗi SQLGlot, SQL Guard, hợp đồng parameter, BigQuery Dry Run, BigQuery Execution và lỗi kiểm chứng nghiệp vụ.
- Mỗi lần sửa nhận SQL gần nhất, vị trí và thông báo lỗi, schema liên quan, hợp đồng nghiệp vụ bất biến và lịch sử sửa thất bại của chính request đó.
- Chỉ sửa kỹ thuật tối thiểu; không được đổi KPI, bộ lọc, grain, khoảng thời gian, mẫu số hoặc cột đầu ra.
- SQL trùng với ứng viên đã thất bại và chữ ký lỗi lặp lại được phát hiện để dừng vòng gọi thừa.
- Khi `AI_FALLBACK_MODELS` có cấu hình, bộ điều phối có thể chuyển sang model kế tiếp sau lỗi sửa lặp; lỗi API tạm thời vẫn dùng cơ chế failover riêng.
- Sau sửa, SQL luôn phải chạy lại SQL Guard, Dry Run và Semantic Reviewer. Không có đường tắt bỏ qua lớp an toàn.
- UI nhận `error_type=technical_sql` cho lỗi kỹ thuật và `error_type=business_verification` cho lỗi đối chiếu nghiệp vụ.
- Audit log ghi các event `v2_repair_diagnostic`, `v2_sql_repaired`, `v2_repair_model_switched`, `v2_repair_loop_stopped` và các event tương ứng của reference query.

## 6. An toàn truy vấn

Agent không nhận SQL trực tiếp từ người dùng. SQL do Planner tạo phải
qua SQL Guard trước khi gửi tới BigQuery.

Lớp bảo vệ có các nhiệm vụ chính:

- Chỉ chấp nhận truy vấn đọc.
- Từ chối DDL/DML làm thay đổi dữ liệu.
- Chỉ cho truy cập bảng đã khai báo trong Semantic Catalog.
- Kiểm tra parameter trong SQL khớp với parameter của SQLPlan.
- Dry Run với BigQuery trước khi thực thi để phát hiện DATE/DATETIME/TIMESTAMP, alias, field và chữ ký hàm không hợp lệ.
- Giới hạn số dòng kết quả trả về cho Agent.
- Trả `sql_hash` để hỗ trợ theo dõi truy vấn.

## 7. Yêu cầu môi trường

- Windows PowerShell.
- Python 3.11 trở lên.
- Google Cloud CLI (`gcloud`, `bq`).
- Quyền đọc BigQuery dataset đích.
- API key của provider được chọn (`gemini` hoặc `openai`).

## 8. Cài đặt

Tại thư mục dự án:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

Xác thực Google Cloud Application Default Credentials:

```powershell
gcloud auth application-default login
gcloud config set project YOUR_PROJECT_ID
```

## 9. Cấu hình

Tạo `.env` từ file mẫu:

```powershell
Copy-Item .env.example .env
```

Các biến chính:

```env
BIGQUERY_PROJECT_ID=YOUR_PROJECT_ID
BIGQUERY_ANALYTICS_DATASET_ID=data_analytics
BIGQUERY_LOCATION=asia-southeast1

AI_PROVIDER=gemini
AI_FALLBACK_MODELS=
GEMINI_API_KEY=YOUR_GEMINI_API_KEY
GEMINI_MODEL=gemini-3.5-flash
OPENAI_API_KEY=
OPENAI_MODEL=gpt-4.1-mini
SEMANTIC_PATH=semantics/data_analytics_catalog.yaml

MCP_HOST=127.0.0.1
MCP_PORT=8003
MAX_ROWS=5000
ADAPTIVE_MAX_ATTEMPTS=3
ADAPTIVE_GROUPED_REFERENCE_MAX_ROWS=100
```

`AI_FALLBACK_MODELS` la danh sach `provider:model` phan tach bang dau phay.
Fallback chi xay ra voi loi ha tang tam thoi (408, 429, 5xx, timeout/connection),
khong che loi schema, xac thuc, phan quyen hoac SQL. De rong neu khong muon gui
request sang provider/model khac.

`ADAPTIVE_GROUPED_REFERENCE_MAX_ROWS` bat doi chieu doc lap toan bo khoa grain
va moi cot dau ra cho bao cao phang, day du, khong truncated co toi da N dong.
Dat `0` de tat; gia tri khuyen nghi la `100`.

Không commit file `.env` lên Git.

## 10. Khởi tạo BigQuery

File [`schema.sql`](schema.sql) chứa DDL tạo dataset và hai bảng. Trước khi
chạy, thay project ID trong file bằng project của môi trường đích.

```powershell
$bqSql = Get-Content -LiteralPath ".\schema.sql" -Raw
bq query --location=asia-southeast1 --use_legacy_sql=false $bqSql
```

Kiểm tra catalog và các bảng BigQuery:

```powershell
.\.venv\Scripts\python.exe -X utf8 -m scripts.show_catalog
.\.venv\Scripts\python.exe -X utf8 -c "from src.bigquery_runtime import list_bigquery_tables; print(list_bigquery_tables())"
```

Kết quả bảng mong đợi:

```text
available: customers, order_items
missing_in_runtime: []
not_in_catalog: []
```

## 11. Chạy ứng dụng

### Cách 1: hỏi trực tiếp từ terminal

```powershell
.\.venv\Scripts\python.exe -X utf8 -m scripts.ask_direct "Tổng doanh thu năm 2025 là bao nhiêu?"
```

### Cách 2: chạy MCP Server

```powershell
.\.venv\Scripts\python.exe -X utf8 -m src.mcp_server
```

MCP endpoint mặc định:

```text
http://127.0.0.1:8003/mcp
```

Kiểm tra MCP ở terminal khác:

```powershell
.\.venv\Scripts\python.exe -X utf8 -m scripts.test_mcp_client "Tổng doanh thu năm 2025 là bao nhiêu?"
```

### Cách 3: chạy Client UI

Giữ MCP Server hoạt động, sau đó mở terminal thứ hai:

```powershell
Set-Location analytics_client_ui\backend
Copy-Item .env.example .env -ErrorAction SilentlyContinue
..\..\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8200
```

Mở trình duyệt tại:

```text
http://127.0.0.1:8200
```

Nếu thay đổi `MCP_PORT`, cập nhật `ANALYTICS_MCP_URL` trong
`analytics_client_ui/backend/.env` cho khớp.

## 12. Câu hỏi gợi ý

```text
Tổng doanh thu năm 2025 là bao nhiêu?
Doanh thu theo từng tháng trong năm 2025.
Tỷ lệ đóng góp doanh thu của từng cửa hàng năm 2025.
So sánh doanh thu nguồn POS và Facebook năm 2025.
Top 10 thương hiệu theo số lượng bán năm 2025.
AOV theo từng kênh bán hàng năm 2025.
Tổng điểm phát sinh theo nhân viên năm 2026.
Phân tích RFM của khách hàng có ID 100 trong năm 2025.
```

Nên ghi rõ tháng, quý hoặc năm trong câu hỏi. Nếu thiếu mốc thời gian
quan trọng, Planner có thể yêu cầu làm rõ thay vì tự suy đoán.

## 13. Trạng thái phản hồi

| Trạng thái | Ý nghĩa |
|---|---|
| `ok` | Truy vấn và diễn giải thành công |
| `clarify` | Cần người dùng cung cấp thêm thông tin |
| `no_rows` | Không có dữ liệu phù hợp; không tự xem là bằng 0 |
| `partial` | BigQuery thành công nhưng Answerer không diễn giải được |
| `needs_setup` | KPI hoặc phạm vi dữ liệu chưa được xác nhận |
| `error` | Cấu hình, Planner, SQL Guard hoặc BigQuery gặp lỗi |

## 14. Tạo dữ liệu mô phỏng

Script hiện tại tạo 2.000 khách hàng và 7.000.000 dòng
`order_items` trong giai đoạn 2020–2026:

```powershell
.\.venv\Scripts\python.exe -X utf8 -m scripts.generate_retail_mock_data
.\.venv\Scripts\python.exe -X utf8 -m scripts.convert_order_items_to_parquet
.\.venv\Scripts\python.exe -X utf8 -m scripts.validate_retail_mock_data
```

Nạp hai file mô phỏng vào các bảng BigQuery hiện có:

```powershell
.\.venv\Scripts\python.exe -X utf8 -m scripts.load_mock_data_to_bigquery
```

Kết quả được tạo trong:

```text
data_lake/temporary/bigquery_test_data/
```

Thư mục này không thuộc mã nguồn và có thể xóa sau khi nạp dữ liệu.

## 15. Kiểm thử

Chạy toàn bộ test:

```powershell
.\.venv\Scripts\python.exe -X utf8 -m pytest -q
```

Kiểm tra riêng catalog:

```powershell
.\.venv\Scripts\python.exe -X utf8 -m scripts.show_catalog
```

## 16. Cấu trúc dự án

```text
analytics_agent_mcp/
|-- analytics_client_ui/       # Client backend và giao diện web
|-- prompts/                   # 5 prompt v2: Planner, Reviewer, Reference, SQL Repair, Answerer
|-- scripts/                   # CLI, MCP test và tạo dữ liệu mô phỏng
|-- semantics/                 # Semantic Catalog hiện tại
|-- src/                       # Agent, semantic pipeline, SQL Guard, BigQuery, MCP
|-- tests/                     # Test cho luồng Agent hiện tại
|-- .env.example               # Cấu hình mẫu
|-- requirements.txt           # Thư viện Python
|-- schema.sql                 # DDL BigQuery
`-- README.md
```

## 17. Khi thêm bảng hoặc cột mới

Thực hiện theo thứ tự:

1. Tạo hoặc thay đổi schema thật trên BigQuery.
2. Cập nhật `schema.sql` để DDL có thể tái tạo.
3. Khai báo bảng, cột, quan hệ và KPI trong Semantic Catalog.
4. Chỉ cập nhật prompt khi cần thay đổi cách AI diễn giải hợp đồng; quy tắc
   nghiệp vụ phải nằm trong Semantic Catalog hoặc Request Policy.
5. Bổ sung test catalog, SQL Guard và Planner.
6. Chạy `scripts.show_catalog`, kiểm tra bảng runtime và chạy `pytest`.

Không chỉ sửa prompt. BigQuery schema và Semantic Catalog phải khớp nhau để
Agent hiểu đúng dữ liệu và SQL Guard không từ chối truy vấn hợp lệ.

## 18. Xử lý sự cố nhanh

### `missing_in_runtime`

Bảng có trong catalog nhưng chưa có trên BigQuery hoặc Agent đang trỏ sai project/dataset.

### `not_in_catalog`

Bảng có trên BigQuery nhưng chưa được Agent phê duyệt trong catalog.

### Lỗi ADC/credentials

```powershell
gcloud auth application-default login
gcloud config get-value project
```

### Client không kết nối MCP

Kiểm tra MCP Server đang chạy và
`analytics_client_ui/backend/.env` trỏ đúng `http://127.0.0.1:8003/mcp`.

### Agent yêu cầu làm rõ

Bổ sung năm, tháng, cửa hàng, khách hàng hoặc chỉ số cụ thể trong câu hỏi.
