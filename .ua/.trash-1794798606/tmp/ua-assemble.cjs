const fs = require("fs");
const root = process.argv[2];
const gitCommitHash = process.argv[3];
const ua = `${root}/.ua`;
const read = (path) => JSON.parse(fs.readFileSync(path, "utf8"));

const scan = read(`${ua}/intermediate/scan-result.json`);
const assembled = read(`${ua}/intermediate/assembled-graph.json`);
const layers = read(`${ua}/intermediate/layers.json`);
const tour = read(`${ua}/intermediate/tour.json`);
const nodeIds = new Set(assembled.nodes.map((node) => node.id));

if (!Array.isArray(layers) || !Array.isArray(tour)) {
  throw new Error("layers hoặc tour không phải array");
}

for (const layer of layers) {
  if (!layer.id || !layer.name || !layer.description || !Array.isArray(layer.nodeIds)) {
    throw new Error(`Layer không hợp lệ: ${JSON.stringify(layer)}`);
  }
  layer.nodeIds = [...new Set(layer.nodeIds)].filter((id) => nodeIds.has(id));
}

for (const step of tour) {
  if (!Number.isInteger(step.order) || !step.title || !step.description || !Array.isArray(step.nodeIds)) {
    throw new Error(`Tour step không hợp lệ: ${JSON.stringify(step)}`);
  }
  step.nodeIds = [...new Set(step.nodeIds)].filter((id) => nodeIds.has(id));
}

tour.sort((a, b) => a.order - b.order);
tour.forEach((step, index) => { step.order = index + 1; });

if (!gitCommitHash) {
  throw new Error("Thiếu git commit hash");
}

const graph = {
  version: "1.0.0",
  project: {
    name: scan.name,
    languages: scan.languages,
    frameworks: scan.frameworks,
    description: scan.description,
    analyzedAt: new Date().toISOString(),
    gitCommitHash,
  },
  nodes: assembled.nodes,
  edges: assembled.edges,
  layers,
  tour,
};

fs.writeFileSync(
  `${ua}/intermediate/assembled-graph.json`,
  JSON.stringify(graph, null, 2),
  "utf8",
);

console.log(`Assembled ${graph.nodes.length} nodes, ${graph.edges.length} edges, ${layers.length} layers, ${tour.length} tour steps`);
