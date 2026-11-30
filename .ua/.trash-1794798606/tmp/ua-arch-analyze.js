const fs = require('fs');
const path = require('path');

const [inputPath, outputPath] = process.argv.slice(2);

function normalizedPath(value) {
  return String(value || '').replace(/\\/g, '/').replace(/^\.\//, '');
}

function increment(map, key, amount = 1) {
  map[key] = (map[key] || 0) + amount;
}

function uniquePush(map, key, value) {
  if (!map[key]) map[key] = [];
  if (!map[key].includes(value)) map[key].push(value);
}

function commonDirectoryPrefix(paths) {
  if (!paths.length) return [];
  const directorySegments = paths.map((filePath) => {
    const parts = normalizedPath(filePath).split('/').filter(Boolean);
    return parts.slice(0, -1);
  });
  const prefix = [];
  const minimumLength = Math.min(...directorySegments.map((parts) => parts.length));
  for (let index = 0; index < minimumLength; index += 1) {
    const candidate = directorySegments[0][index];
    if (!directorySegments.every((parts) => parts[index] === candidate)) break;
    prefix.push(candidate);
  }
  return prefix;
}

function flatFileGroup(filePath) {
  const base = path.posix.basename(filePath).toLowerCase();
  if (/^(test_.*|.*\.(test|spec)\.|.*_test\.)/.test(base)) return 'test';
  if (/(^|\.)config\.|^(pyproject\.toml|package\.json|tsconfig\.json)$/.test(base)) return 'config';
  const extension = path.posix.extname(base).replace('.', '');
  return extension || 'root';
}

function directoryPattern(group) {
  const value = group.toLowerCase();
  const exact = new Map();
  const entries = {
    api: ['routes', 'api', 'controllers', 'controller', 'endpoints', 'handlers', 'routers', 'serializers', 'blueprints'],
    service: ['services', 'core', 'lib', 'domain', 'logic', 'internal', 'composables', 'mailers', 'jobs', 'channels', 'signals'],
    data: ['models', 'db', 'data', 'persistence', 'repository', 'entities', 'entity', 'migrations', 'sql', 'database', 'schema'],
    ui: ['components', 'views', 'pages', 'ui', 'layouts', 'screens'],
    middleware: ['middleware', 'plugins', 'interceptors', 'guards'],
    utility: ['utils', 'helpers', 'common', 'shared', 'tools', 'pkg', 'templatetags'],
    config: ['config', 'constants', 'env', 'settings', 'management', 'commands'],
    test: ['__tests__', 'test', 'tests', 'spec', 'specs'],
    types: ['types', 'interfaces', 'schemas', 'contracts', 'dtos', 'dto', 'request', 'response'],
    hooks: ['hooks'],
    state: ['store', 'state', 'reducers', 'actions', 'slices'],
    assets: ['assets', 'static', 'public'],
    entry: ['cmd', 'bin'],
    documentation: ['docs', 'documentation', 'wiki'],
    infrastructure: ['deploy', 'deployment', 'infra', 'infrastructure', 'k8s', 'kubernetes', 'helm', 'charts', 'terraform', 'tf', 'docker'],
    'ci-cd': ['.github', '.gitlab', '.circleci'],
  };
  for (const [label, names] of Object.entries(entries)) {
    for (const name of names) exact.set(name, label);
  }
  return exact.get(value) || null;
}

function filePattern(filePath) {
  const value = normalizedPath(filePath);
  const base = path.posix.basename(value);
  const lower = value.toLowerCase();
  const baseLower = base.toLowerCase();
  if (/((^|\/)test_[^/]*\.py$|\.(test|spec)\.[^/]+$|_test\.go$|test\.java$|_spec\.rb$|test\.php$|tests\.cs$)/i.test(value)) return 'test';
  if (/\.d\.ts$/i.test(value)) return 'types';
  if (/\.(graphql|gql|proto)$/i.test(value)) return 'types';
  if (/\.sql$/i.test(value)) return 'data';
  if (/\.(md|rst)$/i.test(value)) return 'documentation';
  if (/\.tf(vars)?$/i.test(value)) return 'infrastructure';
  if (baseLower === 'dockerfile' || /^docker-compose\./.test(baseLower) || baseLower === 'makefile') return 'infrastructure';
  if (/^\.github\/workflows\//.test(lower) || baseLower === '.gitlab-ci.yml' || baseLower === 'jenkinsfile') return 'ci-cd';
  if (['cargo.toml', 'go.mod', 'gemfile', 'pom.xml', 'build.gradle', 'composer.json'].includes(baseLower)) return 'config';
  if (['wsgi.py', 'asgi.py'].includes(baseLower)) return 'config';
  if (baseLower === 'config.ru' || (baseLower === 'manage.py' && !value.includes('/'))) return 'entry';
  if (['application.java', 'program.cs'].includes(baseLower)) return 'entry';
  if ((baseLower === 'index.ts' || baseLower === 'index.js' || baseLower === '__init__.py') && value.includes('/')) return 'entry';
  if ((baseLower === 'main.rs' || baseLower === 'lib.rs') && lower.startsWith('src/')) return 'entry';
  if (baseLower === 'main.go' && lower.startsWith('cmd/')) return 'entry';
  return null;
}

try {
  if (!inputPath || !outputPath) {
    throw new Error('Usage: node ua-arch-analyze.js <input.json> <output.json>');
  }
  const input = JSON.parse(fs.readFileSync(inputPath, 'utf8'));
  const fileNodes = input.fileNodes || [];
  const importEdges = input.importEdges || [];
  const allEdges = input.allEdges || [];
  const nodeById = Object.fromEntries(fileNodes.map((node) => [node.id, node]));
  const ids = new Set(fileNodes.map((node) => node.id));

  for (const edge of importEdges) {
    if (!ids.has(edge.source) || !ids.has(edge.target)) {
      throw new Error(`Import edge is not file-level: ${edge.source} -> ${edge.target}`);
    }
  }
  for (const edge of allEdges) {
    if (!ids.has(edge.source) || !ids.has(edge.target)) {
      throw new Error(`allEdges contains a sub-file endpoint: ${edge.source} -> ${edge.target}`);
    }
  }

  const paths = fileNodes.map((node) => normalizedPath(node.filePath || node.name));
  const commonPrefix = commonDirectoryPrefix(paths);
  const isFlat = paths.every((filePath) => !filePath.includes('/'));
  const directoryGroups = {};
  const groupByNodeId = {};
  for (const node of fileNodes) {
    const filePath = normalizedPath(node.filePath || node.name);
    const parts = filePath.split('/').filter(Boolean);
    let group;
    if (isFlat) {
      group = flatFileGroup(filePath);
    } else {
      const afterPrefix = parts.slice(commonPrefix.length);
      group = afterPrefix.length > 1 ? afterPrefix[0] : 'root';
    }
    uniquePush(directoryGroups, group, node.id);
    groupByNodeId[node.id] = group;
  }

  const nodeTypeGroups = {};
  for (const node of fileNodes) uniquePush(nodeTypeGroups, node.type, node.id);

  const fileFanIn = Object.fromEntries(fileNodes.map((node) => [node.id, 0]));
  const fileFanOut = Object.fromEntries(fileNodes.map((node) => [node.id, 0]));
  const importAdjacency = Object.fromEntries(fileNodes.map((node) => [node.id, []]));
  const groupImportsFrom = {};
  const groupImportedBy = {};
  const interGroupCounter = {};
  const groupInternalEdges = Object.fromEntries(Object.keys(directoryGroups).map((group) => [group, 0]));
  const groupTotalEdges = Object.fromEntries(Object.keys(directoryGroups).map((group) => [group, 0]));

  for (const edge of importEdges) {
    uniquePush(importAdjacency, edge.source, edge.target);
    fileFanOut[edge.source] += 1;
    fileFanIn[edge.target] += 1;
    const sourceGroup = groupByNodeId[edge.source];
    const targetGroup = groupByNodeId[edge.target];
    groupTotalEdges[sourceGroup] += 1;
    if (targetGroup !== sourceGroup) groupTotalEdges[targetGroup] += 1;
    if (sourceGroup === targetGroup) {
      groupInternalEdges[sourceGroup] += 1;
    } else {
      uniquePush(groupImportsFrom, sourceGroup, targetGroup);
      uniquePush(groupImportedBy, targetGroup, sourceGroup);
      increment(interGroupCounter, `${sourceGroup}\u0000${targetGroup}`);
    }
  }

  const interGroupImports = Object.entries(interGroupCounter)
    .map(([pair, count]) => {
      const [from, to] = pair.split('\u0000');
      return { from, to, count };
    })
    .sort((a, b) => b.count - a.count || a.from.localeCompare(b.from));

  const intraGroupDensity = {};
  for (const group of Object.keys(directoryGroups)) {
    const internalEdges = groupInternalEdges[group] || 0;
    const totalEdges = groupTotalEdges[group] || 0;
    intraGroupDensity[group] = {
      internalEdges,
      totalEdges,
      density: totalEdges ? Number((internalEdges / totalEdges).toFixed(4)) : 0,
    };
  }

  const crossCategoryCounter = {};
  const nonCodeConnections = {};
  for (const edge of allEdges) {
    const sourceNode = nodeById[edge.source];
    const targetNode = nodeById[edge.target];
    const key = `${sourceNode.type}\u0000${targetNode.type}\u0000${edge.type}`;
    increment(crossCategoryCounter, key);
    if (sourceNode.type !== 'file' || targetNode.type !== 'file') {
      uniquePush(nonCodeConnections, edge.source, edge.target);
    }
  }
  const crossCategoryEdges = Object.entries(crossCategoryCounter)
    .map(([key, count]) => {
      const [fromType, toType, edgeType] = key.split('\u0000');
      return { fromType, toType, edgeType, count };
    })
    .sort((a, b) => b.count - a.count || a.fromType.localeCompare(b.fromType));

  const patternMatches = {};
  for (const group of Object.keys(directoryGroups)) patternMatches[group] = directoryPattern(group);
  const filePatternMatches = {};
  for (const node of fileNodes) {
    const match = filePattern(node.filePath || node.name);
    if (match) filePatternMatches[node.id] = match;
  }

  const infraFiles = fileNodes
    .filter((node) => ['infrastructure', 'ci-cd'].includes(filePattern(node.filePath || node.name)) || ['service', 'resource', 'pipeline'].includes(node.type))
    .map((node) => normalizedPath(node.filePath || node.name));
  const deploymentTopology = {
    hasDockerfile: infraFiles.some((item) => /(^|\/)dockerfile/i.test(item)),
    hasCompose: infraFiles.some((item) => /(^|\/)docker-compose[.-]/i.test(item)),
    hasK8s: infraFiles.some((item) => /(^|\/)(k8s|kubernetes|helm|charts)(\/|$)/i.test(item)),
    hasTerraform: infraFiles.some((item) => /\.tf(vars)?$/i.test(item) || /(^|\/)(terraform|tf)(\/|$)/i.test(item)),
    hasCI: infraFiles.some((item) => /(^|\/)(\.github\/workflows|\.gitlab|\.circleci)(\/|$)|jenkinsfile|\.gitlab-ci\.yml/i.test(item)),
    infraFiles,
  };

  const dataPipeline = {
    schemaFiles: fileNodes.filter((node) => ['schema', 'table'].includes(node.type) || /(^|\/)(schema|schemas)(\/|\.)|\.(graphql|gql|proto|sql)$/i.test(normalizedPath(node.filePath || node.name))).map((node) => normalizedPath(node.filePath || node.name)),
    migrationFiles: fileNodes.filter((node) => /(^|\/)migrations?\//i.test(normalizedPath(node.filePath || node.name))).map((node) => normalizedPath(node.filePath || node.name)),
    dataModelFiles: fileNodes.filter((node) => /(^|\/)(models?|entities|repository|repositories)(\/|$)/i.test(normalizedPath(node.filePath || node.name)) || (node.tags || []).some((tag) => /model|orm|data-access/i.test(tag))).map((node) => normalizedPath(node.filePath || node.name)),
    apiHandlerFiles: fileNodes.filter((node) => node.type === 'endpoint' || /(^|\/)(routes?|api|controllers?|handlers?|endpoints?)(\/|$)/i.test(normalizedPath(node.filePath || node.name)) || (node.tags || []).some((tag) => /api|endpoint|handler/i.test(tag))).map((node) => normalizedPath(node.filePath || node.name)),
  };

  const groupHasDocs = {};
  for (const group of Object.keys(directoryGroups)) groupHasDocs[group] = false;
  for (const node of fileNodes) {
    if (node.type === 'document' || /\.(md|rst)$/i.test(normalizedPath(node.filePath || node.name))) {
      groupHasDocs[groupByNodeId[node.id]] = true;
      for (const edge of allEdges.filter((item) => item.source === node.id || item.target === node.id)) {
        const otherId = edge.source === node.id ? edge.target : edge.source;
        if (groupByNodeId[otherId]) groupHasDocs[groupByNodeId[otherId]] = true;
      }
    }
  }
  const documentedGroups = Object.keys(groupHasDocs).filter((group) => groupHasDocs[group]);
  const totalGroups = Object.keys(directoryGroups).length;
  const docCoverage = {
    groupsWithDocs: documentedGroups.length,
    totalGroups,
    coverageRatio: totalGroups ? Number((documentedGroups.length / totalGroups).toFixed(4)) : 0,
    undocumentedGroups: Object.keys(groupHasDocs).filter((group) => !groupHasDocs[group]),
  };

  const unorderedGroupPairs = new Set();
  for (const item of interGroupImports) unorderedGroupPairs.add([item.from, item.to].sort().join('\u0000'));
  const dependencyDirection = [];
  for (const pair of unorderedGroupPairs) {
    const [first, second] = pair.split('\u0000');
    const forward = interGroupCounter[`${first}\u0000${second}`] || 0;
    const reverse = interGroupCounter[`${second}\u0000${first}`] || 0;
    if (forward === reverse) {
      dependencyDirection.push({ dependent: first, dependsOn: second, count: forward, bidirectionalTie: true });
      dependencyDirection.push({ dependent: second, dependsOn: first, count: reverse, bidirectionalTie: true });
    } else if (forward > reverse) {
      dependencyDirection.push({ dependent: first, dependsOn: second, count: forward, reverseCount: reverse });
    } else {
      dependencyDirection.push({ dependent: second, dependsOn: first, count: reverse, reverseCount: forward });
    }
  }
  dependencyDirection.sort((a, b) => b.count - a.count);

  const output = {
    scriptCompleted: true,
    commonPathPrefix: commonPrefix.join('/'),
    directoryGroups,
    nodeTypeGroups,
    importAdjacency,
    groupImportsFrom,
    groupImportedBy,
    crossCategoryEdges,
    nonCodeConnections,
    interGroupImports,
    intraGroupDensity,
    patternMatches,
    filePatternMatches,
    deploymentTopology,
    dataPipeline,
    docCoverage,
    dependencyDirection,
    fileStats: {
      totalFileNodes: fileNodes.length,
      filesPerGroup: Object.fromEntries(Object.entries(directoryGroups).map(([group, members]) => [group, members.length])),
      nodeTypeCounts: Object.fromEntries(Object.entries(nodeTypeGroups).map(([type, members]) => [type, members.length])),
      importEdgeCount: importEdges.length,
      allFileLevelEdgeCount: allEdges.length,
    },
    fileFanIn,
    fileFanOut,
  };
  fs.writeFileSync(outputPath, `${JSON.stringify(output, null, 2)}\n`, 'utf8');
  process.stdout.write(JSON.stringify(output.fileStats));
} catch (error) {
  process.stderr.write(`${error.stack || error.message}\n`);
  process.exit(1);
}
