import fs from 'node:fs';
import path from 'node:path';

const root = 'C:\\D\\ĐÔNG HẢI\\DATA\\analytics_agent_mcp';
const ua = path.join(root, '.ua');
const batches = JSON.parse(fs.readFileSync(path.join(ua, 'intermediate', 'batches.json'), 'utf8')).batches;
const extracts = Object.fromEntries([7, 8, 9, 10].map((i) => [i, JSON.parse(fs.readFileSync(path.join(ua, 'tmp', `ua-file-extract-results-${i}.json`), 'utf8'))]));

const complexity = (lines) => lines > 200 ? 'complex' : lines >= 50 ? 'moderate' : 'simple';
const edge = (source, target, type, weight) => ({source, target, type, direction: 'forward', weight});
const fileName = (p) => p.split('/').at(-1);
const fileId = (f) => {
  if (f.fileCategory === 'config') return `config:${f.path}`;
  if (f.fileCategory === 'docs') return `document:${f.path}`;
  if (f.fileCategory === 'data') return `table:${f.path}:${fileName(f.path).replace(/\.sql$/i, '')}`;
  return `file:${f.path}`;
};

function node(id, type, name, filePath, summary, tags, level, extra = {}) {
  return {id, type, name, filePath, summary, tags, complexity: level, ...extra};
}

function build7() {
  const x = extracts[7];
  const nodes = x.results.map((r) => {
    const data = JSON.parse(fs.readFileSync(path.join(root, r.path), 'utf8'));
    const status = data.failed === 0 ? 'đạt toàn bộ' : data.passed === 0 ? 'không đạt' : 'đạt một phần';
    return node(
      `config:${r.path}`, 'config', fileName(r.path), r.path,
      `Lưu kết quả chạy golden evaluation lúc ${data.generated_at}, gồm ${data.total} ca: ${data.passed} đạt và ${data.failed} lỗi (${status}). Trường results giữ chi tiết đầu ra và chẩn đoán của từng ca.`,
      ['evaluation', 'golden-test', 'result-data'], complexity(r.nonEmptyLines),
      {languageNotes: 'JSON snapshot dùng cấu trúc generated_at, total, passed, failed và results để lưu một lần đánh giá.'},
    );
  });
  return {nodes, edges: []};
}

