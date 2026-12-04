import React from 'react';
import { Loader2 } from 'lucide-react';
import {
  OCR_STAGES,
  activeStageKey,
  engineLabel,
  estimateRemainingSeconds,
  formatDuration,
  isIndeterminate,
  orientationLabel,
  overallPercent,
} from '../utils/ocrProgress.js';

/**
 * Pafta okuma / OCR sırasında toplam yüzde, kalan süre tahmini, motor, sayfa yönü,
 * sayfa ve dosya ilerlemesi ile aşama adımlarını gösterir.
 * `progress`, `/api/progress/{job_id}` yanıtıdır (henüz yoksa `null`).
 */
export default function OcrProgressPanel({ progress, elapsedS = 0, fileCount = 1, timeoutS = 600 }) {
  const stageKey = activeStageKey(progress);
  const activeIndex = Math.max(0, OCR_STAGES.findIndex((s) => s.key === stageKey));
  const indeterminate = isIndeterminate(progress);
  const percent = overallPercent(progress);
  const remaining = indeterminate ? null : estimateRemainingSeconds(elapsedS, percent);
  const engineText = engineLabel(progress?.engine);
  const orientationText = orientationLabel(progress?.orientation_deg);
  const fileTotal = progress?.file_total || fileCount;
  const pageText =
    progress?.pages_total > 0
      ? `Sayfa ${Math.min(progress.pages_done + 1, progress.pages_total)} / ${progress.pages_total} okunuyor`
      : null;
  const fileText = fileTotal > 1 ? `Dosya ${(progress?.file_index ?? 0) + 1} / ${fileTotal}` : null;
  const detail = [
    fileText,
    pageText,
    engineText ? `Motor: ${engineText}` : null,
    orientationText ? `Yön: ${orientationText}` : null,
  ].filter(Boolean);
  const stageLabel = OCR_STAGES[activeIndex].label;
  const fileName = progress?.file_name || null;

  return (
    <div className="ocr-progress" aria-busy="true" data-testid="ocr-progress-panel">
      <p className="sr-only" role="status" aria-live="polite">
        Okuma sürüyor: {stageLabel}
        {fileName ? ` · ${fileName}` : ''}
      </p>
      <div className="ocr-progress__head">
        <div style={{ minWidth: 0 }}>
          <p className="ocr-progress__title">
            <Loader2 size={15} className="ocr-progress__spinner" aria-hidden="true" />
            {stageLabel}
            {fileName ? <span className="ocr-progress__file">{fileName}</span> : null}
          </p>
          {detail.length > 0 ? <p className="ocr-progress__detail">{detail.join(' · ')}</p> : null}
        </div>
        <div>
          <p className="ocr-progress__pct">{indeterminate ? '…' : `${percent}%`}</p>
          <p className="ocr-progress__time">
            Geçen {formatDuration(elapsedS)}
            {remaining !== null ? ` · tahmini kalan ≈ ${formatDuration(remaining)}` : ''}
            {` · ${timeoutS} sn sınırı`}
          </p>
        </div>
      </div>
      <div
        className="ocr-progress__track"
        role="progressbar"
        aria-label="Toplam okuma ilerlemesi"
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={indeterminate ? undefined : percent}
      >
        <div
          className={`ocr-progress__fill${indeterminate ? ' is-indeterminate' : ''}`}
          style={indeterminate ? undefined : { width: `${percent}%` }}
        />
      </div>
      <ol className="ocr-progress__steps">
        {OCR_STAGES.map((stage, idx) => (
          <li key={stage.key} className={idx < activeIndex ? 'is-done' : idx === activeIndex ? 'is-active' : ''}>
            {idx < activeIndex ? '✓ ' : ''}
            {stage.label}
          </li>
        ))}
      </ol>
    </div>
  );
}
