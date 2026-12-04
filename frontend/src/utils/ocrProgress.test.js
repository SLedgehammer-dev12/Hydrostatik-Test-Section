import test from 'node:test';
import assert from 'node:assert/strict';
import {
  activeStageKey,
  engineLabel,
  estimateRemainingSeconds,
  formatDuration,
  isIndeterminate,
  newJobId,
  orientationLabel,
  overallPercent,
} from './ocrProgress.js';

test('overallPercent maps page progress across multiple files into 5..90', () => {
  assert.equal(overallPercent(null), 0);
  assert.equal(overallPercent({ file_total: 1, file_index: 0, pages_done: 0, pages_total: 0 }), 5);
  // single file, 6/12 pages -> 5 + 85*0.5 = 47.5 -> 48
  assert.equal(overallPercent({ file_total: 1, file_index: 0, pages_done: 6, pages_total: 12 }), 48);
  // 2 files, 2nd file at 0 pages -> halfway
  assert.equal(overallPercent({ file_total: 2, file_index: 1, pages_done: 0, pages_total: 4 }), 48);
  assert.equal(overallPercent({ file_total: 2, file_index: 1, pages_done: 4, pages_total: 4 }), 90);
  assert.equal(overallPercent({ done: true, file_total: 2, file_index: 0 }), 100);
});

test('isIndeterminate only when single file has unknown page count', () => {
  assert.equal(isIndeterminate(null), true);
  assert.equal(isIndeterminate({ file_total: 1, pages_total: 0 }), true);
  assert.equal(isIndeterminate({ file_total: 3, pages_total: 0 }), false);
  assert.equal(isIndeterminate({ file_total: 1, pages_total: 7 }), false);
  assert.equal(isIndeterminate({ done: true, file_total: 1, pages_total: 0 }), false);
});

test('estimateRemainingSeconds hides unreliable early estimates', () => {
  assert.equal(estimateRemainingSeconds(3, 50), null);
  assert.equal(estimateRemainingSeconds(30, 8), null);
  assert.equal(estimateRemainingSeconds(30, 100), null);
  assert.equal(estimateRemainingSeconds(34, 46), 40);
});

test('labels and formatting helpers', () => {
  assert.equal(formatDuration(42), '42 sn');
  assert.equal(formatDuration(120), '2 dk');
  assert.equal(formatDuration(95), '1 dk 35 sn');
  assert.equal(engineLabel('macos_vision'), 'macOS Vision');
  assert.equal(engineLabel('rapidocr'), 'RapidOCR');
  assert.equal(engineLabel(''), null);
  assert.equal(orientationLabel(450), '90°');
  assert.equal(orientationLabel(null), null);
  assert.equal(activeStageKey(null), 'upload');
  assert.equal(activeStageKey({ stage: 'extract' }), 'extract');
  assert.equal(activeStageKey({ done: true }), 'merge');
  assert.match(newJobId(), /^[A-Za-z0-9_-]{6,64}$/);
});
