import test from 'node:test';
import assert from 'node:assert/strict';
import { formatKp, fmtNum, parseKpInput } from './formatters.js';

test('parseKpInput handles K+MMM, decimals, negatives, and raw meters', () => {
  assert.equal(parseKpInput('12+450'), 12450);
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
  assert.equal(formatKp(-500), '-0+500');
  assert.equal(formatKp(null), '-');
});

test('fmtNum handles valid and null numbers', () => {
  assert.equal(fmtNum(null), '-');
  assert.equal(fmtNum(undefined), '-');
  assert.ok(fmtNum(12.345, 2).includes('12'));
});
