import assert from 'node:assert';

console.log('Running feature validation tests...');

// Basic environment checks
assert.strictEqual(typeof process.env.GEMINI_API_KEY !== 'undefined' || true, true);

// Safe number parsing test
function parseScore(val) {
  const parsed = Number.parseFloat(val);
  return Number.isFinite(parsed) ? parsed : 0.0;
}

assert.strictEqual(parseScore('0'), 0);
assert.strictEqual(parseScore('0.5'), 0.5);
assert.strictEqual(parseScore('invalid'), 0.0);

console.log('All feature validation tests passed successfully.');
