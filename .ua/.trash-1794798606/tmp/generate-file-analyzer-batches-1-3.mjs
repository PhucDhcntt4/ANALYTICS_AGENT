import fs from "node:fs";
import path from "node:path";

const uaDir = path.resolve(".ua");
const batchesDoc = JSON.parse(fs.readFileSync(path.join(uaDir, "intermediate", "batches.json"), "utf8"));

const fileMeta = {
  "scripts/ask_direct.py": ["CLI tối giản để gửi trực tiếp một câu hỏi phân tích vào Analytics Agent và in kết quả có cấu trúc.", ["entry-point", "cli", "analytics-agent"]],
  "scripts/run_planner.py": ["CLI thử nghiệm riêng bước lập kế hoạch SQL, hiển thị plan cùng metadata nghiệp vụ mà planner tạo ra.", ["entry-point", "cli", "sql-planning"]],
  "scripts/show_catalog.py": ["Tiện ích dòng lệnh tải và hiển thị semantic catalog đã được xác thực để kiểm tra nhanh cấu hình nghiệp vụ.", ["entry-point", "cli", "semantic-catalog"]],
  "src/agent.py": ["Điều phối toàn bộ luồng Analytics Agent từ kiểm tra câu hỏi, lập kế hoạch, bảo vệ SQL, thực thi đến diễn giải kết quả; đồng thời chuẩn hóa tham số và trạng thái lỗi trả về.", ["service", "orchestration", "analytics-agent", "validation"]],
  "src/answerer.py": ["Chuyển kế hoạch và dữ liệu truy vấn thành câu trả lời phân tích có cấu trúc bằng Gemini, với các ràng buộc chống suy diễn khi dữ liệu rỗng hoặc quá lớn.", ["service", "gemini", "serialization", "validation"]],
  "src/config.py": ["Định nghĩa và nạp cấu hình runtime từ biến môi trường, gồm khóa Gemini, đường dẫn catalog, giới hạn dòng và timeout an toàn.", ["configuration", "environment", "validation", "runtime"]],
  "src/mcp_server.py": ["Công bố Analytics Agent dưới dạng MCP tool và khởi chạy FastMCP server qua giao tiếp stdio.", ["entry-point", "mcp-server", "api-handler", "service"]],
  "src/planner.py": ["Dùng Gemini sinh SQLPlan có kiểu, bổ sung metadata catalog và thực thi nhiều kiểm tra nhất quán về tham số, thời gian và yêu cầu làm rõ.", ["service", "sql-planning", "gemini", "validation"]],
  "src/prompt_loader.py": ["Nạp template prompt từ thư mục được phép, chặn path traversal và render nội dung với biến bắt buộc.", ["utility", "prompt-management", "security", "validation"]],
  "src/semantic.py": ["Tải, cache và xác thực semantic catalog gồm bảng, quan hệ và metric nghiệp vụ trước khi cung cấp đặc tả cho planner và tools.", ["semantic-catalog", "validation", "configuration", "cache"]],
  "src/tools.py": ["Cung cấp lớp công cụ phân tích mức cao để liệt kê schema, đọc metric, tra cứu giá trị chiều, kiểm tra SQL và thực thi truy vấn DuckDB chỉ đọc.", ["service", "analytics-tools", "duckdb", "validation"]],
  "tests/test_agent.py": ["Kiểm thử luồng điều phối của agent ở các nhánh thành công, làm rõ, dữ liệu rỗng, câu hỏi không hợp lệ, SQL bị từ chối và lỗi answerer.", ["test", "orchestration", "error-handling", "pytest"]],
  "tests/test_answerer.py": ["Kiểm thử answerer với Gemini giả lập, bao quát kết quả có cấu trúc và các trường hợp dữ liệu rỗng, quá lớn hoặc phản hồi thiếu trường.", ["test", "gemini", "validation", "pytest"]],
  "tests/test_mcp_server.py": ["Xác minh MCP server công bố đúng analytics tool và chuyển tiếp lời gọi đến agent.", ["test", "mcp-server", "integration", "pytest"]],
  "tests/test_planner.py": ["Kiểm thử planner sinh SQLPlan, tải dimension values, yêu cầu làm rõ thời gian và từ chối tham số hoặc phản hồi Gemini không nhất quán.", ["test", "sql-planning", "gemini", "pytest"]],
  "tests/test_prompt_loader.py": ["Kiểm thử việc nạp và render prompt, bao gồm thiếu biến template và phòng vệ path traversal.", ["test", "prompt-management", "security", "pytest"]],
  "tests/test_semantic.py": ["Xác minh semantic catalog demo mô tả chính xác metric doanh thu, tăng trưởng, đóng góp, trạng thái đơn và từ chối quan hệ sai.", ["test", "semantic-catalog", "business-metrics", "pytest"]],
  "tests/test_tools.py": ["Kiểm thử các analytics tools truy xuất schema, metric, quan hệ, distinct values và kiểm tra SQL.", ["test", "analytics-tools", "duckdb", "pytest"]],

  "pipelines/export_orders.py": ["Pipeline xuất đơn hàng từ PostgreSQL sang Parquet phân vùng theo tháng, kèm kiểm tra dữ liệu, thống kê phân vùng, ghi nguyên tử và manifest.", ["data-pipeline", "postgresql", "parquet", "export"]],
  "pipelines/export_products.py": ["Pipeline xuất dimension sản phẩm sang Parquet, xác thực bản ghi và file đầu ra rồi cập nhật manifest thống kê danh mục.", ["data-pipeline", "postgresql", "parquet", "dimension"]],
  "pipelines/export_sales_items.py": ["Pipeline xuất chi tiết bán hàng từ PostgreSQL sang Parquet theo tháng, kiểm tra tính hợp lệ và ghi thống kê cùng manifest để phục vụ phân tích.", ["data-pipeline", "postgresql", "parquet", "fact-table"]],
  "pipelines/export_stores.py": ["Pipeline xuất dimension cửa hàng sang Parquet với xác thực khóa, schema Arrow và kiểm tra lại file đã ghi.", ["data-pipeline", "postgresql", "parquet", "dimension"]],
  "pipelines/refresh_recent_partitions.py": ["Điều phối refresh các phân vùng gần đây cho orders và sales_items, dùng khóa chống chạy đồng thời và cập nhật dimension trước fact để giữ toàn vẹn tham chiếu.", ["data-pipeline", "incremental-refresh", "orchestration", "locking"]],
  "pipelines/source_config.py": ["Định nghĩa cấu hình kết nối PostgreSQL nguồn và nạp DSN bắt buộc từ môi trường.", ["configuration", "postgresql", "environment", "data-pipeline"]],
  "pipelines/source_database.py": ["Khởi tạo SQLAlchemy engine cho cơ sở dữ liệu nguồn và cung cấp phép kiểm tra kết nối dùng chung cho các pipeline.", ["database", "sqlalchemy", "postgresql", "connection"]],
  "scripts/check_database.py": ["CLI chẩn đoán kết nối và khảo sát các bảng chính trong PostgreSQL nguồn trước khi chạy pipeline xuất dữ liệu.", ["entry-point", "database", "diagnostics", "cli"]],
  "scripts/test_connection.py": ["Kiểm tra nhanh khả năng kết nối PostgreSQL nguồn và trả mã lỗi phù hợp cho thao tác vận hành.", ["entry-point", "database", "health-check", "cli"]],
  "scripts/test_orders_parquet.py": ["Đối soát số liệu và metric orders giữa PostgreSQL và Parquet để phát hiện sai lệch sau export.", ["data-quality", "parquet", "postgresql", "validation"]],
  "scripts/test_products_parquet.py": ["Đối soát dimension products giữa PostgreSQL, Parquet và manifest, bao gồm số dòng và phân bố danh mục.", ["data-quality", "parquet", "postgresql", "validation"]],
  "scripts/test_sales_items_parquet.py": ["Bộ kiểm tra toàn diện cho sales_items Parquet: so sánh dòng và metric với PostgreSQL, kiểm tra tham chiếu, manifest và khoảng thời gian gần đây.", ["data-quality", "parquet", "postgresql", "referential-integrity"]],
  "tests/test_refresh_recent_partitions.py": ["Kiểm thử phép tính tháng, hợp nhất thống kê phân vùng, thứ tự refresh và cơ chế khóa của pipeline incremental refresh.", ["test", "incremental-refresh", "locking", "pytest"]],
  "tests/test_sales_items_parquet_quick.py": ["Kiểm thử nhanh lựa chọn khoảng tháng gần đây và validation tham số months_back cho công cụ đối soát sales_items.", ["test", "date-time", "data-quality", "pytest"]],

  "scripts/inspect_schema.py": ["CLI liệt kê các DuckDB view phân tích và in mô tả cột, kiểu dữ liệu cùng metadata nghiệp vụ của từng view.", ["entry-point", "duckdb", "schema-inspection", "cli"]],
  "scripts/run_golden_eval.py": ["Chạy bộ golden evaluation, gọi Analytics Agent cho từng case rồi so sánh kết quả với truy vấn tham chiếu theo tolerance số học.", ["evaluation", "analytics-agent", "regression-test", "cli"]],
  "scripts/test_dataset_catalog.py": ["Kiểm tra tích hợp dataset catalog, manifest và đường dẫn Parquet trước khi khởi tạo DuckDB runtime.", ["data-quality", "dataset-catalog", "validation", "integration"]],
  "scripts/test_duckdb_runtime.py": ["Kiểm tra DuckDB runtime tạo đúng view, quan hệ và số dòng, đồng thời xác minh khóa cấu hình cùng hạn chế truy cập ngoài.", ["duckdb", "runtime", "security", "integration"]],
  "scripts/test_executor.py": ["CLI smoke test cho DuckDB executor bằng một truy vấn có tham số và hiển thị kết quả chuẩn hóa.", ["entry-point", "duckdb", "smoke-test", "cli"]],
  "src/dataset_catalog.py": ["Nạp và xác thực catalog dataset Parquet, bảo vệ đường dẫn trong data lake, kiểm tra manifest, schema cột và quan hệ giữa dataset.", ["dataset-catalog", "validation", "parquet", "security"]],
  "src/duckdb_executor.py": ["Thực thi SQL DuckDB đã được kiểm tra với tham số ràng buộc, giới hạn dòng và chuyển đổi kiểu kết quả sang biểu diễn JSON an toàn.", ["duckdb", "query-execution", "validation", "serialization"]],
  "src/duckdb_runtime.py": ["Tạo kết nối DuckDB chỉ đọc theo catalog và dựng các view trên Parquet với cấu hình an toàn, schema phân tích cố định và context manager quản lý vòng đời.", ["duckdb", "runtime", "parquet", "security"]],
  "src/duckdb_schema_tools.py": ["Cung cấp API liệt kê và mô tả DuckDB view, kết hợp schema runtime với semantic catalog để trả metadata cột và metric.", ["duckdb", "schema-inspection", "semantic-catalog", "service"]],
  "src/duckdb_sql_guard.py": ["Phân tích AST SQL để chỉ cho phép truy vấn phân tích an toàn trên dataset được duyệt, kiểm tra cột, CTE, hàm nguy hiểm, SELECT * và quy tắc metric doanh thu.", ["security", "sql-validation", "duckdb", "ast"]],
  "tests/test_duckdb_executor.py": ["Kiểm thử parameter binding, chuẩn hóa kiểu dữ liệu, thực thi truy vấn an toàn, giới hạn dòng và các metric DuckDB quan trọng.", ["test", "duckdb", "query-execution", "pytest"]],
  "tests/test_duckdb_schema_tools.py": ["Kiểm thử việc liệt kê và mô tả DuckDB view cùng nhánh từ chối view không tồn tại.", ["test", "duckdb", "schema-inspection", "pytest"]],
  "tests/test_duckdb_sql_guard.py": ["Bộ kiểm thử chính sách SQL guard, bao quát truy vấn hợp lệ, CTE, hàm phân tích và hàng loạt mẫu SQL nguy hiểm hoặc không được duyệt.", ["test", "sql-validation", "security", "pytest"]],
};

