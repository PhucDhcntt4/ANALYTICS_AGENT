const fs = require("fs");

const root = process.argv[2];
const commit = process.argv[3];
const ua = `${root}/.ua`;
const scan = JSON.parse(
  fs.readFileSync(`${ua}/intermediate/scan-result.json`, "utf8"),
);

fs.copyFileSync(
  `${ua}/intermediate/assembled-graph.json`,
  `${ua}/knowledge-graph.json`,
);

const meta = {
  lastAnalyzedAt: new Date().toISOString(),
  gitCommitHash: commit,
  version: "1.0.0",
  analyzedFiles: scan.files.length,
};

fs.writeFileSync(
  `${ua}/meta.json`,
  JSON.stringify(meta, null, 2),
  "utf8",
);

console.log(`Saved knowledge graph and metadata for ${scan.files.length} files`);
