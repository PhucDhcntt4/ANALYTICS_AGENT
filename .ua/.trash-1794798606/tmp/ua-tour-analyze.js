#!/usr/bin/env node
const fs = require('fs');
const path = require('path');

const [inputPath, outputPath] = process.argv.slice(2);
if (!inputPath || !outputPath) {
  process.stderr.write('Usage: node ua-tour-analyze.js <input.json> <output.json>\n');
  process.exit(1);
}

try {
  const input = JSON.parse(fs.readFileSync(inputPath, 'utf8'));
  const nodes = Array.isArray(input.nodes) ? input.nodes : [];
  const edges = Array.isArray(input.edges) ? input.edges : [];
  const layers = Array.isArray(input.layers) ? input.layers : [];
  if (!nodes.length) throw new Error('Input must contain a non-empty nodes array.');

  const nodeById = new Map(nodes.map((node) => [node.id, node]));
  const validEdges = edges.filter((edge) => nodeById.has(edge.source) && nodeById.has(edge.target));
  const fanIn = new Map(nodes.map((node) => [node.id, 0]));
  const fanOut = new Map(nodes.map((node) => [node.id, 0]));
  for (const edge of validEdges) {
    fanOut.set(edge.source, fanOut.get(edge.source) + 1);
    fanIn.set(edge.target, fanIn.get(edge.target) + 1);
  }

  const ranking = (counts, field) => nodes
    .map((node) => ({ id: node.id, [field]: counts.get(node.id), name: node.name }))
    .sort((a, b) => b[field] - a[field] || a.id.localeCompare(b.id))
    .slice(0, 20);
  const fanInRanking = ranking(fanIn, 'fanIn');
  const fanOutRanking = ranking(fanOut, 'fanOut');

  const sortedOut = [...nodes].sort((a, b) => fanOut.get(b.id) - fanOut.get(a.id) || a.id.localeCompare(b.id));
  const sortedIn = [...nodes].sort((a, b) => fanIn.get(a.id) - fanIn.get(b.id) || a.id.localeCompare(b.id));
  const highOutCount = Math.max(1, Math.ceil(nodes.length * 0.10));
  const lowInCount = Math.max(1, Math.ceil(nodes.length * 0.25));
  const highOut = new Set(sortedOut.slice(0, highOutCount).map((node) => node.id));
  const lowIn = new Set(sortedIn.slice(0, lowInCount).map((node) => node.id));
  const entryNames = new Set([
    'index.ts', 'index.js', 'main.ts', 'main.js', 'app.ts', 'app.js',
    'server.ts', 'server.js', 'mod.rs', 'main.go', 'main.py', 'main.rs',
    'manage.py', 'app.py', 'wsgi.py', 'asgi.py', 'run.py', '__main__.py',
    'application.java', 'program.cs', 'config.ru', 'index.php', 'app.swift',
    'application.kt', 'main.cpp', 'main.c',
  ]);
  const entryPointCandidates = nodes.map((node) => {
    const filePath = String(node.filePath || node.name || '').replace(/\\/g, '/');
    const basename = path.posix.basename(filePath).toLowerCase();
    const depth = filePath.split('/').filter(Boolean).length;
    let score = 0;
    if (node.type === 'file') {
      if (entryNames.has(basename)) score += 3;
      if (depth <= 2) score += 1;
      if (highOut.has(node.id)) score += 1;
      if (lowIn.has(node.id)) score += 1;
    } else if (node.type === 'document') {
      if (filePath.toLowerCase() === 'readme.md') score += 5;
      else if (depth === 1 && basename.endsWith('.md')) score += 2;
    }
    return { id: node.id, score, name: node.name, summary: node.summary };
  }).filter((candidate) => candidate.score > 0)
    .sort((a, b) => b.score - a.score || fanOut.get(b.id) - fanOut.get(a.id) || a.id.localeCompare(b.id))
    .slice(0, 5);

  const topCodeEntry = entryPointCandidates.find((candidate) => nodeById.get(candidate.id)?.type === 'file')
    || nodes.filter((node) => node.type === 'file')
      .sort((a, b) => fanOut.get(b.id) - fanOut.get(a.id) || fanIn.get(a.id) - fanIn.get(b.id) || a.id.localeCompare(b.id))[0];
  const bfsTraversal = { startNode: topCodeEntry?.id || null, order: [], depthMap: {}, byDepth: {} };
  if (topCodeEntry) {
    const adjacency = new Map(nodes.map((node) => [node.id, []]));
    for (const edge of validEdges) {
      if (edge.type === 'imports' || edge.type === 'calls') adjacency.get(edge.source).push(edge.target);
    }
    for (const targets of adjacency.values()) targets.sort();
    const queue = [topCodeEntry.id];
    bfsTraversal.depthMap[topCodeEntry.id] = 0;
    for (let i = 0; i < queue.length; i += 1) {
      const current = queue[i];
      bfsTraversal.order.push(current);
      const depth = bfsTraversal.depthMap[current];
      const key = String(depth);
      if (!bfsTraversal.byDepth[key]) bfsTraversal.byDepth[key] = [];
      bfsTraversal.byDepth[key].push(current);
      for (const target of adjacency.get(current) || []) {
        if (bfsTraversal.depthMap[target] === undefined) {
          bfsTraversal.depthMap[target] = depth + 1;
          queue.push(target);
        }
      }
    }
  }

  const compactNode = (node) => ({ id: node.id, name: node.name, type: node.type, summary: node.summary });
  const nonCodeFiles = {
    documentation: nodes.filter((node) => node.type === 'document').map(compactNode),
    infrastructure: nodes.filter((node) => ['service', 'pipeline', 'resource'].includes(node.type)).map(compactNode),
    data: nodes.filter((node) => ['table', 'schema', 'endpoint'].includes(node.type)).map(compactNode),
    config: nodes.filter((node) => node.type === 'config').map(compactNode),
  };

  const coupledTypes = new Set(['imports', 'calls']);
  const directed = new Set(validEdges.filter((edge) => coupledTypes.has(edge.type)).map((edge) => `${edge.source}\u0000${edge.target}`));
  const mutualAdj = new Map(nodes.map((node) => [node.id, new Set()]));
  for (const edge of validEdges) {
    if (coupledTypes.has(edge.type) && directed.has(`${edge.target}\u0000${edge.source}`)) {
      mutualAdj.get(edge.source).add(edge.target);
      mutualAdj.get(edge.target).add(edge.source);
    }
  }
  const visited = new Set();
  const seedClusters = [];
  for (const node of nodes) {
    if (visited.has(node.id) || mutualAdj.get(node.id).size === 0) continue;
    const component = [];
    const queue = [node.id];
    visited.add(node.id);
    for (let i = 0; i < queue.length; i += 1) {
      const current = queue[i];
      component.push(current);
      for (const neighbor of mutualAdj.get(current)) {
        if (!visited.has(neighbor)) { visited.add(neighbor); queue.push(neighbor); }
      }
    }
    if (component.length >= 2) seedClusters.push(component.slice(0, 5));
  }
  const undirectedNeighbors = new Map(nodes.map((node) => [node.id, new Set()]));
  for (const edge of validEdges.filter((item) => coupledTypes.has(item.type))) {
    undirectedNeighbors.get(edge.source).add(edge.target);
    undirectedNeighbors.get(edge.target).add(edge.source);
  }
  const clusters = seedClusters.map((seed) => {
    const cluster = [...seed];
    for (const node of nodes) {
      if (cluster.length >= 5 || cluster.includes(node.id)) continue;
      const connections = cluster.filter((id) => undirectedNeighbors.get(node.id).has(id)).length;
      if (connections >= 2) cluster.push(node.id);
    }
    const set = new Set(cluster);
    const edgeCount = validEdges.filter((edge) => set.has(edge.source) && set.has(edge.target)).length;
    return { nodes: cluster, edgeCount };
  }).sort((a, b) => b.edgeCount - a.edgeCount || b.nodes.length - a.nodes.length).slice(0, 10);

  const nodeSummaryIndex = Object.fromEntries(nodes.map((node) => [node.id, {
    name: node.name,
    type: node.type,
    summary: node.summary,
  }]));
  const results = {
    scriptCompleted: true,
    entryPointCandidates,
    fanInRanking,
    fanOutRanking,
    bfsTraversal,
    nonCodeFiles,
    clusters,
    layers: {
      count: layers.length,
      list: layers.map(({ id, name, description }) => ({ id, name, description })),
    },
    nodeSummaryIndex,
    totalNodes: nodes.length,
    totalEdges: edges.length,
  };
  fs.writeFileSync(outputPath, JSON.stringify(results, null, 2) + '\n');
  process.stdout.write(`Analyzed ${nodes.length} nodes and ${edges.length} edges (${validEdges.length} file-level edges).\n`);
} catch (error) {
  process.stderr.write(`${error.stack || error.message}\n`);
  process.exit(1);
}
