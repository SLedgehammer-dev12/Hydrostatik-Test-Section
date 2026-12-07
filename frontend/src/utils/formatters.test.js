import test from 'node:test';
import assert from 'node:assert/strict';
import { extractApiError, formatKp, fmtNum, parseKpInput, smysColorForPct } from './formatters.js';

test('smysColorForPct maps NGTL 5007 hoop stress bands smoothly', () => {
  const low = smysColorForPct(45);
  const mid = smysColorForPct(85);
  const warn = smysColorForPct(97);
  const over = smysColorForPct(105);
  assert.ok(low[2] > low[0]);   // blue-dominant below 70%
  assert.ok(mid[1] > mid[0]);   // green at 85%
  assert.ok(warn[0] > 0.8);     // amber/red near 97%
  assert.ok(over[2] > 0.5);     // magenta above 100%
});

test('parseKpInput handles K+MMM, decimals, negatives, and raw meters', () => {
  assert.equal(parseKpInput('12+450'), 12450);
  assert.equal(parseKpInput('1024+500'), 1024500);
  assert.equal(parseKpInput('4+200.5'), 4200.5);
  assert.equal(parseKpInput('4+200,5'), 4200.5);
  assert.equal(parseKpInput('-0+500'), -500);
  assert.equal(parseKpInput('12450'), 12450);
  assert.equal(parseKpInput('  0+000  '), 0);
  assert.equal(parseKpInput(''), null);
  assert.equal(parseKpInput('abc'), null);
});

test('formatKp formats meters cleanly', () => {
  assert.equal(formatKp(0), '0+000');
  assert.equal(formatKp(12450), '12+450');
  assert.equal(formatKp(1999.98), '2+000');
  assert.equal(formatKp(-500), '-0+500');
  assert.equal(formatKp(null), '-');
});

test('fmtNum handles valid and null numbers', () => {
  assert.equal(fmtNum(null), '-');
  assert.equal(fmtNum(undefined), '-');
  assert.ok(fmtNum(12.345, 2).includes('12'));
});

test('extractApiError formats FastAPI 422 array detail cleanly', () => {
  assert.equal(extractApiError({ detail: 'Hata' }, 'Fallback'), 'Hata');
  const msg = extractApiError(
    { detail: [{ loc: ['body', 'policy', 'smys_limit_pct'], msg: 'Input should be <= 100' }] },
    'Fallback'
  );
  assert.ok(msg.includes('policy.smys_limit_pct'));
  assert.ok(!msg.includes('[object Object]'));
});
