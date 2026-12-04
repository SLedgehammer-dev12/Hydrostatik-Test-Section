/** Pafta okuma / OCR ilerleme yardımcıları (saf fonksiyonlar, birim testlenir). */

export const OCR_STAGES = [
  { key: 'upload', label: 'Dosya Yükleniyor' },
  { key: 'extract', label: 'Metin / OCR Okunuyor' },
  { key: 'parse', label: 'Profil Ayrıştırılıyor' },
  { key: 'merge', label: 'Paftalar Birleştiriliyor' },
];

/** Aşama başına toplam ilerleme aralığı (yüzde). OCR en ağır aşamadır. */
const STAGE_RANGE = {
  upload: [0, 5],
  extract: [5, 90],
  parse: [90, 95],
  merge: [95, 100],
  done: [100, 100],
};

/** Çok dosyalı iş için 0–100 toplam yüzde (biten dosyalar + aktif dosyanın sayfa oranı). */
export function overallPercent(progress) {
  if (!progress) return 0;
  if (progress.done || progress.stage === 'done') return 100;
  const total = Math.max(1, Number(progress.file_total) || 1);
  const fileIdx = Math.min(total - 1, Math.max(0, Number(progress.file_index) || 0));
  const pagesTotal = Number(progress.pages_total) || 0;
  const ratio = pagesTotal > 0 ? Math.min(1, Math.max(0, progress.pages_done / pagesTotal)) : 0;
  const [low, high] = STAGE_RANGE.extract;
  const perFile = (fileIdx + ratio) / total;
  return Math.round(low + (high - low) * perFile);
}

/** Sayfa sayısı henüz bilinmiyorsa çubuk belirsiz (indeterminate) gösterilir. */
export function isIndeterminate(progress) {
  if (!progress) return true;
  if (progress.done) return false;
  return !(Number(progress.pages_total) > 0) && (Number(progress.file_total) || 1) <= 1;
}

/** İlk 5 sn ve ilk %10 güvenilir olmadığından null döner (sıçrayan tahmin gösterilmez). */
export function estimateRemainingSeconds(elapsedS, percent) {
  if (!Number.isFinite(elapsedS) || !Number.isFinite(percent)) return null;
  if (elapsedS < 5 || percent < 10 || percent >= 100) return null;
  return Math.max(1, Math.round((elapsedS * (100 - percent)) / percent));
}

export function formatDuration(totalSeconds) {
  const seconds = Math.max(0, Math.round(totalSeconds));
  if (seconds < 60) return `${seconds} sn`;
  const minutes = Math.floor(seconds / 60);
  const rest = seconds % 60;
  return rest === 0 ? `${minutes} dk` : `${minutes} dk ${rest} sn`;
}

const ENGINE_LABELS = {
  vision: 'macOS Vision',
  macos_vision: 'macOS Vision',
  tesseract: 'Tesseract',
  windows_ocr: 'Windows OCR',
  rapidocr: 'RapidOCR',
};

export function engineLabel(engine) {
  const key = String(engine ?? '').trim().toLowerCase();
  if (!key) return null;
  return ENGINE_LABELS[key] ?? String(engine);
}

export function orientationLabel(degrees) {
  if (typeof degrees !== 'number' || !Number.isFinite(degrees)) return null;
  return `${((Math.round(degrees) % 360) + 360) % 360}°`;
}

/** Aktif aşama anahtarı (sunucu aşamasından arayüz aşamasına). */
export function activeStageKey(progress) {
  if (!progress) return 'upload';
  if (progress.done) return 'merge';
  return progress.stage === 'parse' || progress.stage === 'merge' ? progress.stage : 'extract';
}

/** Rastgele, sunucu tarafında doğrulanan iş kimliği (6–64 karakter, [A-Za-z0-9_-]). */
export function newJobId() {
  const rand =
    typeof crypto !== 'undefined' && crypto.randomUUID
      ? crypto.randomUUID().replace(/-/g, '')
      : `${Date.now().toString(36)}${Math.random().toString(36).slice(2, 10)}`;
  return `job_${rand}`.slice(0, 64);
}
