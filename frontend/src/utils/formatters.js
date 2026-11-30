export function parseKpInput(raw) {
  if (raw === null || raw === undefined) return null;
  const text = String(raw).trim().replace(/\s+/g, '');
  if (!text) return null;
  const kpMatch = /^(-?\d{1,3})\+(\d{1,3}(?:[.,]\d+)?)$/.exec(text);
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
  const km = Math.floor(absVal / 1000);
  const rem = absVal - km * 1000;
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

export const FEATURE_LABELS = {
  pig_station: 'Pig İstasyonu',
  valve_station: 'Vana İstasyonu',
  wet_stream: 'Sulu Dere',
  dry_stream: 'Kuru Dere / Kanal',
  highway: 'Karayolu / Otoyol',
  road: 'Yol Geçişi',
  railway: 'Demiryolu',
  hdd: 'HDD / Yatay Sondaj',
  special_crossing: 'Özel Geçiş',
};

export const SECTION_COLORS = [
  '#2563eb',
  '#0d9488',
  '#d97706',
  '#7c3aed',
  '#059669',
  '#db2777',
  '#0284c7',
];