function build8() {
  const b = batches.find((v) => v.batchIndex === 8);
  const summaries = {
    'sql/00_create_database.sql': 'Tạo cơ sở dữ liệu PostgreSQL analytics_demo với UTF-8 từ template0, dành cho bước khởi tạo do quản trị viên thực hiện.',
    'sql/01_create_demo_schema.sql': 'Khởi tạo schema nguồn demo_raw, dữ liệu mẫu cửa hàng/đơn hàng/sản phẩm và các view chỉ đọc tương ứng trong schema analytics. Dữ liệu cố ý có đơn nhiều dòng để kiểm thử lỗi nhân đôi doanh thu khi JOIN.',
    'sql/02_create_readonly_role.sql': 'Tạo và siết quyền role ai_analyst: chỉ được đọc schema analytics, không truy cập demo_raw, mặc định transaction chỉ đọc và có timeout ngắn.',
    'sql/03_verify_demo.sql': 'Chứa các truy vấn đối soát doanh thu mẫu theo cửa hàng và xác minh role AI không nhận quyền trên schema demo_raw.',
  };
  const tags = {
    'sql/00_create_database.sql': ['database', 'migration', 'postgresql'],
    'sql/01_create_demo_schema.sql': ['database', 'schema-definition', 'seed-data', 'analytics'],
    'sql/02_create_readonly_role.sql': ['database', 'security', 'access-control'],
    'sql/03_verify_demo.sql': ['database', 'validation', 'smoke-test'],
  };
  const nodes = b.files.map((f) => node(fileId(f), 'table', fileName(f.path), f.path, summaries[f.path], tags[f.path], complexity(f.sizeLines)));
  const edges = [];
  const schemaFile = fileId(b.files[1]);
  const defs = [
    ['demo_raw.stores', 'Bảng nguồn danh mục cửa hàng, định danh bằng id và ràng buộc tên cửa hàng duy nhất.', ['database', 'data-model', 'store']],
    ['demo_raw.orders', 'Bảng nguồn đơn hàng liên kết cửa hàng, lưu thời điểm, tổng giá trị và trạng thái paid/cancelled.', ['database', 'data-model', 'orders']],
    ['demo_raw.products', 'Bảng nguồn danh mục sản phẩm với tên sản phẩm và nhóm danh mục.', ['database', 'data-model', 'products']],
    ['demo_raw.order_items', 'Bảng nguồn chi tiết sản phẩm theo đơn hàng, gồm số lượng và đơn giá với các khóa ngoại cần thiết.', ['database', 'data-model', 'order-items']],
    ['analytics.stores', 'View phân tích chỉ đọc công bố danh mục cửa hàng từ demo_raw.stores.', ['database', 'analytics-view', 'store']],
    ['analytics.orders', 'View phân tích chỉ đọc công bố đơn hàng và các cột KPI cốt lõi từ demo_raw.orders.', ['database', 'analytics-view', 'orders']],
    ['analytics.products', 'View phân tích chỉ đọc công bố danh mục sản phẩm từ demo_raw.products.', ['database', 'analytics-view', 'products']],
    ['analytics.order_items', 'View phân tích chỉ đọc công bố các dòng sản phẩm của đơn hàng từ demo_raw.order_items.', ['database', 'analytics-view', 'order-items']],
  ];
  for (const [name, summary, nodeTags] of defs) {
    const id = `table:sql/01_create_demo_schema.sql:${name}`;
    nodes.push(node(id, 'table', name, 'sql/01_create_demo_schema.sql', summary, nodeTags, 'simple'));
    edges.push(edge(schemaFile, id, 'migrates', 0.7));
  }
  edges.push(edge(fileId(b.files[1]), fileId(b.files[0]), 'depends_on', 0.6));
  edges.push(edge(fileId(b.files[2]), fileId(b.files[0]), 'depends_on', 0.6));
  edges.push(edge(fileId(b.files[2]), fileId(b.files[1]), 'depends_on', 0.6));
  edges.push(edge(fileId(b.files[3]), fileId(b.files[1]), 'depends_on', 0.6));
  edges.push(edge(fileId(b.files[3]), fileId(b.files[2]), 'depends_on', 0.6));
  return {nodes, edges};
}

