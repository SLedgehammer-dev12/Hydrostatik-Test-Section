/**
 * Pure classification and deterministic meandering centerline math
 * for 3D pipeline water crossings (DSİ canals, meandering creeks, and HDD rivers).
 */

/**
 * Determine which 3D visual archetype to render for a crossing feature.
 * Roads, highways, and railways return null so they keep straight geometry.
 *
 * @param {object} feat
 * @returns {'canal'|'dry_canal'|'meander_stream'|'meander_dry_stream'|'river_hdd'|null}
 */
export function classifyWaterCrossingVisual(feat) {
  const ftype = feat?.feature_type || '';
  const name = String(feat?.name || '').toLocaleLowerCase('tr-TR');
  const prot = String(feat?.protection_type || feat?.typical_ref || '').toUpperCase().trim();
  const spanM = Math.abs((Number(feat?.kp_end_m) || 0) - (Number(feat?.kp_start_m) || 0));

  if (ftype === 'hdd' || prot === 'HDD') {
    return 'river_hdd';
  }
  if (ftype === 'wet_stream') {
    if (/\b(?:ds[iı]|sulama|kanal\w*|canal)\b/i.test(name)) {
      return 'canal';
    }
    // Never override explicit CCW/LCW concrete protection with HDD
    if (prot === 'CCW' || prot === 'LCW') {
      return 'meander_stream';
    }
    if (/\b(?:nehir|ırmak|irmak|river|büyük\s+çay|hdd)\b/i.test(name) || spanM >= 40.0) {
      return 'river_hdd';
    }
    return 'meander_stream';
  }
  if (ftype === 'dry_stream') {
    if (/\b(?:ds[iı]|sulama|kanal\w*|canal|drenaj)\b/i.test(name)) {
      return 'dry_canal';
    }
    return 'meander_dry_stream';
  }
  return null;
}

/**
 * Resolve crossing protection code (`CCW`, `LCW`, `CS`, `HDD`, `CASING`) from feature metadata or defaults.
 *
 * @param {object} feat
 * @param {string|null} visualKind
 * @returns {string}
 */
export function resolveCrossingProtection(feat, visualKind = null) {
  const explicit = String(feat?.protection_type || '').toUpperCase().trim();
  if (explicit) return explicit;
  const typ = String(feat?.typical_ref || '').toUpperCase().trim();
  if (/^(CCW|LCW|CS|HDD|CASING)$/.test(typ)) return typ;
  if (visualKind === 'canal' || visualKind === 'meander_stream') return 'CCW';
  if (visualKind === 'meander_dry_stream') return 'LCW';
  if (feat?.feature_type === 'hdd') return 'HDD';
  return '';
}

function seededUnit(seed) {
  const s = Math.sin(seed) * 43758.5453123;
  return s - Math.floor(s);
}

/**
 * Compute deterministic S-bend meandering parameters from crossing KP so
 * the channel path never jitters across camera/mode updates.
 *
 * @param {number} kpStartM
 * @param {number} baseWidth
 * @param {number} outerExtent
 */
export function createMeanderParams(kpStartM, baseWidth, outerExtent) {
  const kp = Number.isFinite(kpStartM) ? kpStartM : 0;
  const r1 = seededUnit(kp * 0.0137 + 1.7);
  const r2 = seededUnit(kp * 0.0293 + 5.1);
  const r3 = seededUnit(kp * 0.0471 + 9.4);

  const sign = r1 >= 0.5 ? 1 : -1;
  // Natural oblique crossing angle (~12..21 deg off perpendicular)
  const skew = sign * (0.22 + r2 * 0.16);
  const amp = Math.min(baseWidth * 0.45 + 1.5, outerExtent * 0.22) * (0.82 + r3 * 0.36);
  const freq = Math.PI / Math.max(outerExtent * 0.62, 6.0);
  const widthPhase = r2 * Math.PI * 2;

  return { sign, skew, amp, freq, widthPhase, baseWidth };
}

/**
 * Sample the meandering channel centerline, local unit normal, curvature sign,
 * and modulated half-width at lateral coordinate `z`.
 * Guarantees `x === 0` at `z === 0` so the crossing meets the pipe KP accurately.
 *
 * @param {number} z
 * @param {ReturnType<typeof createMeanderParams>} params
 */
export function sampleMeanderPoint(z, params) {
  const { skew, amp, freq, widthPhase, baseWidth } = params;
  const x = amp * Math.sin(z * freq) + skew * z;
  const dxDz = amp * freq * Math.cos(z * freq) + skew;
  const len = Math.hypot(dxDz, 1) || 1;
  const nx = 1 / len;
  const nz = -dxDz / len;
  const d2xDz2 = -amp * freq * freq * Math.sin(z * freq);
  const halfW = (baseWidth * 0.5) * (1 + 0.13 * Math.cos(z * freq * 1.25 + widthPhase));

  return { x, z, dxDz, nx, nz, d2xDz2, halfW };
}
