export function parseKpInput(raw) {
  if (raw === null || raw === undefined) return null;
  const text = String(raw).trim().replace(/\s+/g, '');
  if (!text) return null;
  const kpMatch = /^(-?\d+)\+(\d{1,3}(?:[.,]\d+)?)$/.exec(text);
  if (kpMatch) {
    const km = Number(kpMatch[1]);
    const rem = Number(kpMatch[2].replace(',', '.'));
    if (!Number.isFinite(km) || !Number.isFinite(rem)) return null;
    const sign = km < 0 || text.startsWith('-') ? -1 : 1;
    return sign * (Math.abs(km) * 1000 + rem);
  }
  const num = Number(text.replace(',', '.'));
  return Number.isFinite(num) ? num : null;
}

export function formatKp(kpM) {
  if (kpM === null || kpM === undefined || Number.isNaN(Number(kpM))) return '-';
  const num = Number(kpM);
  const sign = num < 0 ? '-' : '';
  const absVal = Math.abs(num);
  const rounded = Math.round(absVal * 10) / 10;
  const km = Math.floor(rounded / 1000);
  const rem = rounded - km * 1000;
  if (Math.abs(rem - Math.round(rem)) < 0.05) {
    return `${sign}${km}+${String(Math.round(rem)).padStart(3, '0')}`;
  }
  return `${sign}${km}+${rem.toFixed(1).padStart(5, '0')}`;
}

export function fmtNum(val, digits = 2) {
  if (val === null || val === undefined || Number.isNaN(Number(val))) return '-';
  return Number(val).toLocaleString('tr-TR', {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  });
}

export function extractApiError(data, fallback = 'İşlem başarısız oldu.') {
  const detail = data?.detail;
  if (!detail) return fallback;
  if (typeof detail === 'string') return detail;
  if (Array.isArray(detail)) {
    const msgs = detail
      .map((item) => {
        if (typeof item === 'string') return item;
        const loc = Array.isArray(item?.loc)
          ? item.loc.filter((part) => part !== 'body').join('.')
          : '';
        const msg = item?.msg || JSON.stringify(item);
        return loc ? `${loc}: ${msg}` : msg;
      })
      .filter(Boolean);
    return msgs.length > 0 ? msgs.join(' · ') : fallback;
  }
  if (typeof detail === 'object') {
    return detail.message || JSON.stringify(detail);
  }
  return String(detail);
}

export const FEATURE_LABELS = {
  pig_station: 'Pig İstasyonu',
  valve_station: 'Vana İstasyonu',
  wet_stream: 'Sulu Dere',
  dry_stream: 'Kuru Dere / Kanal',
  highway: 'Karayolu / Otoyol',
  road: 'Yol Geçişi',
  railway: 'Demiryolu',
  hdd: 'HDD / Yatay Sondaj',
  power_line: 'ENH / Enerji Nakil Hattı',
  telecom: 'Telekom / Fiber Optik',
  foreign_pipe: 'Yabancı Boru / Su Hattı',
  special_crossing: 'Özel Geçiş',
};

export const SECTION_COLORS = [
  '#0f3d68',
  '#0f766e',
  '#b45309',
  '#1d4ed8',
  '#15803d',
  '#0369a1',
  '#475569',
];

/**
 * Map hoop stress / SMYS ratio (%) to an NGTL-5007-aligned RGB triplet [0..1]:
 * <70% cool blue/cyan, 70-85% green, 85-95% amber, 95-100% red, >100% magenta alert.
 */
export function smysColorForPct(pct) {
  const lerp = (a, b, t) => [a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t, a[2] + (b[2] - a[2]) * t];
  const blue = [0.145, 0.388, 0.922];   // #2563eb
  const cyan = [0.024, 0.714, 0.831];   // #06b6d4
  const green = [0.086, 0.639, 0.290];  // #16a34a
  const amber = [0.918, 0.702, 0.031];  // #eab308
  const red = [0.937, 0.267, 0.267];    // #ef4444
  const magenta = [0.851, 0.275, 0.937]; // #d946ef

  const v = Number(pct);
  if (!Number.isFinite(v)) return blue;
  if (v <= 50) return blue;
  if (v <= 70) return lerp(blue, cyan, (v - 50) / 20);
  if (v <= 85) return lerp(cyan, green, (v - 70) / 15);
  if (v <= 95) return lerp(green, amber, (v - 85) / 10);
  if (v <= 100) return lerp(amber, red, (v - 95) / 5);
  return lerp(red, magenta, Math.min(1, (v - 100) / 10));
}