const fileSummaries9 = {
  '.ua/.understandignore': 'Quy định các mẫu loại trừ khỏi phân tích Understand Anything, gồm bí mật môi trường, cache kiểm thử và các artifact Parquet/DuckDB dung lượng lớn.',
  '.ua/config.json': 'Cấu hình Understand Anything xuất toàn bộ nội dung mô tả đồ thị bằng tiếng Việt.',
  'analytics_client_ui/README.md': 'Hướng dẫn kiến trúc và cách chạy giao diện chat Analytics Client UI, từ trình duyệt qua backend đến MCP Server và PostgreSQL chỉ đọc.',
  'analytics_client_ui/__init__.py': 'Đánh dấu analytics_client_ui là Python package cho ứng dụng giao diện phân tích.',
  'analytics_client_ui/backend/.env.example': 'Cung cấp cấu hình mẫu host, port, MCP URL và timeout cho backend của Analytics Client UI.',
  'analytics_client_ui/backend/__init__.py': 'Đánh dấu thư mục backend của Analytics Client UI là Python package.',
  'analytics_client_ui/backend/requirements.txt': 'Khai báo các phụ thuộc runtime cho backend ASGI: Starlette, Uvicorn, Pydantic, python-dotenv và MCP.',
  'analytics_client_ui/frontend/assets/styles.css': 'Xây dựng hệ thống giao diện chat responsive với design tokens, light/dark mode, history drawer, bảng kết quả và trạng thái tương tác.',
  'analytics_client_ui/frontend/index.html': 'Định nghĩa khung giao diện Analytics AI bằng tiếng Việt gồm lịch sử hội thoại, câu hỏi gợi ý, vùng tin nhắn, composer và bộ biểu tượng SVG; trang nạp ECharts và module app.js.',
  'evaluation/golden_cases.yaml': 'Đặc tả bộ golden cases đánh giá khả năng lập kế hoạch SQL và trả lời nghiệp vụ, bao phủ KPI, thời gian, trạng thái đơn và các ràng buộc an toàn.',
  'init_db.py': 'CLI khởi tạo PostgreSQL analytics_demo, thi hành các script schema/quyền, cập nhật biến môi trường và kiểm chứng kết nối chỉ đọc của ai_analyst.',
  'pipelines/__init__.py': 'Đánh dấu thư mục pipelines là Python package cho các tác vụ làm mới dữ liệu.',
  'pipelines/refresh_worker.py': 'Worker lập lịch làm mới dữ liệu với cấu hình môi trường/CLI, khóa tiến trình, retry và cơ chế ngủ đến lần chạy kế tiếp.',
  'pipelines/run_scheduled_refresh.py': 'Điều phối các bước refresh theo lịch dưới dạng subprocess, ghi log thời gian chạy và dừng pipeline bằng ngoại lệ có ngữ cảnh khi một bước thất bại.',
  'prompts/result_answerer.txt': 'System prompt buộc bộ trả lời phân tích chỉ diễn giải rows DuckDB/Parquet, trình bày KPI đúng ngữ nghĩa và chống prompt injection từ dữ liệu.',
  'prompts/sql_planner.txt': 'System prompt chi tiết cho DuckDB SQL planner, giới hạn truy vấn vào analytics views, áp dụng bind parameters, công thức KPI và quy tắc SQL chỉ đọc an toàn.',
  'scripts/seed_demo_data.py': 'CLI sinh dữ liệu demo xác định theo seed cho cửa hàng, sản phẩm, đơn hàng và chi tiết đơn, sau đó chèn theo batch và đối soát số lượng.',
  'scripts/seed_incremental_orders.py': 'CLI sinh và nạp các lô đơn hàng tăng dần theo ngày với ID ổn định, tỷ lệ paid cấu hình được và giới hạn thời gian không vượt hiện tại.',
  'scripts/test_duckdb.py': 'Smoke test mở DuckDB, tạo bảng tạm, chèn dữ liệu và kiểm tra truy vấn tổng hợp cơ bản.',
  'scripts/test_mcp_client.py': 'Client kiểm thử thủ công gọi công cụ analytics qua MCP Streamable HTTP và in phản hồi cho một câu hỏi đầu vào.',
  'scripts/test_stores_parquet.py': 'Smoke test đọc stores.parquet bằng DuckDB, đăng ký view analytics.stores và kiểm tra truy vấn danh sách cửa hàng.',
  'semantics/dataset_catalog.yaml': 'Catalog ngữ nghĩa cho data lake Parquet, khai báo datasets, schema analytics, vị trí dữ liệu và quan hệ join được phép.',
  'semantics/demo_catalog.yaml': 'Catalog nghiệp vụ cho mô hình demo, mô tả bảng, cột, quan hệ, dimension values và các công thức KPI dùng để lập kế hoạch SQL.',
  'src/__init__.py': 'Khai báo package src chứa phần triển khai chính của Analytics Agent.',
  'tests/test_refresh_worker.py': 'Bộ kiểm thử Pytest cho parsing lịch chạy, tính lần chạy kế tiếp, retry, CLI override và việc worker gọi đúng scheduled runner.',
};