function complexityFromLines(lines) {
  if (lines > 200) return "complex";
  if (lines >= 50) return "moderate";
  return "simple";
}

function fileComplexity(result) {
  const structural = (result.metrics?.functionCount ?? 0) + (result.metrics?.classCount ?? 0);
  if (result.nonEmptyLines > 200 || structural >= 15) return "complex";
  if (result.nonEmptyLines >= 50 || structural >= 6) return "moderate";
  return "simple";
}

function subject(name) {
  return name.replace(/^_+/, "").replaceAll("_", " ");
}

function purposeFor(filePath) {
  return fileMeta[filePath]?.[0].replace(/[.;]$/, "").toLowerCase() ?? `mô-đun ${filePath}`;
}

function functionSummary(fn, filePath) {
  const n = fn.name;
  const s = subject(n);
  const purpose = purposeFor(filePath);
  if (n === "main") return `Điều phối entry point dòng lệnh của ${path.basename(filePath)}, từ khởi tạo phụ thuộc đến in kết quả hoặc báo lỗi.`;
  if (n.startsWith("test_")) return `Kiểm thử trường hợp ${subject(n.slice(5))} trong phạm vi của ${path.basename(filePath)}.`;
  if (n.startsWith("validate_") || n.startsWith("check_") || n.startsWith("_validate_")) return `Xác thực ${s.replace(/^(validate|check) /, "")} và báo lỗi khi dữ liệu hoặc chính sách không được đáp ứng.`;
  if (n.startsWith("read_") || n.startsWith("load_") || n.startsWith("list_") || n.startsWith("describe_") || n.startsWith("get_")) return `Đọc hoặc tổng hợp ${s.replace(/^(read|load|list|describe|get) /, "")} phục vụ ${purpose}.`;
  if (n.startsWith("write_") || n.startsWith("export_") || n.startsWith("refresh_") || n.startsWith("apply_")) return `Thực hiện bước ${s} của pipeline, bảo toàn các kiểm tra và metadata đầu ra liên quan.`;
  if (n.startsWith("create_") || n.startsWith("build_")) return `Tạo ${s.replace(/^(create|build) /, "")} theo cấu hình và metadata đã được xác thực.`;
  if (n.startsWith("parse_") || n.startsWith("normalize_") || n.startsWith("_quote_") || n.startsWith("_resolve_") || n.startsWith("_jsonable")) return `Chuẩn hóa ${s} thành biểu diễn an toàn để các bước phía sau sử dụng.`;
  if (n.startsWith("execute_") || n.startsWith("ask_") || n.startsWith("plan_") || n.startsWith("explain_") || n.startsWith("evaluate_")) return `Điều phối nghiệp vụ ${s} và trả kết quả có cấu trúc cho thành phần gọi.`;
  if (n.includes("month") || n.includes("date") || n.includes("range") || n.startsWith("next_") || n.startsWith("shift_")) return `Tính toán ${s} theo quy tắc thời gian của pipeline.`;
  if (n.startsWith("compare_") || n.endsWith("_equal")) return `So sánh ${s} và phát hiện sai lệch vượt ngoài điều kiện cho phép.`;
  return `Đóng gói logic ${s} phục vụ ${purpose}.`;
}

