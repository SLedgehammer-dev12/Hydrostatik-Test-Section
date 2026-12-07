import React, { Suspense, lazy, useState } from 'react';
import {
  Activity,
  AlertCircle,
  AlertTriangle,
  CheckCircle2,
  Copy,
  FileUp,
  Layers,
  Plus,
  Trash2,
} from 'lucide-react';
import InteractiveProfileChart from './InteractiveProfileChart.jsx';
import ExportPanel from './ExportPanel.jsx';
import { fmtNum, formatKp, parseKpInput } from '../utils/formatters.js';

const Pipeline3DViewer = lazy(() => import('./Pipeline3DViewer.jsx'));

const PIPE_INCH_PRESETS = [
  { label: '8"', mm: 219.1 },
  { label: '10"', mm: 273.1 },
  { label: '12"', mm: 323.9 },
  { label: '16"', mm: 406.4 },
  { label: '20"', mm: 508.0 },
  { label: '24"', mm: 609.6 },
  { label: '30"', mm: 762.0 },
  { label: '36"', mm: 914.4 },
  { label: '40"', mm: 1016.0 },
  { label: '48"', mm: 1219.2 },
];

const API_GRADE_PRESETS = [
  { label: 'Gr.B', grade: 'API 5L Gr.B', smys: 245 },
  { label: 'X42', grade: 'API 5L X42', smys: 290 },
  { label: 'X52', grade: 'API 5L X52', smys: 359 },
  { label: 'X60', grade: 'API 5L PSL2 X60', smys: 415 },
  { label: 'X65', grade: 'API 5L PSL2 X65', smys: 450 },
  { label: 'X70', grade: 'API 5L PSL2 X70', smys: 485 },
  { label: 'X80', grade: 'API 5L PSL2 X80', smys: 555 },
];

function makeBlankSection(idx, prevSection = null, defaultWt = 6.4) {
  const startKp = prevSection ? Number(prevSection.end_kp_m ?? 0) : 0;
  const endKp = startKp + 1000;
  const startElev = prevSection ? Number(prevSection.he_m ?? 100) : 100;
  return {
    section_no: idx + 1,
    name: `Bölüm ${idx + 1}`,
    source_file: 'manuel',
    start_kp_m: startKp,
    end_kp_m: endKp,
    start_kp_text: formatKp(startKp),
    end_kp_text: formatKp(endKp),
    hs_m: startElev,
    he_m: startElev,
    hmax_m: startElev,
    hmin_m: startElev,
    location_class: null,
    wt_segments: [
      {
        start_kp_m: startKp,
        end_kp_m: endKp,
        wall_thickness_mm: Number(defaultWt) || 6.4,
        confidence: 1.0,
      },
    ],
    points: [],
    features: [],
    water_sources: [],
    confidence: 1.0,
    warnings: [],
    manual_override: true,
  };
}

export function validateSectionRow(sec) {
  const errs = [];
  const sKp = Number(sec.start_kp_m);
  const eKp = Number(sec.end_kp_m);
  const hs = Number(sec.hs_m);
  const he = Number(sec.he_m);
  const hmax = Number(sec.hmax_m);
  const hmin = Number(sec.hmin_m);
  if (!Number.isFinite(sKp) || !Number.isFinite(eKp) || eKp <= sKp) {
    errs.push('Bitiş KP, Başlangıç KP’den büyük olmalıdır.');
  }
  if (![hs, he, hmax, hmin].every(Number.isFinite)) {
    errs.push('Hs, He, Hmax ve Hmin sayısal olmalıdır.');
  } else {
    if (hmin > Math.min(hs, he) + 0.05) {
      errs.push('Hmin, Hs ve He değerlerinden büyük olamaz.');
    }
    if (hmax < Math.max(hs, he) - 0.05) {
      errs.push('Hmax, Hs ve He değerlerinden küçük olamaz.');
    }
  }
  for (const w of sec.wt_segments || []) {
    const wt = Number(w.wall_thickness_mm);
    const ws = Number(w.start_kp_m);
    const we = Number(w.end_kp_m);
    if (!Number.isFinite(wt) || wt <= 0) {
      errs.push('Et kalınlığı (WT) 0’dan büyük olmalıdır.');
      break;
    }
    if (!Number.isFinite(ws) || !Number.isFinite(we) || we < ws) {
      errs.push('WT segmenti Bitiş KP, Başlangıç KP’den küçük olamaz.');
      break;
    }
  }
  return errs;
}

