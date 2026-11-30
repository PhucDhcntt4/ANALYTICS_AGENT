const fs = require('fs');

const [inputPath, resultsPath, outputPath] = process.argv.slice(2);

function normalize(value) {
  return String(value || '').replace(/\\/g, '/').replace(/^\.\//, '');
}

try {
  if (!inputPath || !resultsPath || !outputPath) {
    throw new Error('Usage: node ua-arch-assign.js <input.json> <results.json> <layers.json>');
  }
  const input = JSON.parse(fs.readFileSync(inputPath, 'utf8'));
  const results = JSON.parse(fs.readFileSync(resultsPath, 'utf8'));
  if (!results.scriptCompleted) throw new Error('Structural analysis did not complete');

  const layers = [
    {
      id: 'layer:ui',
      name: 'Giao diện Analytics Client UI',
      description: 'Giao diện web, backend Starlette, MCP client và các module JavaScript/CSS phục vụ trải nghiệm hỏi đáp phân tích.',
      nodeIds: [],
    },
    {
      id: 'layer:ai-agent',
      name: 'Lõi AI Analytics Agent',
      description: 'Điều phối Gemini, bảo vệ và thực thi DuckDB SQL trên Parquet, cung cấp công cụ phân tích và MCP Server.',
      nodeIds: [],
    },
    {
      id: 'layer:semantic-prompts',
      name: 'Ngữ nghĩa và Prompt AI',
      description: 'Định nghĩa catalog dữ liệu, KPI nghiệp vụ và các system prompt an toàn cho planner cùng answerer.',
      nodeIds: [],
    },
    {
      id: 'layer:data-pipeline',
      name: 'Pipeline Xuất và Làm mới Dữ liệu',
      description: 'Xuất dữ liệu PostgreSQL sang Parquet, làm mới phân vùng, lập lịch worker và quản lý kết nối nguồn bằng SQLAlchemy.',
      nodeIds: [],
    },
    {
      id: 'layer:data',
      name: 'Mô hình và Khởi tạo Dữ liệu SQL',
      description: 'Định nghĩa database, bảng nguồn, analytics view, quyền chỉ đọc và truy vấn kiểm chứng cho dữ liệu demo PostgreSQL.',
      nodeIds: [],
    },
    {
      id: 'layer:operations',
      name: 'CLI Vận hành và Chẩn đoán',
      description: 'Cung cấp các entry point để khởi tạo dữ liệu, chạy Agent/planner, seed dữ liệu và kiểm tra catalog hoặc kết nối.',
      nodeIds: [],
    },
    {
      id: 'layer:evaluation',
      name: 'Đánh giá và Hồi quy AI',
      description: 'Lưu golden cases, kết quả đánh giá lịch sử và công cụ hồi quy chất lượng lập kế hoạch SQL cùng câu trả lời nghiệp vụ.',
      nodeIds: [],
    },
    {
      id: 'layer:test',
      name: 'Kiểm thử và Đối soát Chất lượng',
      description: 'Bao phủ Pytest, smoke test, kiểm thử tích hợp và các phép đối soát PostgreSQL–Parquet cho Agent, pipeline, MCP và UI.',
      nodeIds: [],
    },
    {
      id: 'layer:config',
      name: 'Cấu hình Dự án và Phân tích',
      description: 'Tập hợp mẫu biến môi trường và quy tắc Understand Anything điều khiển runtime, phạm vi phân tích và bản địa hóa đồ thị.',
      nodeIds: [],
    },
    {
      id: 'layer:documentation',
      name: 'Tài liệu và Khai báo Phụ thuộc',
      description: 'Mô tả kiến trúc, cách cài đặt và vận hành hệ thống, đồng thời khai báo phụ thuộc Python cho dự án và backend UI.',
      nodeIds: [],
    },
  ];
  const byId = Object.fromEntries(layers.map((layer) => [layer.id, layer]));

  function selectLayer(node) {
    const filePath = normalize(node.filePath || node.name);
    const lower = filePath.toLowerCase();

    if (lower.startsWith('src/')) return 'layer:ai-agent';
    if (lower.startsWith('pipelines/')) return 'layer:data-pipeline';
    if (lower.startsWith('sql/')) return 'layer:data';
    if (lower.startsWith('prompts/') || lower.startsWith('semantics/')) return 'layer:semantic-prompts';
    if (lower.startsWith('evaluation/') || lower === 'scripts/run_golden_eval.py') return 'layer:evaluation';
    if (
      lower.startsWith('tests/') ||
      lower.startsWith('analytics_client_ui/backend/tests/') ||
      /^scripts\/test_[^/]*\.py$/.test(lower)
    ) return 'layer:test';
    if (lower === 'init_db.py' || lower.startsWith('scripts/')) return 'layer:operations';
    if (lower.startsWith('analytics_client_ui/')) {
      if (node.type === 'document') return 'layer:documentation';
      if (node.type === 'config') return 'layer:config';
      return 'layer:ui';
    }
    if (lower.startsWith('.ua/')) return 'layer:config';
    if (node.type === 'document') return 'layer:documentation';
    if (node.type === 'config') return 'layer:config';
    throw new Error(`No semantic layer rule matched ${node.id} (${filePath})`);
  }

  for (const node of input.fileNodes) byId[selectLayer(node)].nodeIds.push(node.id);
  for (const layer of layers) layer.nodeIds.sort((a, b) => a.localeCompare(b));

  const inputIds = input.fileNodes.map((node) => node.id);
  const assignedIds = layers.flatMap((layer) => layer.nodeIds);
  const assignmentCounts = assignedIds.reduce((counts, id) => {
    counts[id] = (counts[id] || 0) + 1;
    return counts;
  }, {});
  const missing = inputIds.filter((id) => !assignmentCounts[id]);
  const duplicates = Object.entries(assignmentCounts).filter(([, count]) => count !== 1);
  const invented = assignedIds.filter((id) => !inputIds.includes(id));

  if (layers.length < 3 || layers.length > 10) throw new Error(`Invalid layer count: ${layers.length}`);
  if (layers.some((layer) => layer.nodeIds.length === 0)) throw new Error('At least one layer is empty');
  if (missing.length || duplicates.length || invented.length) {
    throw new Error(JSON.stringify({ missing, duplicates, invented }));
  }
  if (assignedIds.length !== results.fileStats.totalFileNodes) {
    throw new Error(`Assigned ${assignedIds.length}, structural analysis reports ${results.fileStats.totalFileNodes}`);
  }

  fs.writeFileSync(outputPath, `${JSON.stringify(layers, null, 2)}\n`, 'utf8');
  process.stdout.write(JSON.stringify({
    layers: layers.map((layer) => ({ id: layer.id, name: layer.name, count: layer.nodeIds.length })),
    totalAssigned: assignedIds.length,
    missing: missing.length,
    duplicates: duplicates.length,
    invented: invented.length,
  }));
} catch (error) {
  process.stderr.write(`${error.stack || error.message}\n`);
  process.exit(1);
}