const fileTags9 = {
  '.ua/.understandignore': ['configuration', 'analysis-scope', 'ignore-rules'],
  '.ua/config.json': ['configuration', 'localization', 'knowledge-graph'],
  'analytics_client_ui/README.md': ['documentation', 'client-ui', 'deployment'],
  'analytics_client_ui/__init__.py': ['entry-point', 'package', 'client-ui'],
  'analytics_client_ui/backend/.env.example': ['configuration', 'environment', 'client-backend'],
  'analytics_client_ui/backend/__init__.py': ['entry-point', 'package', 'client-backend'],
  'analytics_client_ui/backend/requirements.txt': ['documentation', 'dependencies', 'asgi'],
  'analytics_client_ui/frontend/assets/styles.css': ['component', 'responsive-design', 'dark-mode', 'client-ui'],
  'analytics_client_ui/frontend/index.html': ['component', 'client-ui', 'chat-interface', 'accessibility'],
  'evaluation/golden_cases.yaml': ['configuration', 'evaluation', 'golden-test', 'validation'],
  'init_db.py': ['entry-point', 'database', 'migration', 'security'],
  'pipelines/__init__.py': ['entry-point', 'package', 'data-pipeline'],
  'pipelines/refresh_worker.py': ['service', 'scheduler', 'data-pipeline', 'retry'],
  'pipelines/run_scheduled_refresh.py': ['entry-point', 'orchestration', 'data-pipeline', 'logging'],
  'prompts/result_answerer.txt': ['documentation', 'prompt', 'analytics', 'security'],
  'prompts/sql_planner.txt': ['documentation', 'prompt', 'sql-planning', 'security'],
  'scripts/seed_demo_data.py': ['entry-point', 'seed-data', 'database', 'data-generator'],
  'scripts/seed_incremental_orders.py': ['entry-point', 'seed-data', 'incremental-load', 'data-generator'],
  'scripts/test_duckdb.py': ['test', 'duckdb', 'smoke-test'],
  'scripts/test_mcp_client.py': ['test', 'mcp', 'integration-test'],
  'scripts/test_stores_parquet.py': ['test', 'duckdb', 'parquet', 'smoke-test'],
  'semantics/dataset_catalog.yaml': ['configuration', 'semantic-layer', 'parquet', 'data-catalog'],
  'semantics/demo_catalog.yaml': ['configuration', 'semantic-layer', 'business-metrics', 'data-catalog'],
  'src/__init__.py': ['entry-point', 'package', 'analytics-agent'],
  'tests/test_refresh_worker.py': ['test', 'pytest', 'scheduler', 'data-pipeline'],
};