export default function ExistingSectionAudit({
  projectName,
  pipeSpec,
  sections,
  policy,
  profile,
  plan,
  parseWarnings = [],
  onPipeSpecChange,
  onSectionsChange,
  onPolicyChange,
  onEvaluate,
  onUploadFiles,
  busy = false,
  parsing = false,
  progressPanel = null,
  auditStale = false,
  error = '',
}) {
  const [dragOver, setDragOver] = useState(false);
  const [selectedFiles, setSelectedFiles] = useState([]);
  const [expandedWtIdx, setExpandedWtIdx] = useState(null);
  const [showAllWarnings, setShowAllWarnings] = useState(false);
  const [resultTab, setResultTab] = useState('table'); // 'table' | 'charts' | 'export'
  const [chartView, setChartView] = useState('2d'); // '2d' | '3d' | 'split'
  const [selectedSectionNo, setSelectedSectionNo] = useState('all');
  const [hoveredKp, setHoveredKp] = useState(null);

  const handleSpecField = (key, val) => {
    onPipeSpecChange({ ...pipeSpec, [key]: val });
  };

  const handlePolicyField = (key, val) => {
    onPolicyChange({ ...policy, [key]: val });
  };

  const handlePickFiles = (fileList) => {
    const picked = Array.from(fileList || []);
    if (picked.length > 0) setSelectedFiles(picked);
  };

  const handleParseClick = async (append = false) => {
    if (selectedFiles.length === 0) return;
    await onUploadFiles(selectedFiles, { append });
  };

  const updateSectionRow = (idx, updater) => {
    const next = sections.map((sec, i) => (i === idx ? updater(sec) : sec));
    onSectionsChange(next);
  };

  const handleKpBlur = (idx, keyKp, keyText, raw) => {
    const parsed = parseKpInput(raw);
    updateSectionRow(idx, (sec) => {
      if (parsed === null) {
        return { ...sec, [keyText]: formatKp(sec[keyKp]) };
      }
      const nextKp = Number(parsed.toFixed(3));
      const updatedWt = (sec.wt_segments || []).map((w, wi, arr) => {
        if (keyKp === 'start_kp_m' && wi === 0) {
          return { ...w, start_kp_m: nextKp };
        }
        if (keyKp === 'end_kp_m' && wi === arr.length - 1) {
          return { ...w, end_kp_m: nextKp };
        }
        return w;
      });
      return {
        ...sec,
        [keyKp]: nextKp,
        [keyText]: formatKp(nextKp),
        wt_segments: updatedWt,
        manual_override: true,
      };
    });
  };

  const handleElevChange = (idx, key, raw) => {
    const num = Number(String(raw).replace(',', '.'));
    updateSectionRow(idx, (sec) => ({
      ...sec,
      [key]: Number.isFinite(num) ? num : raw,
      manual_override: true,
    }));
  };

  const handleSingleWtChange = (idx, raw) => {
    const wt = Number(String(raw).replace(',', '.'));
    updateSectionRow(idx, (sec) => {
      if (!Number.isFinite(wt) || wt <= 0) return sec;
      const sKp = Number(sec.start_kp_m) || 0;
      const eKp = Number(sec.end_kp_m) || sKp + 1000;
      return {
        ...sec,
        wt_segments: [
          {
            start_kp_m: sKp,
            end_kp_m: eKp,
            wall_thickness_mm: wt,
            confidence: 1.0,
          },
        ],
      };
    });
  };

  const handleWtSegEdit = (secIdx, segIdx, field, rawVal) => {
    const num = Number(String(rawVal).replace(',', '.'));
    updateSectionRow(secIdx, (sec) => {
      const nextSegs = (sec.wt_segments || []).map((sg, j) =>
        j === segIdx ? { ...sg, [field]: Number.isFinite(num) ? num : sg[field] } : sg
      );
      return { ...sec, wt_segments: nextSegs };
    });
  };

  const handleAddWtSeg = (secIdx) => {
    updateSectionRow(secIdx, (sec) => {
      const segs = sec.wt_segments || [];
      const lastEnd = segs.length > 0 ? Number(segs[segs.length - 1].end_kp_m) : Number(sec.start_kp_m);
      const secEnd = Number(sec.end_kp_m);
      return {
        ...sec,
        wt_segments: [
          ...segs,
          {
            start_kp_m: lastEnd < secEnd ? lastEnd : Number(sec.start_kp_m),
            end_kp_m: secEnd,
            wall_thickness_mm: pipeSpec.default_wall_thickness_mm || 6.4,
            confidence: 1.0,
          },
        ],
      };
    });
  };

  const handleRemoveWtSeg = (secIdx, segIdx) => {
    updateSectionRow(secIdx, (sec) => ({
      ...sec,
      wt_segments: (sec.wt_segments || []).filter((_, j) => j !== segIdx),
    }));
  };

  const handleAddBlankSection = () => {
    const prev = sections.length > 0 ? sections[sections.length - 1] : null;
    onSectionsChange([
      ...sections,
      makeBlankSection(sections.length, prev, pipeSpec.default_wall_thickness_mm),
    ]);
  };

  const handleDuplicateSection = (idx) => {
    const src = sections[idx];
    const clone = {
      ...src,
      section_no: sections.length + 1,
      name: `${src.name || `Bölüm ${idx + 1}`} (Kopya)`,
      source_file: 'manuel',
      manual_override: true,
      points: [...(src.points || [])],
      wt_segments: (src.wt_segments || []).map((w) => ({ ...w })),
    };
    const next = [...sections.slice(0, idx + 1), clone, ...sections.slice(idx + 1)];
    onSectionsChange(next.map((s, i) => ({ ...s, section_no: i + 1 })));
  };

  const handleDeleteSection = (idx) => {
    const next = sections.filter((_, i) => i !== idx).map((s, i) => ({ ...s, section_no: i + 1 }));
    if (expandedWtIdx === idx) setExpandedWtIdx(null);
    onSectionsChange(next);
  };

  const rowErrorsMap = sections.map(validateSectionRow);
  const hasAnyRowError = rowErrorsMap.some((errs) => errs.length > 0);
  const maxSmysPct = plan?.sections?.length
    ? Math.max(...plan.sections.map((s) => Number(s.smys_utilization_pct || 0)))
    : 0;
  const passedCount = plan?.sections?.filter((s) => s.feasible).length || 0;
  const failedCount = (plan?.sections?.length || 0) - passedCount;

  return (
    <div className="stack">
      {/* 1. Pipe & Policy Specification + File Upload Card */}
      <div className="card">
        <div className="card-header">
          <div>
            <h2>1. Hat Parametreleri &amp; Bölüm Paftası Yükleme</h2>
            <p className="muted" style={{ marginBottom: 0 }}>
              Belirlenmiş test bölümlerine ait paftaları (.pdf, .dwg, .dxf, .xlsx, .csv, taranmış görsel) yükleyin veya paftasız doğrudan manuel bölüm ekleyin.
            </p>
          </div>
          <span className="badge ok">NGTL 5007 Kontrol Motoru</span>
        </div>

        <div className="panel-section">
          <div className="form-grid">
            <div className="field">
              <label>Boru Dış Çapı / OD (mm)</label>
              <input
                type="number"
                step="0.1"
                value={pipeSpec.od_mm}
                onChange={(e) => handleSpecField('od_mm', Number(e.target.value))}
              />
              <div className="preset-row">
                {PIPE_INCH_PRESETS.map((p) => (
                  <button
                    key={p.label}
                    type="button"
                    className={`preset-chip ${Math.abs(Number(pipeSpec.od_mm) - p.mm) < 0.6 ? 'active' : ''}`}
                    onClick={() => handleSpecField('od_mm', p.mm)}
                  >
                    {p.label}
                  </button>
                ))}
              </div>
            </div>

            <div className="field">
              <label>Çelik Sınıfı (Grade)</label>
              <input
                type="text"
                value={pipeSpec.material_grade}
                onChange={(e) => handleSpecField('material_grade', e.target.value)}
              />
              <div className="preset-row">
                {API_GRADE_PRESETS.map((g) => (
                  <button
                    key={g.label}
                    type="button"
                    className={`preset-chip ${Math.abs(Number(pipeSpec.smys_mpa) - g.smys) < 1 ? 'active' : ''}`}
                    onClick={() =>
                      onPipeSpecChange({ ...pipeSpec, material_grade: g.grade, smys_mpa: g.smys })
                    }
                  >
                    {g.label}
                  </button>
                ))}
              </div>
            </div>

            <div className="field">
              <label>SMYS (MPa)</label>
              <input
                type="number"
                step="1"
                value={pipeSpec.smys_mpa}
                onChange={(e) => handleSpecField('smys_mpa', Number(e.target.value))}
              />
            </div>

            <div className="field">
              <label>Varsayılan Et Kalınlığı / WT (mm)</label>
              <input
                type="number"
                step="0.01"
                value={pipeSpec.default_wall_thickness_mm}
                onChange={(e) => handleSpecField('default_wall_thickness_mm', Number(e.target.value))}
              />
            </div>

            <div className="field">
              <label>Dizayn Basıncı / P_dizayn (bar)</label>
              <input
                type="number"
                step="0.1"
                value={pipeSpec.design_pressure_bar}
                onChange={(e) => handleSpecField('design_pressure_bar', Number(e.target.value))}
              />
            </div>

            <div className="field">
              <label>Varsayılan Lokasyon Sınıfı (1–4)</label>
              <select
                value={pipeSpec.default_location_class}
                onChange={(e) => handleSpecField('default_location_class', Number(e.target.value))}
              >
                <option value={1}>Class 1 (Pmin = 1.25 × P_d)</option>
                <option value={2}>Class 2 (Pmin = 1.25 × P_d)</option>
                <option value={3}>Class 3 (Pmin = 1.50 × P_d)</option>
                <option value={4}>Class 4 (Pmin = 1.50 × P_d)</option>
              </select>
            </div>

            <div className="field">
              <label>İzin Verilen Maks. %SMYS</label>
              <input
                type="number"
                step="0.5"
                min={50}
                max={100}
                value={policy.smys_limit_pct}
                onChange={(e) => handlePolicyField('smys_limit_pct', Number(e.target.value))}
              />
            </div>

            <div className="field">
              <label>Emniyet Marjı (bar)</label>
              <input
                type="number"
                step="0.5"
                min={0}
                value={policy.pressure_margin_bar}
                onChange={(e) => handlePolicyField('pressure_margin_bar', Number(e.target.value))}
              />
            </div>

            <div className="field">
              <label>Test Suyu Sıcaklığı (°C)</label>
              <input
                type="number"
                step="1"
                min={0}
                max={40}
                value={policy.water_temp_c}
                onChange={(e) => handlePolicyField('water_temp_c', Number(e.target.value))}
              />
            </div>
          </div>

          <div className="check-row" style={{ marginTop: 10 }}>
            <label className="check-inline">
              <input
                type="checkbox"
                checked={Boolean(policy.local_smys_check)}
                onChange={(e) => handlePolicyField('local_smys_check', e.target.checked)}
              />
              Yerel KP Basınç / WT SMYS Kontrolü (kapalı iken muhafazakâr: min kot × en ince WT)
            </label>
          </div>
        </div>

        {/* File Dropzone + Manual Add */}
        <div
          className={`dropzone ${dragOver ? 'drag-over' : ''}`}
          style={{ marginTop: 14, padding: '16px 18px' }}
          onDragOver={(e) => {
            e.preventDefault();
            setDragOver(true);
          }}
          onDragLeave={() => setDragOver(false)}
          onDrop={(e) => {
            e.preventDefault();
            setDragOver(false);
            handlePickFiles(e.dataTransfer.files);
          }}
        >
          <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 14, flexWrap: 'wrap' }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
              <FileUp size={20} style={{ color: 'var(--primary)' }} />
              <div>
                <strong>Bölüm Paftalarını Oku (Opsiyonel)</strong>
                <div className="muted" style={{ fontSize: '0.8rem' }}>
                  Tek/çok sayfalı PDF (ör. Section 13–23 taramaları), DWG, DXF, Excel/CSV, KMZ/GIS veya görsel seçin.
                </div>
              </div>
            </div>
            <div className="toolbar">
              <label className="btn btn-outline btn-sm" style={{ cursor: 'pointer', margin: 0 }}>
                Dosya Seç {selectedFiles.length > 0 ? `(${selectedFiles.length})` : ''}
                <input
                  type="file"
                  multiple
                  style={{ display: 'none' }}
                  accept=".pdf,.dwg,.dxf,.xlsx,.xlsm,.xls,.csv,.tsv,.txt,.ncn,.kml,.kmz,.geojson,.gpx,.xml,.png,.jpg,.jpeg,.tif,.tiff,.bmp,.webp"
                  onChange={(e) => handlePickFiles(e.target.files)}
                />
              </label>
              <button
                type="button"
                className="btn btn-primary btn-sm"
                disabled={selectedFiles.length === 0 || parsing || busy}
                onClick={() => handleParseClick(false)}
              >
                {parsing ? 'Paftalar Okunuyor...' : 'Paftaları Oku (Listeyi Yenile)'}
              </button>
              {sections.length > 0 && (
                <button
                  type="button"
                  className="btn btn-outline btn-sm"
                  disabled={selectedFiles.length === 0 || parsing || busy}
                  onClick={() => handleParseClick(true)}
                >
                  Mevcut Listeye Ekle
                </button>
              )}
              <button
                type="button"
                className="btn btn-accent btn-sm"
                onClick={handleAddBlankSection}
              >
                <Plus size={14} />
                Manuel Bölüm Ekle
              </button>
            </div>
          </div>
          {parsing && progressPanel}
          {selectedFiles.length > 0 && (
            <div className="muted" style={{ fontSize: '0.78rem', marginTop: 8 }}>
              Seçili: {selectedFiles.map((f) => f.name).slice(0, 6).join(', ')}
              {selectedFiles.length > 6 ? ` (+${selectedFiles.length - 6} dosya daha)` : ''}
            </div>
          )}
        </div>
      </div>

      {error && (
        <div className="alert-card danger">
          <AlertCircle size={16} style={{ verticalAlign: 'middle', marginRight: 6 }} />
          {error}
        </div>
      )}

      {parseWarnings.length > 0 && (
        <div className="alert-card warning">
          <strong>Okuma Uyarıları ({parseWarnings.length}):</strong>
          <ul className="warn-list">
            {(showAllWarnings ? parseWarnings : parseWarnings.slice(0, 8)).map((w, idx) => (
              <li key={idx}>{w}</li>
            ))}
          </ul>
          {parseWarnings.length > 8 && (
            <button
              type="button"
              className="btn btn-outline btn-sm"
              style={{ marginTop: 6 }}
              onClick={() => setShowAllWarnings((v) => !v)}
            >
              {showAllWarnings ? 'Daha az göster' : `Tümünü göster (+${parseWarnings.length - 8} uyarı)`}
            </button>
          )}
        </div>
      )}

      {/* 2. Editable Test Sections Table */}
      <div className="card">
        <div className="card-header">
          <div>
            <h2>2. Mevcut Test Bölümleri Listesi ({sections.length} bölüm)</h2>
            <p className="muted" style={{ marginBottom: 0 }}>
              Başlangıç/Bitiş KP (paftada varsa <strong>Eğik Mesafe / EM</strong> öncelikli; ör. <code>31+138,40</code> veya metre) ve <code>Hs / He / Hmax / Hmin (m)</code> değerlerini düzenleyip yeni bölüm ekleyebilirsiniz.
            </p>
          </div>
          <div className="toolbar">
            <button type="button" className="btn btn-outline btn-sm" onClick={handleAddBlankSection}>
              <Plus size={14} />
              Manuel Bölüm Ekle
            </button>
            <button
              type="button"
              className="btn btn-primary"
              disabled={sections.length === 0 || hasAnyRowError || busy || parsing}
              onClick={onEvaluate}
            >
              <Activity size={16} />
              {busy ? 'Hidrolik Kontrol Hesaplanıyor...' : 'Hidrolik Kontrolü Hesapla'}
            </button>
          </div>
        </div>

        {sections.length === 0 ? (
          <div className="muted" style={{ padding: '24px 12px', textAlign: 'center' }}>
            Henüz test bölümü yok. Yukarıdan pafta yükleyin veya <strong>&ldquo;Manuel Bölüm Ekle&rdquo;</strong> butonuna tıklayarak ilk bölümü oluşturun.
          </div>
        ) : (
          <div className="table-scroll">
            <table className="data-table">
              <thead>
                <tr>
                  <th>#</th>
                  <th>Bölüm Adı</th>
                  <th>Başlangıç KP (m)</th>
                  <th>Bitiş KP (m)</th>
                  <th className="num text-right">Uzunluk (m)</th>
                  <th className="num text-right">Hs (m)</th>
                  <th className="num text-right">He (m)</th>
                  <th className="num text-right">Hmax (m)</th>
                  <th className="num text-right">Hmin (m)</th>
                  <th className="num text-right">ΔH (m)</th>
                  <th className="num">Et Kalınlığı / WT (mm)</th>
                  <th>Sınıf</th>
                  <th>Kaynak / Güven</th>
                  <th>İşlem</th>
                </tr>
              </thead>
              <tbody>
                {sections.map((sec, idx) => {
                  const rowErrs = rowErrorsMap[idx];
                  const lenM = (Number(sec.end_kp_m) || 0) - (Number(sec.start_kp_m) || 0);
                  const dH = (Number(sec.hmax_m) || 0) - (Number(sec.hmin_m) || 0);
                  const wtSegs = sec.wt_segments || [];
                  const distinctWts = Array.from(
                    new Set(wtSegs.map((w) => Number(w.wall_thickness_mm).toFixed(2)))
                  );
                  const isMultiWt = distinctWts.length > 1 || wtSegs.length > 1;
                  const lowConf = Number(sec.confidence ?? 1) < 0.75;
                  const isWtExpanded = expandedWtIdx === idx;

                  return (
                    <React.Fragment key={`sec-in-${idx}`}>
                      <tr className={rowErrs.length > 0 ? 'row-violation' : ''}>
                        <td className="num">{idx + 1}</td>
                        <td>
                          <input
                            type="text"
                            className="table-input"
                            style={{ minWidth: 110 }}
                            value={sec.name || ''}
                            onChange={(e) =>
                              updateSectionRow(idx, (s) => ({ ...s, name: e.target.value }))
                            }
                            aria-label={`Bölüm ${idx + 1} Adı`}
                          />
                        </td>
                        <td>
                          <input
                            type="text"
                            className="table-input num"
                            style={{ width: 96 }}
                            value={sec.start_kp_text ?? formatKp(sec.start_kp_m)}
                            onChange={(e) =>
                              updateSectionRow(idx, (s) => ({ ...s, start_kp_text: e.target.value }))
                            }
                            onBlur={(e) =>
                              handleKpBlur(idx, 'start_kp_m', 'start_kp_text', e.target.value)
                            }
                            aria-label={`Bölüm ${idx + 1} Başlangıç KP`}
                          />
                        </td>
                        <td>
                          <input
                            type="text"
                            className="table-input num"
                            style={{ width: 96 }}
                            value={sec.end_kp_text ?? formatKp(sec.end_kp_m)}
                            onChange={(e) =>
                              updateSectionRow(idx, (s) => ({ ...s, end_kp_text: e.target.value }))
                            }
                            onBlur={(e) =>
                              handleKpBlur(idx, 'end_kp_m', 'end_kp_text', e.target.value)
                            }
                            aria-label={`Bölüm ${idx + 1} Bitiş KP`}
                          />
                        </td>
                        <td className="num text-right">{lenM > 0 ? fmtNum(lenM, 1) : '-'}</td>
                        <td>
                          <input
                            type="number"
                            step="0.01"
                            className="table-input num text-right"
                            style={{ width: 84 }}
                            value={sec.hs_m}
                            onChange={(e) => handleElevChange(idx, 'hs_m', e.target.value)}
                            aria-label={`Bölüm ${idx + 1} Hs`}
                          />
                        </td>
                        <td>
                          <input
                            type="number"
                            step="0.01"
                            className="table-input num text-right"
                            style={{ width: 84 }}
                            value={sec.he_m}
                            onChange={(e) => handleElevChange(idx, 'he_m', e.target.value)}
                            aria-label={`Bölüm ${idx + 1} He`}
                          />
                        </td>
                        <td>
                          <input
                            type="number"
                            step="0.01"
                            className="table-input num text-right"
                            style={{ width: 84 }}
                            value={sec.hmax_m}
                            onChange={(e) => handleElevChange(idx, 'hmax_m', e.target.value)}
                            aria-label={`Bölüm ${idx + 1} Hmax`}
                          />
                        </td>
                        <td>
                          <input
                            type="number"
                            step="0.01"
                            className="table-input num text-right"
                            style={{ width: 84 }}
                            value={sec.hmin_m}
                            onChange={(e) => handleElevChange(idx, 'hmin_m', e.target.value)}
                            aria-label={`Bölüm ${idx + 1} Hmin`}
                          />
                        </td>
                        <td className="num text-right">{dH >= 0 ? fmtNum(dH, 1) : '-'}</td>
                        <td>
                          {isMultiWt ? (
                            <button
                              type="button"
                              className="btn btn-outline btn-sm"
                              onClick={() => setExpandedWtIdx(isWtExpanded ? null : idx)}
                              title="Çoklu et kalınlığı segmentlerini düzenle"
                            >
                              <Layers size={13} />
                              {distinctWts.join(' / ')} mm ({wtSegs.length})
                            </button>
                          ) : (
                            <div style={{ display: 'flex', alignItems: 'center', gap: 4 }}>
                              <input
                                type="number"
                                step="0.01"
                                className="table-input num text-right"
                                style={{ width: 68 }}
                                value={
                                  wtSegs[0]?.wall_thickness_mm ??
                                  pipeSpec.default_wall_thickness_mm
                                }
                                onChange={(e) => handleSingleWtChange(idx, e.target.value)}
                                aria-label={`Bölüm ${idx + 1} WT`}
                              />
                              <button
                                type="button"
                                className="icon-btn"
                                title="Çoklu WT segmenti düzenle"
                                onClick={() => setExpandedWtIdx(isWtExpanded ? null : idx)}
                              >
                                <Layers size={13} />
                              </button>
                            </div>
                          )}
                        </td>
                        <td>
                          <select
                            className="table-input"
                            style={{ width: 72 }}
                            value={sec.location_class ?? ''}
                            onChange={(e) =>
                              updateSectionRow(idx, (s) => ({
                                ...s,
                                location_class: e.target.value ? Number(e.target.value) : null,
                              }))
                            }
                            aria-label={`Bölüm ${idx + 1} Sınıf`}
                          >
                            <option value="">C{pipeSpec.default_location_class}</option>
                            <option value={1}>C1</option>
                            <option value={2}>C2</option>
                            <option value={3}>C3</option>
                            <option value={4}>C4</option>
                          </select>
                        </td>
                        <td>
                          <div style={{ display: 'flex', flexDirection: 'column', gap: 2 }}>
                            <span
                              className={`badge ${lowConf ? 'warn' : 'ok'}`}
                              style={{ fontSize: '0.72rem' }}
                            >
                              {sec.manual_override
                                ? lowConf
                                  ? `Düzenlendi (%${Math.round(Number(sec.confidence ?? 1) * 100)} OCR)`
                                  : 'Manuel / Düzenlendi'
                                : `%${Math.round(Number(sec.confidence ?? 1) * 100)} Güven`}
                            </span>
                            {Array.isArray(sec.warnings) && sec.warnings.length > 0 && (
                              <span
                                className="badge warn"
                                style={{ fontSize: '0.68rem' }}
                                title={sec.warnings.join(' · ')}
                              >
                                {sec.warnings.length} uyarı
                              </span>
                            )}
                            {sec.source_file && sec.source_file !== 'manuel' && (
                              <span
                                className="muted"
                                style={{
                                  fontSize: '0.7rem',
                                  maxWidth: 130,
                                  overflow: 'hidden',
                                  textOverflow: 'ellipsis',
                                  whiteSpace: 'nowrap',
                                }}
                                title={sec.source_file}
                              >
                                {sec.source_file}
                              </span>
                            )}
                          </div>
                        </td>
                        <td>
                          <div style={{ display: 'flex', gap: 4 }}>
                            <button
                              type="button"
                              className="icon-btn"
                              title="Bölümü Kopyala"
                              onClick={() => handleDuplicateSection(idx)}
                            >
                              <Copy size={13} />
                            </button>
                            <button
                              type="button"
                              className="icon-btn danger"
                              title="Bölümü Sil"
                              onClick={() => handleDeleteSection(idx)}
                            >
                              <Trash2 size={13} />
                            </button>
                          </div>
                        </td>
                      </tr>
                      {rowErrs.length > 0 && (
                        <tr className="violation-detail-row">
                          <td colSpan={14}>
                            <AlertTriangle size={13} style={{ verticalAlign: 'middle', marginRight: 5 }} />
                            {rowErrs.join(' · ')}
                          </td>
                        </tr>
                      )}
                      {isWtExpanded && (
                        <tr>
                          <td colSpan={14} style={{ background: 'var(--surface-subtle)', padding: 12 }}>
                            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 8 }}>
                              <strong>{sec.name || `Bölüm ${idx + 1}`} — Et Kalınlığı Segmentleri (mm)</strong>
                              <button
                                type="button"
                                className="btn btn-outline btn-sm"
                                onClick={() => handleAddWtSeg(idx)}
                              >
                                <Plus size={13} />
                                WT Segmenti Ekle
                              </button>
                            </div>
                            <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8 }}>
                              {wtSegs.map((sg, sIdx) => (
                                <div
                                  key={`wt-${idx}-${sIdx}`}
                                  style={{
                                    display: 'flex',
                                    alignItems: 'center',
                                    gap: 6,
                                    padding: '6px 8px',
                                    background: 'var(--surface)',
                                    border: '1px solid var(--border)',
                                    borderRadius: 6,
                                  }}
                                >
                                  <span className="muted" style={{ fontSize: '0.75rem' }}>KP Baş:</span>
                                  <input
                                    type="number"
                                    step="0.01"
                                    className="table-input num"
                                    style={{ width: 85 }}
                                    value={sg.start_kp_m}
                                    onChange={(e) => handleWtSegEdit(idx, sIdx, 'start_kp_m', e.target.value)}
                                  />
                                  <span className="muted" style={{ fontSize: '0.75rem' }}>Bitiş:</span>
                                  <input
                                    type="number"
                                    step="0.01"
                                    className="table-input num"
                                    style={{ width: 85 }}
                                    value={sg.end_kp_m}
                                    onChange={(e) => handleWtSegEdit(idx, sIdx, 'end_kp_m', e.target.value)}
                                  />
                                  <span className="muted" style={{ fontSize: '0.75rem' }}>WT (mm):</span>
                                  <input
                                    type="number"
                                    step="0.01"
                                    className="table-input num"
                                    style={{ width: 65 }}
                                    value={sg.wall_thickness_mm}
                                    onChange={(e) =>
                                      handleWtSegEdit(idx, sIdx, 'wall_thickness_mm', e.target.value)
                                    }
                                  />
                                  <button
                                    type="button"
                                    className="icon-btn danger"
                                    onClick={() => handleRemoveWtSeg(idx, sIdx)}
                                  >
                                    <Trash2 size={12} />
                                  </button>
                                </div>
                              ))}
                            </div>
                          </td>
                        </tr>
                      )}
                    </React.Fragment>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {/* 3. Hydraulic Control Results + Charts + Export Center */}
      {plan && profile && (
        <div className="stack">
          {auditStale && (
            <div className="alert-card warning">
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 12, flexWrap: 'wrap' }}>
                <span>
                  <strong>Sonuçlar güncel değil:</strong> Tabloda veya boru parametrelerinde değişiklik yapıldı.
                </span>
                <button
                  type="button"
                  className="btn btn-primary btn-sm"
                  disabled={busy || hasAnyRowError}
                  onClick={onEvaluate}
                >
                  Kontrolü Yeniden Hesapla
                </button>
              </div>
            </div>
          )}

          <div className="kpi-grid">
            <div className="kpi-card">
              <span>Kontrol Edilen Bölüm</span>
              <strong>{plan.section_count} adet</strong>
            </div>
            <div className="kpi-card">
              <span>NGTL 5007 Durumu</span>
              <strong style={{ color: plan.feasible_all ? 'var(--ok)' : 'var(--danger)' }}>
                {passedCount} Uygun / {failedCount} Aşım
              </strong>
            </div>
            <div className="kpi-card">
              <span>Toplam Uzunluk</span>
              <strong>{fmtNum(plan.total_length_m / 1000, 2)} km</strong>
            </div>
            <div className="kpi-card">
              <span>Toplam Test Suyu</span>
              <strong>{fmtNum(plan.total_volume_m3, 1)} m³</strong>
            </div>
            <div className="kpi-card">
              <span>En Yüksek %SMYS</span>
              <strong style={{ color: maxSmysPct > policy.smys_limit_pct ? 'var(--danger)' : 'var(--text)' }}>
                %{fmtNum(maxSmysPct, 1)}
              </strong>
            </div>
          </div>

          <div className="inspector-tabs-bar">
            <div className="inspector-tabs">
              <button
                type="button"
                className={`inspector-tab ${resultTab === 'table' ? 'active' : ''}`}
                onClick={() => setResultTab('table')}
              >
                Hidrolik Hesap Tablosu ({plan.section_count})
              </button>
              <button
                type="button"
                className={`inspector-tab ${resultTab === 'charts' ? 'active' : ''}`}
                onClick={() => setResultTab('charts')}
              >
                Kesit Profili (2D / 3D)
              </button>
              <button
                type="button"
                className={`inspector-tab ${resultTab === 'export' ? 'active' : ''}`}
                onClick={() => setResultTab('export')}
              >
                Çıktı ve Rapor Merkezi (Excel / PDF / CAD)
              </button>
            </div>
          </div>

          {resultTab === 'table' && (
            <div className="card">
              <div className="card-header">
                <h2>Mevcut Test Bölümleri Hidrolik Kontrol Sonuçları (NGTL 5007)</h2>
                {selectedSectionNo !== 'all' && (
                  <button
                    type="button"
                    className="btn btn-outline btn-sm"
                    onClick={() => setSelectedSectionNo('all')}
                  >
                    Bölüm Filtresini Kaldır
                  </button>
                )}
              </div>
              <div className="table-scroll">
                <table className="data-table">
                  <thead>
                    <tr>
                      <th>Bölüm</th>
                      <th>KP Aralığı</th>
                      <th className="num text-right">Uzunluk (m)</th>
                      <th className="num text-right">Hacim (m³)</th>
                      <th className="num text-right">Hs / He (m)</th>
                      <th className="num text-right">Hmin / Hmax (m)</th>
                      <th className="num text-right">Pmin (bar)</th>
                      <th className="num text-right">Pmax (bar)</th>
                      <th className="num text-right">Pbaş / Pbit (bar)</th>
                      <th className="num text-right">Limit (bar)</th>
                      <th className="num text-right">WT (mm)</th>
                      <th className="num text-right">%SMYS</th>
                      <th className="num text-right">Vp (m³/bar)</th>
                      <th className="num text-right">dP/dT (bar/°C)</th>
                      <th className="num text-right">Prob</th>
                      <th>Durum</th>
                    </tr>
                  </thead>
                  <tbody>
                    {plan.sections.map((s) => {
                      const reasons = s.infeasibility_causes || s.infeasible_reasons || [];
                      const displayTitle = s.section_name ? `${s.label} (${s.section_name})` : s.label;
                      const isSel = selectedSectionNo !== 'all' && Number(selectedSectionNo) === s.section_no;
                      return (
                        <React.Fragment key={`res-${s.section_no}`}>
                          <tr
                            className={`${isSel ? 'row-selected' : ''} ${!s.feasible ? 'row-violation' : ''}`}
                            style={{ cursor: 'pointer' }}
                            onClick={() =>
                              setSelectedSectionNo(
                                selectedSectionNo === String(s.section_no) ? 'all' : String(s.section_no)
                              )
                            }
                          >
                            <td><strong>{displayTitle}</strong></td>
                            <td className="num">{s.start_kp_formatted} – {s.end_kp_formatted}</td>
                            <td className="num text-right">{fmtNum(s.length_m, 1)}</td>
                            <td className="num text-right">{fmtNum(s.volume_m3, 1)}</td>
                            <td className="num text-right">
                              {fmtNum(s.start_elevation_m, 1)} / {fmtNum(s.end_elevation_m, 1)}
                            </td>
                            <td className="num text-right">
                              {fmtNum(s.min_elevation_m, 1)} / {fmtNum(s.max_elevation_m, 1)}
                            </td>
                            <td className="num text-right">{fmtNum(s.p_min_bar, 2)}</td>
                            <td className="num text-right">{fmtNum(s.p_max_bar, 2)}</td>
                            <td className="num text-right">
                              {fmtNum(s.p_start_bar, 2)} / {fmtNum(s.p_end_bar, 2)}
                            </td>
                            <td className="num text-right">{fmtNum(s.allowable_p_max_bar, 2)}</td>
                            <td className="num text-right">{fmtNum(s.limiting_wt_mm, 2)}</td>
                            <td className="num text-right">%{fmtNum(s.smys_utilization_pct, 1)}</td>
                            <td className="num text-right">{fmtNum(s.vp_m3_per_bar, 3)}</td>
                            <td className="num text-right">{fmtNum(s.dp_dt_bar_per_c, 2)}</td>
                            <td className="num text-right">{s.probes.length}</td>
                            <td>
                              {s.feasible ? (
                                <span className="pill pass">
                                  <CheckCircle2 size={13} /> Uygun
                                </span>
                              ) : (
                                <span className="pill fail">
                                  <AlertCircle size={13} /> Aşım
                                </span>
                              )}
                            </td>
                          </tr>
                          {!s.feasible && reasons.length > 0 && (
                            <tr className="violation-detail-row">
                              <td colSpan={16}>
                                <strong>{displayTitle} Sınır Aşımı:</strong> {reasons.join(' · ')}
                              </td>
                            </tr>
                          )}
                        </React.Fragment>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            </div>
          )}

          {resultTab === 'charts' && (
            <div className="stack">
              <div className="toolbar">
                <button
                  type="button"
                  className={`btn btn-sm ${chartView === '2d' ? 'btn-primary' : 'btn-outline'}`}
                  onClick={() => setChartView('2d')}
                >
                  2D Kesit ve Basınç Zarfı
                </button>
                <button
                  type="button"
                  className={`btn btn-sm ${chartView === '3d' ? 'btn-primary' : 'btn-outline'}`}
                  onClick={() => setChartView('3d')}
                >
                  3D Boru Hattı
                </button>
                <button
                  type="button"
                  className={`btn btn-sm ${chartView === 'split' ? 'btn-primary' : 'btn-outline'}`}
                  onClick={() => setChartView('split')}
                >
                  2D + 3D Bölünmüş
                </button>
              </div>
              {(chartView === '3d' || chartView === 'split') && (
                <Suspense fallback={<div className="card">3D Sahne Yükleniyor...</div>}>
                  <Pipeline3DViewer
                    profile={profile}
                    plan={plan}
                    policy={policy}
                    mode="sections"
                    lockedSplits={[]}
                    selectedSectionNo={selectedSectionNo}
                    onSelectSectionNo={setSelectedSectionNo}
                    hoveredKp={hoveredKp}
                    onHoverKp={setHoveredKp}
                  />
                </Suspense>
              )}
              {(chartView === '2d' || chartView === 'split') && (
                <InteractiveProfileChart
                  profile={profile}
                  plan={plan}
                  lockedSplits={[]}
                  readOnly
                  selectedSectionNo={selectedSectionNo}
                  onSelectSectionNo={setSelectedSectionNo}
                  hoveredKp={hoveredKp}
                  onHoverKp={setHoveredKp}
                  busy={busy}
                />
              )}
            </div>
          )}

          {resultTab === 'export' && (
            <ExportPanel profile={profile} plan={plan} />
          )}
        </div>
      )}
    </div>
  );
}
