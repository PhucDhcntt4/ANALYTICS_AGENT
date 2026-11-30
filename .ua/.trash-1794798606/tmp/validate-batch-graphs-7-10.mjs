import fs from 'node:fs';
import path from 'node:path';

const root = 'C:\\D\\ĐÔNG HẢI\\DATA\\analytics_agent_mcp';
const ua = path.join(root, '.ua');
const batches = JSON.parse(fs.readFileSync(path.join(ua, 'intermediate', 'batches.json'), 'utf8')).batches;
const outputNames = ['batch-7.json', 'batch-8.json', 'batch-9-part-1.json', 'batch-9-part-2.json', 'batch-10.json'];
const validTypes = new Set(['file', 'function', 'class', 'config', 'document', 'service', 'table', 'endpoint', 'pipeline', 'schema', 'resource']);
const validComplexity = new Set(['simple', 'moderate', 'complex']);
const edgeWeight = {contains: 1, imports: 0.7, calls: 0.8, inherits: 0.9, implements: 0.9, exports: 0.8, depends_on: 0.6, tested_by: 0.5, configures: 0.6, documents: 0.5, deploys: 0.7, migrates: 0.7, triggers: 0.6, defines_schema: 0.8, serves: 0.7, provisions: 0.7, routes: 0.6, related: 0.5};
const loaded = outputNames.map((name) => [name, JSON.parse(fs.readFileSync(path.join(ua, 'intermediate', name), 'utf8'))]);
const errors = [];

for (const [name, graph] of loaded) {
  if (!Array.isArray(graph.nodes) || !Array.isArray(graph.edges)) errors.push(`${name}: missing arrays`);
  if (graph.nodes.length > 60) errors.push(`${name}: ${graph.nodes.length} nodes > 60`);
  if (graph.edges.length > 120) errors.push(`${name}: ${graph.edges.length} edges > 120`);
  const ids = new Set();
  for (const n of graph.nodes) {
    if (ids.has(n.id)) errors.push(`${name}: duplicate node ${n.id}`);
    ids.add(n.id);
    if (!validTypes.has(n.type)) errors.push(`${name}: invalid node type ${n.type}`);
    if (!n.id || !n.name || !n.summary || !Array.isArray(n.tags) || n.tags.length < 3 || n.tags.length > 5 || !validComplexity.has(n.complexity)) errors.push(`${name}: invalid required fields ${n.id}`);
    if ((n.type === 'function' || n.type === 'class') && (!Array.isArray(n.lineRange) || n.lineRange.length !== 2)) errors.push(`${name}: missing lineRange ${n.id}`);
  }
  for (const e of graph.edges) {
    if (!ids.has(e.source)) errors.push(`${name}: nonlocal source ${e.source}`);
    if (e.source === e.target) errors.push(`${name}: self edge ${e.source}`);
    if (!(e.type in edgeWeight) || e.direction !== 'forward' || e.weight !== edgeWeight[e.type]) errors.push(`${name}: invalid edge fields ${JSON.stringify(e)}`);
  }
}

for (const batchIndex of [7, 8, 9, 10]) {
  const b = batches.find((v) => v.batchIndex === batchIndex);
  const graphs = loaded.filter(([name]) => name === `batch-${batchIndex}.json` || name.startsWith(`batch-${batchIndex}-part-`)).map(([, graph]) => graph);
  const nodes = graphs.flatMap((g) => g.nodes);
  const edges = graphs.flatMap((g) => g.edges);
  const nodePaths = new Set(nodes.map((n) => n.filePath));
  for (const f of b.files) if (!nodePaths.has(f.path)) errors.push(`batch ${batchIndex}: no node for ${f.path}`);
  const expectedImports = b.files.filter((f) => f.fileCategory === 'code').reduce((sum, f) => sum + (b.batchImportData[f.path]?.length ?? 0), 0);
  const actualImports = edges.filter((e) => e.type === 'imports').length;
  if (actualImports !== expectedImports) errors.push(`batch ${batchIndex}: imports ${actualImports} != ${expectedImports}`);

  const allowedPaths = new Set([...Object.keys(b.batchImportData), ...Object.values(b.batchImportData).flat(), ...Object.keys(b.neighborMap ?? {})]);
  const allowedSymbols = new Set();
  for (const neighbors of Object.values(b.neighborMap ?? {})) {
    for (const neighbor of neighbors) {
      allowedPaths.add(neighbor.path);
      for (const symbol of neighbor.symbols ?? []) allowedSymbols.add(`${neighbor.path}:${symbol}`);
    }
  }
  for (const [name, graph] of loaded.filter(([n]) => n === `batch-${batchIndex}.json` || n.startsWith(`batch-${batchIndex}-part-`))) {
    const local = new Set(graph.nodes.map((n) => n.id));
    for (const e of graph.edges) {
      if (local.has(e.target)) continue;
      const fileMatch = /^file:(.+)$/.exec(e.target);
      const symbolMatch = /^(?:function|class):(.+):([^:]+)$/.exec(e.target);
      if (fileMatch && allowedPaths.has(fileMatch[1])) continue;
      if (symbolMatch && allowedSymbols.has(`${symbolMatch[1]}:${symbolMatch[2]}`)) continue;
      errors.push(`${name}: unvalidated target ${e.target}`);
    }
  }
  console.log(`batch ${batchIndex}: nodes=${nodes.length} edges=${edges.length} imports=${actualImports}/${expectedImports}`);
}

if (errors.length) {
  console.error(errors.join('\n'));
  process.exit(1);
}
console.log('validation=ok');