const fnSummary = {
  configure_console: 'Cấu hình logging ra console với định dạng phù hợp cho lệnh đang chạy.',
  parse_args: 'Khai báo và phân tích các đối số CLI dùng để cấu hình lần chạy.',
  read_passwords: 'Thu thập an toàn mật khẩu quản trị và mật khẩu analyst phục vụ quá trình khởi tạo.',
  connection_kwargs: 'Tạo bộ tham số kết nối PostgreSQL thống nhất từ đối số CLI, mật khẩu và tên database.',
  create_database: 'Kết nối database quản trị và tạo analytics_demo khi cơ sở dữ liệu chưa tồn tại.',
  execute_sql_file: 'Đọc một script SQL theo tên và thi hành nội dung bằng cursor hiện tại.',
  create_schema_and_role: 'Thi hành các script tạo schema, role chỉ đọc và gán mật khẩu analyst.',
  update_env: 'Cập nhật DATABASE_URL và thông tin kết nối vào tệp môi trường của ứng dụng.',
  verify_database: 'Kiểm chứng schema, dữ liệu mẫu, quyền truy cập và chế độ chỉ đọc bằng tài khoản analyst.',
  parse_schedule_time: 'Phân tích giờ chạy cấu hình theo định dạng HH:MM hoặc HH:MM:SS và báo lỗi giá trị không hợp lệ.',
  parse_bool: 'Chuyển chuỗi biến môi trường thành boolean với thông báo lỗi gắn đúng tên biến.',
  parse_non_negative_int: 'Chuyển cấu hình chuỗi thành số nguyên không âm và từ chối giá trị sai.',
  load_worker_settings: 'Nạp toàn bộ cấu hình worker từ môi trường, gồm timezone, lịch, retry, lock và log.',
  next_scheduled_run: 'Tính thời điểm chạy kế tiếp theo lịch hằng ngày hoặc khoảng phút trong timezone cấu hình.',
  worker_log: 'Ghi thông điệp vận hành của worker kèm timestamp nhất quán.',
  _lock_file: 'Giành exclusive lock trên tệp để ngăn nhiều worker chạy đồng thời.',
  _unlock_file: 'Giải phóng khóa tệp của worker sau khi hoàn thành hoặc gặp lỗi.',
  worker_lock: 'Context manager quản lý vòng đời lock file và dọn khóa an toàn.',
  run_pipeline: 'Khởi chạy scheduled refresh runner cho số tháng được yêu cầu và trả trạng thái thành công.',
  run_with_retries: 'Thực thi pipeline với số lần thử lại và khoảng chờ cấu hình được.',
  sleep_until: 'Ngủ theo các đoạn có kiểm soát cho đến thời điểm mục tiêu, hỗ trợ tiêm clock/sleeper khi kiểm thử.',
  run_worker: 'Vận hành vòng lặp worker: tính lịch, chờ, lấy lock, chạy pipeline và lập lịch vòng tiếp theo.',
  settings_with_cli_overrides: 'Kết hợp WorkerSettings từ môi trường với các giá trị override được cung cấp qua CLI.',
  write_log: 'Ghi một dòng log có timestamp vào tệp log của scheduled refresh.',
  run_step: 'Chạy một module pipeline bằng subprocess, ghi stdout/stderr và ném PipelineStepFailed khi bước lỗi.',
  pipeline_steps: 'Xây dựng danh sách tuần tự các module và đối số cần chạy cho một chu kỳ refresh.',
  validate_args: 'Kiểm tra tính hợp lệ và quan hệ ràng buộc giữa các đối số CLI trước khi xử lý dữ liệu.',
  batched: 'Chia một sequence thành các lát có kích thước cố định để chèn database theo batch.',
  generate_data: 'Sinh bộ dữ liệu demo xác định theo seed, bảo toàn khóa ngoại và tính nhất quán tài chính giữa đơn với dòng hàng.',
  insert_batches: 'Chèn danh sách bản ghi theo từng batch bằng câu lệnh SQL và kích thước cấu hình.',
  seed_database: 'Kết nối PostgreSQL và nạp toàn bộ dữ liệu demo đã sinh vào các bảng nguồn.',
  read_counts: 'Đọc lại số bản ghi của các bảng demo để đối soát sau khi seed.',
  days_from_start: 'Sinh dãy ngày từ ngày bắt đầu đến ngày hiện tại và từ chối mốc bắt đầu ở tương lai.',
  interval_for_day: 'Tính khoảng thời gian hợp lệ của một ngày, cắt điểm cuối tại thời điểm hiện tại cho ngày đang chạy.',
  generate_daily_batch: 'Sinh một lô đơn và dòng hàng cho một ngày với ID tuần tự, tỷ lệ paid và tổng tiền nhất quán.',
  insert_batch: 'Chèn một DailyBatch vào các bảng orders và order_items theo kích thước batch.',
  call_analytics: 'Mở MCP Streamable HTTP, gọi công cụ analytics cho câu hỏi và trả nội dung phản hồi.',
  settings: 'Tạo WorkerSettings mặc định cho kiểm thử và cho phép ghi đè từng trường.',
  test_parse_schedule_time_accepts_minutes_and_seconds: 'Xác minh parser chấp nhận cả lịch HH:MM và HH:MM:SS.',
  test_parse_schedule_time_rejects_invalid_value: 'Xác minh parser lịch chạy từ chối chuỗi thời gian không hợp lệ.',
  test_next_scheduled_run_is_today_before_schedule: 'Xác minh lịch hằng ngày chọn chính ngày hiện tại khi chưa qua giờ chạy.',
  test_next_scheduled_run_is_tomorrow_after_schedule: 'Xác minh lịch hằng ngày chuyển sang ngày kế tiếp khi giờ chạy đã qua.',
  test_next_scheduled_run_uses_interval_minutes: 'Xác minh chế độ interval tính lần chạy tiếp theo theo số phút cấu hình.',
  test_run_with_retries_stops_after_success: 'Xác minh retry dừng ngay sau lần pipeline thành công và chỉ ngủ giữa các lần lỗi.',
  test_run_with_retries_returns_false_after_limit: 'Xác minh retry trả false sau khi dùng hết số lần thử cho phép.',
  test_cli_overrides_environment_settings: 'Xác minh giá trị CLI ghi đè đúng các thiết lập worker lấy từ môi trường.',
  test_cli_interval_overrides_daily_schedule: 'Xác minh interval từ CLI vô hiệu hóa lịch chạy hằng ngày khi được cung cấp.',
  test_run_pipeline_uses_existing_scheduled_runner: 'Xác minh worker gọi đúng module scheduled refresh hiện có với tham số months-back.',
  test_pipeline_steps_use_requested_months: 'Xác minh danh sách pipeline truyền đúng số tháng yêu cầu vào các bước refresh.',
  test_run_step_logs_success: 'Xác minh một bước subprocess thành công được ghi log cùng stdout và trạng thái hoàn tất.',
  test_run_step_raises_and_logs_failure: 'Xác minh bước subprocess lỗi ghi đủ chẩn đoán và ném PipelineStepFailed.',
  sample_data: 'Tạo bộ dữ liệu fixture xác định dùng chung cho các kiểm thử seed demo.',
  test_generate_data_has_expected_counts_and_id_ranges: 'Xác minh generator tạo đúng số lượng bản ghi và phạm vi ID cho từng thực thể.',
  test_generate_data_is_deterministic_and_financially_consistent: 'Xác minh dữ liệu sinh lặp lại theo seed và tổng dòng hàng khớp amount_total của đơn.',
  test_generated_dates_use_half_open_interval: 'Xác minh timestamp sinh ra nằm trong khoảng ngày nửa mở và có timezone.',
  test_days_from_start_includes_current_day: 'Xác minh dãy ngày tăng dần bao gồm cả ngày hiện tại.',
  test_days_from_start_rejects_future_date: 'Xác minh ngày bắt đầu trong tương lai bị từ chối.',
  test_generate_daily_batch_has_consistent_totals_and_ids: 'Xác minh lô tăng dần có số lượng, ID, ngày và tổng tiền nhất quán.',
  test_current_day_orders_do_not_exceed_now: 'Xác minh đơn của ngày hiện tại không nhận timestamp vượt quá thời điểm chạy.',
};

