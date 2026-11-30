const fs = require("fs");

const root = process.argv[2];
const commit = process.argv[3];
const scan = JSON.parse(
  fs.readFileSync(`${root}/.ua/intermediate/scan-result.json`, "utf8"),
);

const input = {
  projectRoot: root,
  sourceFilePaths: scan.files.map((file) => file.path),
  gitCommitHash: commit,
};

fs.writeFileSync(
  `${root}/.ua/intermediate/fingerprint-input.json`,
  JSON.stringify(input, null, 2),
  "utf8",
);

console.log(`Fingerprint input: ${input.sourceFilePaths.length} files`);