function functionTags(name) {
  if (name === "main") return ["entry-point", "cli", "orchestration"];
  if (name.startsWith("test_")) return ["test", "validation", "pytest"];
  if (/^(validate_|check_|_validate_|_contains_|_business_is_verified)/.test(name)) return ["validation", "security", "python"];
  if (/^(read_|load_|list_|describe_|get_|catalog|table_spec|metric_spec|dataset_spec)/.test(name)) return ["data-access", "query", "python"];
  if (/^(write_|export_|refresh_|apply_)/.test(name)) return ["data-pipeline", "export", "python"];
  if (/^(create_|build_)/.test(name)) return ["factory", "construction", "python"];
  if (/^(parse_|normalize_|_quote_|_resolve_|_jsonable|to_decimal|decimal_value)/.test(name)) return ["utility", "normalization", "python"];
  if (/^(execute_|ask_|plan_|explain_|evaluate_)/.test(name)) return ["service", "orchestration", "python"];
  if (/(month|date|range)/.test(name)) return ["date-time", "utility", "python"];
  if (/^(compare_|values_equal)/.test(name)) return ["comparison", "data-quality", "python"];
  return ["utility", "business-logic", "python"];
}

function classSummary(cls, filePath) {
  if (cls.name.endsWith("Error") || cls.name.endsWith("Rejected")) return `Ngoại lệ miền biểu diễn lỗi được phát hiện bởi ${path.basename(filePath)}.`;
  if (cls.name.startsWith("Fake")) return `Test double mô phỏng ${cls.name.replace(/^Fake/, "")} để kiểm thử không phụ thuộc dịch vụ thật.`;
  if (cls.name.includes("Settings")) return "Mô hình cấu hình có kiểu cho các tham số kết nối và runtime của pipeline.";
  if (cls.name.includes("Plan") || cls.name.includes("Parameter")) return `Mô hình dữ liệu có kiểu cho ${subject(cls.name)} được trao đổi trong luồng lập kế hoạch SQL.`;
  if (cls.name.startsWith("Checked")) return "Mô hình kết quả SQL đã vượt qua guard, mang truy vấn chuẩn hóa và fingerprint phục vụ thực thi an toàn.";
  return `Mô hình ${cls.name} được ${path.basename(filePath)} sử dụng để biểu diễn dữ liệu có cấu trúc.`;
}