function summarizeFunction(pathName, name) {
  if (name === 'main') {
    if (pathName === 'init_db.py') return 'Điều phối toàn bộ quy trình khởi tạo, cập nhật cấu hình và kiểm chứng database từ CLI.';
    if (pathName.includes('refresh_worker')) return 'Khởi tạo logging, nạp cấu hình/override và chạy worker với xử lý lỗi ở cấp tiến trình.';
    if (pathName.includes('run_scheduled_refresh')) return 'Chạy tuần tự các bước refresh, ghi tổng thời gian và trả mã lỗi khi pipeline thất bại.';
    if (pathName.includes('seed_demo_data')) return 'Phân tích CLI, sinh và nạp dữ liệu demo rồi in số lượng đối soát.';
    if (pathName.includes('seed_incremental_orders')) return 'Điều phối việc sinh các lô đơn theo ngày, chèn database và báo kết quả incremental load.';
    if (pathName.includes('test_duckdb')) return 'Thực hiện smoke test DuckDB độc lập và xác minh kết quả tổng hợp mong đợi.';
    if (pathName.includes('test_mcp_client')) return 'Nhận câu hỏi CLI, gọi Analytics MCP và in phản hồi hoặc lỗi kết nối.';
    if (pathName.includes('test_stores_parquet')) return 'Thiết lập DuckDB view từ Parquet và kiểm tra dữ liệu cửa hàng có thể truy vấn.';
  }
  return fnSummary[name] ?? `Thực hiện tác vụ ${name} trong luồng xử lý của ${fileName(pathName)}.`;
}

function functionTags(pathName, name) {
  if (name.startsWith('test_') || pathName.includes('/test_') || pathName.startsWith('tests/')) return ['test', 'pytest', 'validation'];
  if (name === 'main') return ['entry-point', 'orchestration', 'cli'];
  if (name === 'parse_args') return ['cli', 'argument-parsing', 'configuration'];
  if (name.startsWith('parse_') || name.startsWith('validate_')) return ['validation', 'configuration', 'utility'];
  if (name.includes('database') || name.includes('schema') || name.includes('insert') || name.includes('counts')) return ['database', 'data-pipeline', 'utility'];
  if (name.includes('generate') || name === 'batched' || name.includes('interval')) return ['data-generator', 'data-pipeline', 'utility'];
  if (name.includes('lock')) return ['concurrency', 'file-lock', 'utility'];
  if (name.includes('worker') || name.includes('schedule') || name.includes('retries') || name.includes('pipeline') || name === 'run_step') return ['scheduler', 'data-pipeline', 'orchestration'];
  return ['utility', 'orchestration', 'service'];
}

