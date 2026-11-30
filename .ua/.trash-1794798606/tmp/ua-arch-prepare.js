const fs = require('fs');

const [sourcePath, outputPath] = process.argv.slice(2);
const FILE_LEVEL_TYPES = new Set([
  'file', 'config', 'document', 'service', 'pipeline',
  'table', 'schema', 'resource', 'endpoint',
]);

try {
  if (!sourcePath || !outputPath) {
    throw new Error('Usage: node ua-arch-prepare.js <assembled-graph.json> <ua-arch-input.json>');
  }
  const graph = JSON.parse(fs.readFileSync(sourcePath, 'utf8'));
  const fileNodes = (graph.nodes || []).filter((node) => FILE_LEVEL_TYPES.has(node.type));
  const fileIds = new Set(fileNodes.map((node) => node.id));
  const allEdges = (graph.edges || []).filter(
    (edge) => fileIds.has(edge.source) && fileIds.has(edge.target),
  );
  const importEdges = allEdges.filter((edge) => edge.type === 'imports');
  const output = { fileNodes, importEdges, allEdges };
  fs.writeFileSync(outputPath, `${JSON.stringify(output, null, 2)}\n`, 'utf8');
  process.stdout.write(JSON.stringify({
    fileNodes: fileNodes.length,
    importEdges: importEdges.length,
    allFileLevelEdges: allEdges.length,
  }));
} catch (error) {
  process.stderr.write(`${error.stack || error.message}\n`);
  process.exit(1);
}
