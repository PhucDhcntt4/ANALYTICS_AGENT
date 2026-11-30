#!/usr/bin/env node
const fs = require('fs');

const [graphPath, layersPath, outputPath] = process.argv.slice(2);
if (!graphPath || !layersPath || !outputPath) {
  process.stderr.write('Usage: node ua-tour-prepare.cjs <graph> <layers> <output>\n');
  process.exit(1);
}

try {
  const graph = JSON.parse(fs.readFileSync(graphPath, 'utf8'));
  const rawLayers = JSON.parse(fs.readFileSync(layersPath, 'utf8'));
  const layers = Array.isArray(rawLayers) ? rawLayers : (rawLayers.layers || []);
  const fileLevelTypes = new Set([
    'file', 'config', 'document', 'service', 'pipeline',
    'table', 'schema', 'resource', 'endpoint',
  ]);
  const input = {
    nodes: (graph.nodes || [])
      .filter((node) => fileLevelTypes.has(node.type))
      .map(({ id, type, name, filePath, summary }) => ({ id, type, name, filePath, summary })),
    edges: graph.edges || [],
    layers: layers.map(({ id, name, description }) => ({ id, name, description })),
  };
  fs.writeFileSync(outputPath, JSON.stringify(input, null, 2) + '\n');
  process.stdout.write(`Prepared ${input.nodes.length} nodes, ${input.edges.length} edges, ${input.layers.length} layers.\n`);
} catch (error) {
  process.stderr.write(`${error.stack || error.message}\n`);
  process.exit(1);
}
