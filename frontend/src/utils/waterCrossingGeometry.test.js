import test from 'node:test';
import assert from 'node:assert/strict';
import {
  classifyWaterCrossingVisual,
  createMeanderParams,
  resolveCrossingProtection,
  sampleMeanderPoint,
} from './waterCrossingGeometry.js';

test('classifyWaterCrossingVisual separates DSİ canals, meandering creeks, rivers/HDD, and roads', () => {
  assert.equal(
    classifyWaterCrossingVisual({ feature_type: 'wet_stream', name: 'DSİ Sulama Kanalı', kp_start_m: 1200, kp_end_m: 1206 }),
    'canal'
  );
  assert.equal(
    classifyWaterCrossingVisual({ feature_type: 'wet_stream', name: 'Sulama kanalı', kp_start_m: 1500, kp_end_m: 1505 }),
    'canal'
  );
  assert.equal(
    classifyWaterCrossingVisual({ feature_type: 'dry_stream', name: 'Drenaj Kanalı', kp_start_m: 1800, kp_end_m: 1804 }),
    'dry_canal'
  );
  assert.equal(
    classifyWaterCrossingVisual({ feature_type: 'wet_stream', name: 'Sulu Dere', kp_start_m: 2100, kp_end_m: 2130 }),
    'meander_stream'
  );
  // Explicit CCW protection should never be forced into HDD even on wide spans
  assert.equal(
    classifyWaterCrossingVisual({ feature_type: 'wet_stream', name: 'SULU DERE', protection_type: 'CCW', kp_start_m: 2200, kp_end_m: 2260 }),
    'meander_stream'
  );
  assert.equal(
    classifyWaterCrossingVisual({ feature_type: 'dry_stream', name: 'Kuru Dere', kp_start_m: 2400, kp_end_m: 2404 }),
    'meander_dry_stream'
  );
  assert.equal(
    classifyWaterCrossingVisual({ feature_type: 'wet_stream', name: 'Hizan Çayı / Büyük Nehir', kp_start_m: 3100, kp_end_m: 3115 }),
    'river_hdd'
  );
  assert.equal(
    classifyWaterCrossingVisual({ feature_type: 'wet_stream', name: 'Geniş Akarsu Geçişi', kp_start_m: 3500, kp_end_m: 3545 }),
    'river_hdd'
  );
  assert.equal(
    classifyWaterCrossingVisual({ feature_type: 'hdd', name: 'Yatay Sondaj HDD', kp_start_m: 4000, kp_end_m: 4120 }),
    'river_hdd'
  );
  assert.equal(
    classifyWaterCrossingVisual({ feature_type: 'highway', name: 'Devlet Yolu', kp_start_m: 5000, kp_end_m: 5012 }),
    null
  );
  assert.equal(
    classifyWaterCrossingVisual({ feature_type: 'road', name: 'Köy Yolu', kp_start_m: 5200, kp_end_m: 5205 }),
    null
  );
});

test('resolveCrossingProtection reads explicit CAD codes and falls back to domain defaults', () => {
  assert.equal(resolveCrossingProtection({ feature_type: 'wet_stream', protection_type: 'CCW' }, 'meander_stream'), 'CCW');
  assert.equal(resolveCrossingProtection({ feature_type: 'dry_stream', protection_type: 'LCW' }, 'meander_dry_stream'), 'LCW');
  assert.equal(resolveCrossingProtection({ feature_type: 'road', protection_type: 'CS' }, null), 'CS');
  assert.equal(resolveCrossingProtection({ feature_type: 'wet_stream' }, 'meander_stream'), 'CCW');
  assert.equal(resolveCrossingProtection({ feature_type: 'dry_stream' }, 'meander_dry_stream'), 'LCW');
  assert.equal(resolveCrossingProtection({ feature_type: 'highway' }, null), '');
});

test('createMeanderParams and sampleMeanderPoint generate deterministic non-straight S-curve geometry', () => {
  const p1 = createMeanderParams(12450, 5.2, 18.0);
  const p2 = createMeanderParams(12450, 5.2, 18.0);
  assert.deepEqual(p1, p2);

  const origin = sampleMeanderPoint(0, p1);
  assert.equal(origin.x, 0);
  assert.ok(origin.halfW > 0);
  assert.ok(Math.abs(Math.hypot(origin.nx, origin.nz) - 1) < 1e-9);

  const sNeg = sampleMeanderPoint(-10, p1);
  const sPos = sampleMeanderPoint(10, p1);
  assert.notEqual(sNeg.x, 0);
  assert.notEqual(sPos.x, 0);
  assert.ok(Math.abs(Math.hypot(sPos.nx, sPos.nz) - 1) < 1e-9);
});