function classTags(name) {
  if (name.endsWith("Error") || name.endsWith("Rejected")) return ["error-handling", "validation", "python"];
  if (name.startsWith("Fake")) return ["test-double", "test", "python"];
  if (name.includes("Settings")) return ["configuration", "data-model", "python"];
  if (name.includes("Plan") || name.includes("Parameter") || name.startsWith("Checked")) return ["data-model", "validation", "python"];
  return ["data-model", "python", "type-definition"];
}

function edge(source, target, type, weight) {
  return { source, target, type, direction: "forward", weight };
}

function makeGraph(batch) {
  const extraction = JSON.parse(fs.readFileSync(path.join(uaDir, "tmp", `ua-file-extract-results-${batch.batchIndex}.json`), "utf8"));
  const nodes = [];
  const edges = [];
  const nodeIds = new Set();
  const exportedByFile = new Map();

  for (const result of extraction.results) {
    const meta = fileMeta[result.path];
    if (!meta) throw new Error(`Thiếu metadata cho ${result.path}`);
    const fileId = `file:${result.path}`;
    const fileNode = {
      id: fileId,
      type: "file",
      name: path.basename(result.path),
      filePath: result.path,
      summary: meta[0],
      tags: meta[1],
      complexity: fileComplexity(result),
    };
    nodes.push(fileNode);
    nodeIds.add(fileId);

    const exported = new Set((result.exports ?? []).map((item) => item.name));
    exportedByFile.set(result.path, exported);

    for (const fn of result.functions ?? []) {
      const span = fn.endLine - fn.startLine + 1;
      if (span < 10 && !exported.has(fn.name)) continue;
      const id = `function:${result.path}:${fn.name}`;
      nodes.push({
        id,
        type: "function",
        name: fn.name,
        filePath: result.path,
        lineRange: [fn.startLine, fn.endLine],
        summary: functionSummary(fn, result.path),
        tags: functionTags(fn.name),
        complexity: complexityFromLines(span),
      });
      nodeIds.add(id);
      edges.push(edge(fileId, id, "contains", 1.0));
      if (exported.has(fn.name)) edges.push(edge(fileId, id, "exports", 0.8));
    }

    for (const cls of result.classes ?? []) {
      const span = cls.endLine - cls.startLine + 1;
      if (span < 20 && (cls.methods?.length ?? 0) < 2 && !exported.has(cls.name)) continue;
      const id = `class:${result.path}:${cls.name}`;
      nodes.push({
        id,
        type: "class",
        name: cls.name,
        filePath: result.path,
        lineRange: [cls.startLine, cls.endLine],
        summary: classSummary(cls, result.path),
        tags: classTags(cls.name),
        complexity: complexityFromLines(span),
      });
      nodeIds.add(id);
      edges.push(edge(fileId, id, "contains", 1.0));
      if (exported.has(cls.name)) edges.push(edge(fileId, id, "exports", 0.8));
    }

    for (const importedPath of batch.batchImportData[result.path] ?? []) {
      edges.push(edge(fileId, `file:${importedPath}`, "imports", 0.7));
      if (result.path.startsWith("tests/")) {
        // Merge sẽ chuẩn hóa chiều test -> production thành production -> test.
        edges.push(edge(fileId, `file:${importedPath}`, "tested_by", 0.5));
      }
    }
  }

  // Dùng neighborMap để tạo calls xuyên batch khi call graph khớp chính xác symbol công khai.
  for (const result of extraction.results) {
    const localFunctions = new Set((result.functions ?? []).map((fn) => fn.name));
    for (const neighbor of batch.neighborMap?.[result.path] ?? []) {
      const symbols = new Set(neighbor.symbols ?? []);
      for (const call of result.callGraph ?? []) {
        if (!symbols.has(call.callee) || !localFunctions.has(call.caller)) continue;
        const source = `function:${result.path}:${call.caller}`;
        if (!nodeIds.has(source)) continue;
        const prefix = /^[A-Z]/.test(call.callee) ? "class" : "function";
        edges.push(edge(source, `${prefix}:${neighbor.path}:${call.callee}`, "calls", 0.8));
      }
    }
  }

  return { nodes, edges, extraction };
}