const classInfo = {
  WorkerSettings: ['Mô hình cấu hình bất biến của worker, gom timezone, lịch chạy, retry, lock, log và tham số refresh.', ['data-model', 'configuration', 'scheduler']],
  PipelineStepFailed: ['Ngoại lệ mang ngữ cảnh bước pipeline thất bại để runner dừng và ghi chẩn đoán nhất quán.', ['error-handling', 'data-pipeline', 'exception']],
  GeneratedData: ['Data model gom bốn tập bản ghi cửa hàng, sản phẩm, đơn hàng và chi tiết đơn được generator tạo ra.', ['data-model', 'seed-data', 'serialization']],
  DailyBatch: ['Data model biểu diễn một lô đơn hàng và dòng hàng phát sinh trong một ngày incremental load.', ['data-model', 'incremental-load', 'serialization']],
};

function build9() {
  const b = batches.find((v) => v.batchIndex === 9);
  const byPath = new Map(extracts[9].results.map((r) => [r.path, r]));
  const nodes = [];
  const edges = [];
  for (const f of b.files) {
    const r = byPath.get(f.path);
    const lines = r?.nonEmptyLines ?? f.sizeLines;
    const type = f.fileCategory === 'config' ? 'config' : f.fileCategory === 'docs' ? 'document' : 'file';
    nodes.push(node(fileId(f), type, fileName(f.path), f.path, fileSummaries9[f.path], fileTags9[f.path], complexity(lines)));
    if (!r || f.fileCategory !== 'code') continue;
    const exports = new Set((r.exports ?? []).map((v) => v.name));
    for (const fn of r.functions ?? []) {
      const span = fn.endLine - fn.startLine + 1;
      if (span < 10 && !exports.has(fn.name)) continue;
      const id = `function:${f.path}:${fn.name}`;
      nodes.push(node(id, 'function', fn.name, f.path, summarizeFunction(f.path, fn.name), functionTags(f.path, fn.name), complexity(span), {lineRange: [fn.startLine, fn.endLine]}));
      edges.push(edge(fileId(f), id, 'contains', 1.0));
      if (exports.has(fn.name)) edges.push(edge(fileId(f), id, 'exports', 0.8));
    }
    for (const cls of r.classes ?? []) {
      const span = cls.endLine - cls.startLine + 1;
      if (span < 20 && (cls.methods?.length ?? 0) < 2 && !exports.has(cls.name)) continue;
      const [summary, tags] = classInfo[cls.name] ?? [`Lớp ${cls.name} đóng gói trạng thái và hành vi chính của module.`, ['data-model', 'service', 'orchestration']];
      const id = `class:${f.path}:${cls.name}`;
      nodes.push(node(id, 'class', cls.name, f.path, summary, tags, complexity(span), {lineRange: [cls.startLine, cls.endLine]}));
      edges.push(edge(fileId(f), id, 'contains', 1.0));
      if (exports.has(cls.name)) edges.push(edge(fileId(f), id, 'exports', 0.8));
    }
  }
  for (const [sourcePath, targets] of Object.entries(b.batchImportData)) {
    for (const targetPath of targets) edges.push(edge(`file:${sourcePath}`, `file:${targetPath}`, 'imports', 0.7));
  }
  edges.push(edge('file:analytics_client_ui/frontend/index.html', 'file:analytics_client_ui/frontend/assets/styles.css', 'depends_on', 0.6));
  edges.push(edge('document:analytics_client_ui/README.md', 'file:analytics_client_ui/frontend/index.html', 'documents', 0.5));
  edges.push(edge('config:analytics_client_ui/backend/.env.example', 'file:analytics_client_ui/backend/__init__.py', 'configures', 0.6));
  edges.push(edge('file:pipelines/refresh_worker.py', 'file:tests/test_refresh_worker.py', 'tested_by', 0.5));
  edges.push(edge('file:pipelines/run_scheduled_refresh.py', 'file:tests/test_scheduled_refresh.py', 'tested_by', 0.5));
  edges.push(edge('file:scripts/seed_demo_data.py', 'file:tests/test_seed_demo_data.py', 'tested_by', 0.5));
  edges.push(edge('file:scripts/seed_incremental_orders.py', 'file:tests/test_seed_incremental_orders.py', 'tested_by', 0.5));
  return {nodes, edges};
}

