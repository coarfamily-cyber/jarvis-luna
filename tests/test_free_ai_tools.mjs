import assert from 'node:assert/strict';
import { getFreeAiTools } from '../asi-server/src/freeAiTools.mjs';

const tools = getFreeAiTools();
assert.ok(Array.isArray(tools), 'Result should be an array');
assert.equal(tools.length, 10, 'Should contain 10 tools');
for (const tool of tools) {
  assert.ok(typeof tool.name === 'string' && tool.name.length > 0, 'Every tool should have a name');
  assert.ok(typeof tool.description === 'string' && tool.description.length > 0, 'Every tool should have a description');
  assert.ok(/^https:\/\/github\.com\//.test(tool.repoUrl), 'Every tool should have a valid GitHub repoUrl');
}
console.log('All free AI tools tests passed (10/10 verified)');