function validateGraph(batch, graph) {
  const ids = new Set(graph.nodes.map((n) => n.id));
  if (ids.size !== graph.nodes.length) throw new Error(`Batch ${batch.batchIndex}: node ID trùng`);
  const batchFiles = new Set(batch.files.map((f) => f.path));
  for (const f of batch.files) {
    if (!graph.nodes.some((n) => n.filePath === f.path && n.id.endsWith(f.path))) {
      throw new Error(`Batch ${batch.batchIndex}: thiếu node file ${f.path}`);
    }
  }
  const expectedImports = Object.values(batch.batchImportData).reduce((sum, list) => sum + list.length, 0);
  const actualImports = graph.edges.filter((e) => e.type === "imports").length;
  if (expectedImports !== actualImports) throw new Error(`Batch ${batch.batchIndex}: imports ${actualImports}/${expectedImports}`);
  for (const e of graph.edges) {
    if (e.source === e.target) throw new Error(`Batch ${batch.batchIndex}: self edge ${e.source}`);
    if (!["contains", "imports", "calls", "inherits", "implements", "exports", "depends_on", "tested_by", "configures", "documents", "deploys", "migrates", "triggers", "defines_schema", "serves", "provisions", "routes", "related"].includes(e.type)) {
      throw new Error(`Batch ${batch.batchIndex}: edge type sai ${e.type}`);
    }
  }
  return { expectedImports, actualImports, batchFiles };
}