const summaries10 = {
  'tests/test_scheduled_refresh.py': 'Kiểm thử danh sách bước refresh và hành vi logging/error của subprocess runner khi bước thành công hoặc thất bại.',
  'tests/test_seed_demo_data.py': 'Kiểm thử generator dữ liệu demo về số lượng, phạm vi ID, tính xác định, cân bằng tài chính và khoảng thời gian nửa mở.',
  'tests/test_seed_incremental_orders.py': 'Kiểm thử logic ngày và generator lô đơn tăng dần về ID, tổng tiền, trạng thái và giới hạn timestamp theo hiện tại.',
};

function build10() {
  const b = batches.find((v) => v.batchIndex === 10);
  const nodes = [];
  const edges = [];
  for (const r of extracts[10].results) {
    const fid = `file:${r.path}`;
    nodes.push(node(fid, 'file', fileName(r.path), r.path, summaries10[r.path], ['test', 'pytest', 'data-pipeline', 'validation'], complexity(r.nonEmptyLines)));
    const exports = new Set((r.exports ?? []).map((v) => v.name));
    for (const fn of r.functions ?? []) {
      const span = fn.endLine - fn.startLine + 1;
      if (span < 10 && !exports.has(fn.name)) continue;
      const id = `function:${r.path}:${fn.name}`;
      nodes.push(node(id, 'function', fn.name, r.path, summarizeFunction(r.path, fn.name), ['test', 'pytest', 'validation'], complexity(span), {lineRange: [fn.startLine, fn.endLine]}));
      edges.push(edge(fid, id, 'contains', 1.0));
      if (exports.has(fn.name)) edges.push(edge(fid, id, 'exports', 0.8));
    }
  }
  for (const [sourcePath, targets] of Object.entries(b.batchImportData)) {
    for (const targetPath of targets) edges.push(edge(`file:${sourcePath}`, `file:${targetPath}`, 'imports', 0.7));
  }
  const calls = [
    ['tests/test_scheduled_refresh.py', 'test_pipeline_steps_use_requested_months', 'pipelines/run_scheduled_refresh.py', 'pipeline_steps'],
    ['tests/test_scheduled_refresh.py', 'test_run_step_logs_success', 'pipelines/run_scheduled_refresh.py', 'run_step'],
    ['tests/test_scheduled_refresh.py', 'test_run_step_raises_and_logs_failure', 'pipelines/run_scheduled_refresh.py', 'run_step'],
    ['tests/test_seed_demo_data.py', 'sample_data', 'scripts/seed_demo_data.py', 'generate_data'],
    ['tests/test_seed_incremental_orders.py', 'test_days_from_start_includes_current_day', 'scripts/seed_incremental_orders.py', 'days_from_start'],
    ['tests/test_seed_incremental_orders.py', 'test_days_from_start_rejects_future_date', 'scripts/seed_incremental_orders.py', 'days_from_start'],
    ['tests/test_seed_incremental_orders.py', 'test_generate_daily_batch_has_consistent_totals_and_ids', 'scripts/seed_incremental_orders.py', 'generate_daily_batch'],
    ['tests/test_seed_incremental_orders.py', 'test_current_day_orders_do_not_exceed_now', 'scripts/seed_incremental_orders.py', 'generate_daily_batch'],
  ];
  for (const [sp, sf, tp, tf] of calls) edges.push(edge(`function:${sp}:${sf}`, `function:${tp}:${tf}`, 'calls', 0.8));
  return {nodes, edges};
}

function writeJson(name, value) {
  fs.writeFileSync(path.join(ua, 'intermediate', name), `${JSON.stringify(value, null, 2)}\n`);
}

writeJson('batch-7.json', build7());
writeJson('batch-8.json', build8());

const graph9 = build9();
const files9 = batches.find((v) => v.batchIndex === 9).files.map((f) => f.path).sort();
const partPaths = [files9.slice(0, 13), files9.slice(13)];
for (let i = 0; i < partPaths.length; i++) {
  const paths = new Set(partPaths[i]);
  const partNodes = graph9.nodes.filter((n) => paths.has(n.filePath));
  const ids = new Set(partNodes.map((n) => n.id));
  const partEdges = graph9.edges.filter((e) => ids.has(e.source));
  writeJson(`batch-9-part-${i + 1}.json`, {nodes: partNodes, edges: partEdges});
}

writeJson('batch-10.json', build10());
