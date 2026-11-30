import fs from 'node:fs';
import path from 'node:path';

const projectRoot = 'C:\\D\\ĐÔNG HẢI\\DATA\\analytics_agent_mcp';
const uaDir = path.join(projectRoot, '.ua');
const batches = JSON.parse(fs.readFileSync(path.join(uaDir, 'intermediate', 'batches.json'), 'utf8')).batches;

for (const batchIndex of [7, 8, 9, 10]) {
  const batch = batches.find((item) => item.batchIndex === batchIndex);
  if (!batch) throw new Error(`Missing batch ${batchIndex}`);
  const input = {
    projectRoot,
    batchFiles: batch.files,
    batchImportData: batch.batchImportData,
  };
  fs.writeFileSync(
    path.join(uaDir, 'tmp', `ua-file-analyzer-input-${batchIndex}.json`),
    `${JSON.stringify(input, null, 2)}\n`,
  );
}