function writeParts(batch, graph) {
  const partCount = Math.ceil(Math.max(graph.nodes.length / 60, graph.edges.length / 120));
  const sortedFiles = [...batch.files].sort((a, b) => a.path.localeCompare(b.path)).map((f) => f.path);
  const chunkSize = Math.ceil(sortedFiles.length / partCount);
  const outputs = [];
  for (let i = 0; i < partCount; i += 1) {
    const fileSet = new Set(sortedFiles.slice(i * chunkSize, (i + 1) * chunkSize));
    if (fileSet.size === 0) continue;
    const partNodes = graph.nodes.filter((n) => fileSet.has(n.filePath));
    const sourceIds = new Set(partNodes.map((n) => n.id));
    const partEdges = graph.edges.filter((e) => sourceIds.has(e.source));
    const fragment = { nodes: partNodes, edges: partEdges };
    const filename = partCount === 1 ? `batch-${batch.batchIndex}.json` : `batch-${batch.batchIndex}-part-${i + 1}.json`;
    const outPath = path.join(uaDir, "intermediate", filename);
    fs.writeFileSync(outPath, `${JSON.stringify(fragment, null, 2)}\n`, "utf8");
    const parsed = JSON.parse(fs.readFileSync(outPath, "utf8"));
    const localIds = new Set(parsed.nodes.map((node) => node.id));
    const allowedNodeTypes = new Set(["file", "function", "class", "config", "document", "service", "table", "endpoint", "pipeline", "schema", "resource"]);
    const allowedComplexity = new Set(["simple", "moderate", "complex"]);
    const importPaths = new Set(Object.values(batch.batchImportData).flat());
    const neighborPaths = new Set();
    const neighborSymbols = new Set();
    for (const neighbors of Object.values(batch.neighborMap ?? {})) {
      for (const neighbor of neighbors) {
        neighborPaths.add(neighbor.path);
        for (const symbol of neighbor.symbols ?? []) neighborSymbols.add(`${neighbor.path}:${symbol}`);
      }
    }
    for (const node of parsed.nodes) {
      if (!node.id || !allowedNodeTypes.has(node.type) || !node.name || !node.summary) throw new Error(`${filename}: node thiếu trường bắt buộc ${node.id ?? "<unknown>"}`);
      if (!Array.isArray(node.tags) || node.tags.length < 3 || node.tags.length > 5 || node.tags.some((tag) => !/^[a-z0-9]+(?:-[a-z0-9]+)*$/.test(tag))) throw new Error(`${filename}: tags không hợp lệ ở ${node.id}`);
      if (!allowedComplexity.has(node.complexity)) throw new Error(`${filename}: complexity không hợp lệ ở ${node.id}`);
      if (["file", "config", "document", "service", "pipeline", "schema", "resource"].includes(node.type) && !node.filePath) throw new Error(`${filename}: thiếu filePath ở ${node.id}`);
      if (["function", "class"].includes(node.type) && (!Array.isArray(node.lineRange) || node.lineRange.length !== 2)) throw new Error(`${filename}: thiếu lineRange ở ${node.id}`);
    }
    for (const item of parsed.edges) {
      if (!localIds.has(item.source)) throw new Error(`${filename}: source không thuộc part ${item.source}`);
      if (item.direction !== "forward") throw new Error(`${filename}: direction không hợp lệ ở ${item.source}`);
      if (localIds.has(item.target)) continue;
      const fileMatch = /^file:(.+)$/.exec(item.target);
      if (fileMatch && (importPaths.has(fileMatch[1]) || neighborPaths.has(fileMatch[1]))) continue;
      const symbolMatch = /^(?:function|class):(.+):([^:]+)$/.exec(item.target);
      if (symbolMatch && neighborSymbols.has(`${symbolMatch[1]}:${symbolMatch[2]}`)) continue;
      throw new Error(`${filename}: target không được batchImportData/neighborMap xác nhận: ${item.target}`);
    }
    outputs.push({ filename, nodes: partNodes.length, edges: partEdges.length });
  }
  const writtenNodes = outputs.reduce((sum, o) => sum + o.nodes, 0);
  const writtenEdges = outputs.reduce((sum, o) => sum + o.edges, 0);
  if (writtenNodes !== graph.nodes.length || writtenEdges !== graph.edges.length) {
    throw new Error(`Batch ${batch.batchIndex}: phân part làm mất node/edge (${writtenNodes}/${graph.nodes.length}, ${writtenEdges}/${graph.edges.length})`);
  }
  return outputs;
}

const report = [];
for (const batchIndex of [1, 2, 3]) {
  const batch = batchesDoc.batches.find((item) => item.batchIndex === batchIndex);
  if (!batch) throw new Error(`Không tìm thấy batch ${batchIndex}`);
  const graph = makeGraph(batch);
  const counts = validateGraph(batch, graph);
  const outputs = writeParts(batch, graph);
  report.push({
    batchIndex,
    files: batch.files.length,
    nodes: graph.nodes.length,
    edges: graph.edges.length,
    imports: `${counts.actualImports}/${counts.expectedImports}`,
    skipped: graph.extraction.filesSkipped ?? [],
    outputs,
  });
}

console.log(JSON.stringify(report, null, 2));
