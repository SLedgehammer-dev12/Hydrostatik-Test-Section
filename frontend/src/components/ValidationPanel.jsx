import React, { useMemo, useState } from 'react';
import { AlertTriangle, Plus, Trash2 } from 'lucide-react';
import { FEATURE_LABELS, formatKp } from '../utils/formatters.js';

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

export default function ValidationPanel({
  profile,
  sheets = [],
  policy,
  distinctWts,
  wtDecisionConfirmed = true,
  onConfirmWtDecision,
  preview3dNode = null,
  onProfileChange,
  onPolicyChange,
  onOptimize,
  busy,
}) {
  const [activeTab, setActiveTab] = useState(
    (profile.wt_segments?.length || 0) > 0 ? 'wt' : 'pts'
  );
  const [tableFilter, setTableFilter] = useState('');
  const [showAllPoints, setShowAllPoints] = useState(false);

  const [newWt, setNewWt] = useState({ start_kp_m: 0, end_kp_m: 1000, wall_thickness_mm: 8.0 });
  const [newWs, setNewWs] = useState({
    kp_m: 0,
    name: 'Su Kaynağı',
    purpose: 'both',
    has_road_access: true,
  });
  const [newFeat, setNewFeat] = useState({
    kp_start_m: 0,
    kp_end_m: 50,
    feature_type: 'wet_stream',
    name: 'Dere Geçişi',
    force_split: false,
    forbid_header: true,
    isolate_pretest: false,
  });
  const [newClass, setNewClass] = useState({ start_kp_m: 0, end_kp_m: 1000, location_class: 3 });
  const [newPoint, setNewPoint] = useState({ kp_m: 0, ground_elev_m: 100, pipe_elev_m: '' });

  const updateField = (key, val) => {
    onProfileChange({ ...profile, [key]: val });
  };

  const updatePolicy = (key, val) => {
    onPolicyChange({ ...policy, [key]: val });
  };

  const hasMultiWt = distinctWts.length > 1;

  const hydraulicWindow = useMemo(() => {
    const od = Number(profile.od_mm);
    const minSegWt =
      distinctWts.length > 0
        ? Math.min(...distinctWts)
        : Number(profile.default_wall_thickness_mm);
    const wt = Number(minSegWt);
    const smys = Number(profile.smys_mpa);
    const pd = Number(profile.design_pressure_bar);
    const smysLimit = Number(policy.smys_limit_pct);
    const margin = Number(policy.pressure_margin_bar);
    const valid =
      Number.isFinite(od) && od > 0 &&
      Number.isFinite(wt) && wt > 0 &&
      Number.isFinite(smys) && smys > 0 &&
      Number.isFinite(pd) && pd > 0 &&
      Number.isFinite(smysLimit) && smysLimit > 0 && smysLimit <= 100 &&
      Number.isFinite(margin) && margin >= 0;
    const factor = Number(profile.default_location_class) >= 3 ? 1.5 : 1.25;
    if (!valid) {
      return { valid: false, factor, wt: 0, pMin: 0, p100: 0, pAllow: 0, dzMax: -1 };
    }
    const pMin = factor * pd;
    const p100 = ((2.0 * smys * wt) / od) * 10.0;
    const pAllow = p100 * (smysLimit / 100.0) - margin;
    const dzMax = (pAllow - pMin) / 0.09806;
    return { valid: true, factor, wt, pMin, p100, pAllow, dzMax };
  }, [
    profile.od_mm,
    profile.default_wall_thickness_mm,
    profile.smys_mpa,
    profile.design_pressure_bar,
    profile.default_location_class,
    policy.smys_limit_pct,
    policy.pressure_margin_bar,
    distinctWts,
  ]);

  const lowConfCount = useMemo(() => {
    const lowPts = (profile.points || []).filter((p) => (p.confidence ?? 1) < 0.75).length;
    const lowWt = (profile.wt_segments || []).filter((s) => (s.confidence ?? 1) < 0.75).length;
    const lowSh = (sheets || []).filter((s) => (s.confidence ?? 1) < 0.75).length;
    return lowPts + lowWt + lowSh;
  }, [profile.points, profile.wt_segments, sheets]);

  const q = tableFilter.trim().toLocaleLowerCase('tr-TR');

  const filteredFeatures = useMemo(() => {
    const list = (profile.features || []).map((item, idx) => ({ item, idx }));
    if (!q) return list;
    return list.filter(
      ({ item }) =>
        String(item.name || '').toLocaleLowerCase('tr-TR').includes(q) ||
        String(FEATURE_LABELS[item.feature_type] || item.feature_type).toLocaleLowerCase('tr-TR').includes(q) ||
        formatKp(item.kp_start_m).includes(q)
    );
  }, [profile.features, q]);

  const filteredPoints = useMemo(() => {
    const list = (profile.points || []).map((item, idx) => ({ item, idx }));
    if (!q) return showAllPoints ? list : list.slice(0, 25);
    return list.filter(
      ({ item }) =>
        formatKp(item.kp_m).includes(q) ||
        String(item.kp_m).includes(q) ||
        String(item.source_file || '').toLocaleLowerCase('tr-TR').includes(q)
    );
  }, [profile.points, q, showAllPoints]);

  const tabs = [
    { id: 'wt', label: 'Et Kalınlığı', count: profile.wt_segments?.length || 0 },
    { id: 'pts', label: 'KP–Kot Noktaları', count: profile.points?.length || 0 },
    { id: 'feat', label: 'Özel Geçişler', count: profile.features?.length || 0 },
    { id: 'cls', label: 'İnşaat Sınıfı', count: profile.class_zones?.length || 0 },
    { id: 'ws', label: 'Su Kaynakları', count: profile.water_sources?.length || 0 },
    ...(sheets.length > 0 ? [{ id: 'sheets', label: 'Okunan Paftalar', count: sheets.length }] : []),
    ...(preview3dNode ? [{ id: 'p3d', label: '3D Önizleme', count: null }] : []),
  ];

  const windowBadge = !hydraulicWindow.valid
    ? { cls: 'warn', style: { background: 'var(--danger-bg)', borderColor: 'var(--danger-border)', color: 'var(--danger)' }, text: 'Geçersiz Parametre' }
    : hydraulicWindow.dzMax <= 5
      ? { cls: 'warn', style: { background: 'var(--danger-bg)', borderColor: 'var(--danger-border)', color: 'var(--danger)' }, text: 'Pencere Kapalı' }
      : hydraulicWindow.dzMax < 50
      ? { cls: 'warn', style: {}, text: `Dar Pencere (${hydraulicWindow.dzMax.toFixed(0)} m)` }
      : { cls: 'ok', style: {}, text: 'Pencere Açık' };

  const needsWtChoice = hasMultiWt && !wtDecisionConfirmed;

  return (
    <div className="stack">
      {hasMultiWt && (
        <div className="alert-card warning">
          <div className="alert-head">
            <AlertTriangle size={18} />
            <strong>
              Çoklu et kalınlığı tespit edildi:{' '}
              <span className="num">{distinctWts.map((w) => `${w} mm`).join(' / ')}</span>
              {needsWtChoice && ' — Hesaplama öncesi strateji seçin'}
            </strong>
          </div>
          <div className="radio-row">
            <label className={`radio-pill ${wtDecisionConfirmed && !policy.split_on_wt_change ? 'selected' : ''}`}>
              <input
                type="radio"
                name="wt_strategy"
                checked={wtDecisionConfirmed && !policy.split_on_wt_change}
                onChange={() => {
                  updatePolicy('split_on_wt_change', false);
                  onConfirmWtDecision?.();
                }}
              />
              <span>Birleşik test (en düşük kot × en ince et kalınlığı)</span>
            </label>
            <label className={`radio-pill ${wtDecisionConfirmed && policy.split_on_wt_change ? 'selected' : ''}`}>
              <input
                type="radio"
                name="wt_strategy"
                checked={wtDecisionConfirmed && policy.split_on_wt_change}
                onChange={() => {
                  updatePolicy('split_on_wt_change', true);
                  onConfirmWtDecision?.();
                }}
              />
              <span>Et kalınlığı değişiminde ayrı bölüm aç</span>
            </label>
          </div>
        </div>
      )}

      {profile.warnings?.length > 0 && (
        <div className="alert-card warning">
          <strong>Pafta okuma ve doğrulama notları ({profile.warnings.length})</strong>
          <ul style={{ margin: '2px 0 0', paddingLeft: 18 }}>
            {profile.warnings.map((w, i) => (
              <li key={i}>{w}</li>
            ))}
          </ul>
        </div>
      )}

      <div className="layout-validation-top">
        {/* Left: Pipe & Material Parameters with Quick Inch & API 5L Presets */}
        <div className="card">
          <div className="card-header" style={{ marginBottom: 8 }}>
            <h2>Boru hattı ve dizayn parametreleri</h2>
          </div>

          <div style={{ display: 'flex', flexDirection: 'column', gap: 6, marginBottom: 10 }}>
            <div className="preset-row">
              <span style={{ fontSize: '0.75rem', color: 'var(--muted)', minWidth: 52 }}>Standart Ø:</span>
              {PIPE_INCH_PRESETS.map((p) => (
                <button
                  key={p.label}
                  type="button"
                  className={`preset-chip ${Math.abs(Number(profile.od_mm) - p.mm) < 0.2 ? 'active' : ''}`}
                  onClick={() => updateField('od_mm', p.mm)}
                  title={`${p.label} = ${p.mm} mm`}
                >
                  {p.label}
                </button>
              ))}
            </div>
            <div className="preset-row">
              <span style={{ fontSize: '0.75rem', color: 'var(--muted)', minWidth: 52 }}>API 5L:</span>
              {API_GRADE_PRESETS.map((g) => (
                <button
                  key={g.label}
                  type="button"
                  className={`preset-chip ${Math.abs(Number(profile.smys_mpa) - g.smys) < 1 ? 'active' : ''}`}
                  onClick={() =>
                    onProfileChange({
                      ...profile,
                      material_grade: g.grade,
                      smys_mpa: g.smys,
                    })
                  }
                  title={`${g.grade} (${g.smys} MPa)`}
                >
                  {g.label}
                </button>
              ))}
            </div>
          </div>

          <div className="form-grid">
            <label>
              <span>Proje Adı</span>
              <input
                type="text"
                value={profile.project_name}
                onChange={(e) => updateField('project_name', e.target.value)}
              />
            </label>
            <label>
              <span>Malzeme Kalitesi</span>
              <input
                type="text"
                value={profile.material_grade || ''}
                onChange={(e) => updateField('material_grade', e.target.value)}
              />
            </label>
            <label>
              <span>Dış Çap OD (mm)</span>
              <input
                type="number"
                step="0.1"
                value={profile.od_mm}
                onChange={(e) => updateField('od_mm', Number(e.target.value))}
              />
            </label>
            <label>
              <span>Varsayılan Et Kalınlığı (mm)</span>
              <input
                type="number"
                step="0.1"
                value={profile.default_wall_thickness_mm}
                onChange={(e) => updateField('default_wall_thickness_mm', Number(e.target.value))}
              />
            </label>
            <label>
              <span>SMYS Akma Dayanımı (MPa)</span>
              <input
                type="number"
                step="1"
                value={profile.smys_mpa}
                onChange={(e) => updateField('smys_mpa', Number(e.target.value))}
              />
            </label>
            <label>
              <span>Dizayn Basıncı Pd (bar)</span>
              <input
                type="number"
                step="0.5"
                value={profile.design_pressure_bar}
                onChange={(e) => updateField('design_pressure_bar', Number(e.target.value))}
              />
            </label>
            <label>
              <span>Varsayılan İnşaat Sınıfı</span>
              <select
                value={profile.default_location_class}
                onChange={(e) => updateField('default_location_class', Number(e.target.value))}
              >
                <option value={1}>Class 1 (min 1.25 × Pd)</option>
                <option value={2}>Class 2 (min 1.25 × Pd)</option>
                <option value={3}>Class 3 (min 1.50 × Pd)</option>
                <option value={4}>Class 4 (min 1.50 × Pd)</option>
              </select>
            </label>
            <label>
              <span>Test Suyu Sıcaklığı (°C)</span>
              <input
                type="number"
                step="1"
                value={policy.water_temp_c}
                onChange={(e) => updatePolicy('water_temp_c', Number(e.target.value))}
              />
            </label>
          </div>
        </div>

        {/* Right: Live Hydraulic Pressure Window + NGTL 5007 Limits */}
        <div className="card">
          <div className="card-header" style={{ marginBottom: 8 }}>
            <h2>Hidrolik basınç penceresi ve NGTL 5007 kısıtları</h2>
            <span className={`badge ${windowBadge.cls}`} style={windowBadge.style}>
              {windowBadge.text}
            </span>
          </div>

          <div className="hydraulic-window-grid" style={{ marginBottom: 10 }}>
            <div className="hydraulic-metric">
              <span>Alt Limit ({hydraulicWindow.factor.toFixed(2)}×Pd)</span>
              <strong>{hydraulicWindow.pMin.toFixed(2)} bar</strong>
            </div>
            <div className="hydraulic-metric">
              <span>İzin Verilen Pmax ({hydraulicWindow.wt.toFixed(1)} mm)</span>
              <strong style={{ color: 'var(--primary)' }}>{hydraulicWindow.pAllow.toFixed(2)} bar</strong>
            </div>
            <div className="hydraulic-metric">
              <span>Maks. Statik Kot Farkı (ΔZ)</span>
              <strong
                style={{
                  color:
                    hydraulicWindow.dzMax <= 5
                      ? 'var(--danger)'
                      : hydraulicWindow.dzMax < 50
                      ? 'var(--warn)'
                      : 'var(--ok)',
                }}
              >
                {Math.max(0, hydraulicWindow.dzMax).toFixed(1)} m
              </strong>
            </div>
          </div>

          <div className="form-grid">
            <label>
              <span>Maks. Bölüm Uzunluğu (m)</span>
              <input
                type="number"
                step="500"
                value={policy.max_length_m}
                onChange={(e) => updatePolicy('max_length_m', Number(e.target.value))}
              />
            </label>
            <label>
              <span>Maks. Bölüm Hacmi (m³)</span>
              <input
                type="number"
                step="250"
                value={policy.max_volume_m3}
                onChange={(e) => updatePolicy('max_volume_m3', Number(e.target.value))}
              />
            </label>
            <label>
              <span>Üst Basınç Limiti (%SMYS)</span>
              <input
                type="number"
                step="0.5"
                min="50"
                max="100"
                value={policy.smys_limit_pct}
                onChange={(e) => updatePolicy('smys_limit_pct', Number(e.target.value))}
              />
            </label>
            <label>
              <span>Ek Güvenlik Marjı (bar)</span>
              <input
                type="number"
                step="0.5"
                min="0"
                value={policy.pressure_margin_bar}
                onChange={(e) => updatePolicy('pressure_margin_bar', Number(e.target.value))}
              />
            </label>
          </div>

          <div className="toggle-list">
            <label className="toggle-item">
              <input
                type="checkbox"
                checked={policy.split_at_stations}
                onChange={(e) => updatePolicy('split_at_stations', e.target.checked)}
              />
              <span>Pig ve vana istasyonlarında otomatik böl</span>
            </label>
            <label className="toggle-item">
              <input
                type="checkbox"
                checked={policy.forbid_header_in_crossings}
                onChange={(e) => updatePolicy('forbid_header_in_crossings', e.target.checked)}
              />
              <span>Dere, karayolu, demiryolu ve HDD geçişleri içine test başlığı koyma</span>
            </label>
            <label className="toggle-item">
              <input
                type="checkbox"
                checked={policy.isolate_crossings_as_pretest}
                onChange={(e) => updatePolicy('isolate_crossings_as_pretest', e.target.checked)}
              />
              <span>Özel geçişleri ayrı ön-test bölümü olarak ayır</span>
            </label>
            <label className="toggle-item">
              <input
                type="checkbox"
                checked={policy.split_on_class_change}
                onChange={(e) => updatePolicy('split_on_class_change', e.target.checked)}
              />
              <span>İnşaat sınıfı (Class 3/4) sınırlarında ayrı bölüm aç</span>
            </label>
            <label className="toggle-item">
              <input
                type="checkbox"
                checked={Boolean(policy.local_smys_check)}
                onChange={(e) => updatePolicy('local_smys_check', e.target.checked)}
              />
              <span>Nokta bazlı yerel %SMYS kontrolü uygula (lokal et kalınlığı)</span>
            </label>
          </div>
        </div>
      </div>

      {/* Bottom: Unified Tabbed Data Inspector */}
      <div className="card inspector-card">
        <div className="inspector-tabs-bar">
          <div className="inspector-tabs" role="tablist" aria-label="Profil veri tabloları">
            {tabs.map((t) => (
              <button
                key={t.id}
                type="button"
                role="tab"
                aria-selected={activeTab === t.id}
                className={`inspector-tab ${activeTab === t.id ? 'active' : ''}`}
                onClick={() => setActiveTab(t.id)}
              >
                <span>{t.label}</span>
                {t.count !== null && <span className="inspector-count">{t.count}</span>}
              </button>
            ))}
          </div>

          <div className="toolbar">
            {lowConfCount > 0 && (
              <span className="badge warn">{lowConfCount} düşük güvenli kayıt</span>
            )}
            {(activeTab === 'pts' || activeTab === 'feat') && (
              <input
                type="search"
                placeholder="KP veya açıklama filtrele..."
                value={tableFilter}
                onChange={(e) => setTableFilter(e.target.value)}
                style={{
                  height: 28,
                  width: 195,
                  padding: '0 8px',
                  fontSize: '0.78rem',
                  border: '1px solid var(--border)',
                  borderRadius: 4,
                  background: '#fff',
                }}
              />
            )}
          </div>
        </div>

        <div className="inspector-body">
          {activeTab === 'wt' && (
            <>
              <div className="table-scroll-fixed">
                <table className="data-table">
                  <thead>
                    <tr>
                      <th>KP Aralığı</th>
                      <th className="num text-right">Başlangıç KP (m)</th>
                      <th className="num text-right">Bitiş KP (m)</th>
                      <th className="num text-right">Et Kalınlığı WT (mm)</th>
                      <th className="num text-right">Uzunluk (m)</th>
                      <th style={{ width: 90 }}></th>
                    </tr>
                  </thead>
                  <tbody>
                    {(profile.wt_segments || []).length === 0 && (
                      <tr>
                        <td colSpan={6} style={{ color: 'var(--muted)', textAlign: 'center', padding: 16 }}>
                          Ayrı et kalınlığı segmenti yok; tüm hat varsayılan {profile.default_wall_thickness_mm} mm ile hesaplanır.
                        </td>
                      </tr>
                    )}
                    {(profile.wt_segments || []).map((seg, i) => (
                      <tr key={i} className={(seg.confidence ?? 1) < 0.75 ? 'low-conf-row' : undefined}>
                        <td className="num">
                          {formatKp(seg.start_kp_m)} – {formatKp(seg.end_kp_m)}
                        </td>
                        <td>
                          <input
                            type="number"
                            className="text-right"
                            value={seg.start_kp_m}
                            onChange={(e) => {
                              const next = [...profile.wt_segments];
                              next[i] = { ...seg, start_kp_m: Number(e.target.value) };
                              updateField('wt_segments', next);
                            }}
                          />
                        </td>
                        <td>
                          <input
                            type="number"
                            className="text-right"
                            value={seg.end_kp_m}
                            onChange={(e) => {
                              const next = [...profile.wt_segments];
                              next[i] = { ...seg, end_kp_m: Number(e.target.value) };
                              updateField('wt_segments', next);
                            }}
                          />
                        </td>
                        <td>
                          <input
                            type="number"
                            step="0.1"
                            className="text-right"
                            value={seg.wall_thickness_mm}
                            onChange={(e) => {
                              const next = [...profile.wt_segments];
                              next[i] = { ...seg, wall_thickness_mm: Number(e.target.value) };
                              updateField('wt_segments', next);
                            }}
                          />
                        </td>
                        <td className="num text-right">
                          {Math.max(0, Number(seg.end_kp_m) - Number(seg.start_kp_m)).toFixed(1)}
                        </td>
                        <td className="text-right">
                          <div style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
                            {(seg.confidence ?? 1) < 0.75 && (
                              <span className="badge warn" title="Düşük OCR/CAD güven skoru">
                                %{Math.round((seg.confidence ?? 0) * 100)}
                              </span>
                            )}
                            <button
                              type="button"
                              className="icon-btn danger"
                              aria-label="Et kalınlığı segmentini sil"
                              onClick={() => updateField('wt_segments', profile.wt_segments.filter((_, idx) => idx !== i))}
                            >
                              <Trash2 size={14} />
                            </button>
                          </div>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <div className="inline-add">
                <input
                  type="number"
                  placeholder="Başlangıç KP (m)"
                  value={newWt.start_kp_m}
                  onChange={(e) => setNewWt({ ...newWt, start_kp_m: Number(e.target.value) })}
                />
                <input
                  type="number"
                  placeholder="Bitiş KP (m)"
                  value={newWt.end_kp_m}
                  onChange={(e) => setNewWt({ ...newWt, end_kp_m: Number(e.target.value) })}
                />
                <input
                  type="number"
                  step="0.1"
                  placeholder="WT (mm)"
                  value={newWt.wall_thickness_mm}
                  onChange={(e) => setNewWt({ ...newWt, wall_thickness_mm: Number(e.target.value) })}
                />
                <button
                  type="button"
                  className="btn btn-outline"
                  onClick={() => updateField('wt_segments', [...(profile.wt_segments || []), newWt])}
                >
                  <Plus size={14} /> Segment Ekle
                </button>
              </div>
            </>
          )}

          {activeTab === 'pts' && (
            <>
              {(profile.points?.length || 0) > 25 && !q && (
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 8, fontSize: '0.8rem', color: 'var(--muted)' }}>
                  <span>
                    Gösterilen: <strong className="num">{showAllPoints ? profile.points.length : 25}</strong> /{' '}
                    <span className="num">{profile.points.length}</span> nokta
                  </span>
                  <button type="button" className="btn btn-outline btn-sm" onClick={() => setShowAllPoints((v) => !v)}>
                    {showAllPoints ? 'İlk 25 Noktayı Göster' : `Tümünü Göster (${profile.points.length})`}
                  </button>
                </div>
              )}
              <div className="table-scroll-fixed">
                <table className="data-table">
                  <thead>
                    <tr>
                      <th>KP</th>
                      <th className="num text-right">KP (m)</th>
                      <th className="num text-right">Zemin Kotu (m)</th>
                      <th className="num text-right">Boru Kotu (m)</th>
                      <th>Kaynak</th>
                      <th style={{ width: 50 }}></th>
                    </tr>
                  </thead>
                  <tbody>
                    {filteredPoints.map(({ item: pt, idx: i }) => (
                      <tr key={i} className={(pt.confidence ?? 1) < 0.75 ? 'low-conf-row' : undefined}>
                        <td className="num">
                          {formatKp(pt.kp_m)}
                          {(pt.confidence ?? 1) < 0.75 && (
                            <span className="badge warn" style={{ marginLeft: 6 }} title="Düşük OCR/CAD güven skoru">
                              %{Math.round((pt.confidence ?? 0) * 100)}
                            </span>
                          )}
                        </td>
                        <td>
                          <input
                            type="number"
                            className="text-right"
                            value={pt.kp_m}
                            onChange={(e) => {
                              const next = [...profile.points];
                              next[i] = { ...pt, kp_m: Number(e.target.value) };
                              updateField('points', next);
                            }}
                            onBlur={() => {
                              const sorted = [...(profile.points || [])].sort((a, b) => a.kp_m - b.kp_m);
                              updateField('points', sorted);
                            }}
                          />
                        </td>
                        <td>
                          <input
                            type="number"
                            step="0.01"
                            className="text-right"
                            value={pt.ground_elev_m}
                            onChange={(e) => {
                              const next = [...profile.points];
                              next[i] = { ...pt, ground_elev_m: Number(e.target.value) };
                              updateField('points', next);
                            }}
                          />
                        </td>
                        <td>
                          <input
                            type="number"
                            step="0.01"
                            className="text-right"
                            value={pt.pipe_elev_m ?? ''}
                            placeholder="—"
                            onChange={(e) => {
                              const next = [...profile.points];
                              const v = e.target.value === '' ? null : Number(e.target.value);
                              next[i] = { ...pt, pipe_elev_m: v };
                              updateField('points', next);
                            }}
                          />
                        </td>
                        <td style={{ color: 'var(--muted)' }}>{pt.source_file || '—'}</td>
                        <td className="text-right">
                          <button
                            type="button"
                            className="icon-btn danger"
                            disabled={(profile.points?.length || 0) <= 2}
                            title="Noktayı sil"
                            aria-label="Noktayı sil"
                            onClick={() => updateField('points', profile.points.filter((_, idx) => idx !== i))}
                          >
                            <Trash2 size={14} />
                          </button>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <div className="inline-add">
                <input
                  type="number"
                  placeholder="KP (m)"
                  value={newPoint.kp_m}
                  onChange={(e) => setNewPoint({ ...newPoint, kp_m: Number(e.target.value) })}
                />
                <input
                  type="number"
                  step="0.01"
                  placeholder="Zemin Kotu (m)"
                  value={newPoint.ground_elev_m}
                  onChange={(e) => setNewPoint({ ...newPoint, ground_elev_m: Number(e.target.value) })}
                />
                <input
                  type="number"
                  step="0.01"
                  placeholder="Boru Kotu (ops.)"
                  value={newPoint.pipe_elev_m}
                  onChange={(e) => setNewPoint({ ...newPoint, pipe_elev_m: e.target.value })}
                />
                <button
                  type="button"
                  className="btn btn-outline"
                  onClick={() => {
                    const pt = {
                      kp_m: Number(newPoint.kp_m),
                      ground_elev_m: Number(newPoint.ground_elev_m),
                      pipe_elev_m: newPoint.pipe_elev_m === '' ? null : Number(newPoint.pipe_elev_m),
                      source_file: 'manuel_giris',
                      confidence: 1.0,
                    };
                    const next = [...(profile.points || []), pt].sort((a, b) => a.kp_m - b.kp_m);
                    updateField('points', next);
                  }}
                >
                  <Plus size={14} /> Nokta Ekle
                </button>
              </div>
            </>
          )}

          {activeTab === 'feat' && (
            <>
              <div className="table-scroll-fixed">
                <table className="data-table">
                  <thead>
                    <tr>
                      <th>KP Aralığı</th>
                      <th>Geçiş / İstasyon Tipi</th>
                      <th>Açıklama</th>
                      <th>Başlık Yasağı</th>
                      <th>Zorunlu Böl</th>
                      <th style={{ width: 50 }}></th>
                    </tr>
                  </thead>
                  <tbody>
                    {filteredFeatures.length === 0 && (
                      <tr>
                        <td colSpan={6} style={{ color: 'var(--muted)', textAlign: 'center', padding: 16 }}>
                          Kayıtlı özel geçiş veya istasyon bulunmuyor.
                        </td>
                      </tr>
                    )}
                    {filteredFeatures.map(({ item: f, idx: i }) => (
                      <tr key={i}>
                        <td className="num">{formatKp(f.kp_start_m)} – {formatKp(f.kp_end_m)}</td>
                        <td>{FEATURE_LABELS[f.feature_type] || f.feature_type}</td>
                        <td>{f.name}</td>
                        <td>
                          <input
                            type="checkbox"
                            checked={f.forbid_header}
                            onChange={(e) => {
                              const next = [...profile.features];
                              next[i] = { ...f, forbid_header: e.target.checked };
                              updateField('features', next);
                            }}
                          />
                        </td>
                        <td>
                          <input
                            type="checkbox"
                            checked={f.force_split}
                            onChange={(e) => {
                              const next = [...profile.features];
                              next[i] = { ...f, force_split: e.target.checked };
                              updateField('features', next);
                            }}
                          />
                        </td>
                        <td className="text-right">
                          <button
                            type="button"
                            className="icon-btn danger"
                            aria-label="Özel noktayı sil"
                            onClick={() => updateField('features', profile.features.filter((_, idx) => idx !== i))}
                          >
                            <Trash2 size={14} />
                          </button>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <div className="inline-add">
                <input
                  type="number"
                  placeholder="Başlangıç KP (m)"
                  value={newFeat.kp_start_m}
                  onChange={(e) => setNewFeat({ ...newFeat, kp_start_m: Number(e.target.value) })}
                />
                <input
                  type="number"
                  placeholder="Bitiş KP (m)"
                  value={newFeat.kp_end_m}
                  onChange={(e) => setNewFeat({ ...newFeat, kp_end_m: Number(e.target.value) })}
                />
                <select
                  value={newFeat.feature_type}
                  onChange={(e) => setNewFeat({ ...newFeat, feature_type: e.target.value })}
                >
                  {Object.entries(FEATURE_LABELS).map(([k, label]) => (
                    <option key={k} value={k}>
                      {label}
                    </option>
                  ))}
                </select>
                <input
                  type="text"
                  placeholder="Geçiş / istasyon adı"
                  value={newFeat.name}
                  onChange={(e) => setNewFeat({ ...newFeat, name: e.target.value })}
                />
                <button
                  type="button"
                  className="btn btn-outline"
                  onClick={() => updateField('features', [...(profile.features || []), newFeat])}
                >
                  <Plus size={14} /> Geçiş Ekle
                </button>
              </div>
            </>
          )}

          {activeTab === 'cls' && (
            <>
              <div className="table-scroll-fixed">
                <table className="data-table">
                  <thead>
                    <tr>
                      <th>KP Aralığı</th>
                      <th className="num text-right">Başlangıç KP (m)</th>
                      <th className="num text-right">Bitiş KP (m)</th>
                      <th>İnşaat Sınıfı</th>
                      <th style={{ width: 50 }}></th>
                    </tr>
                  </thead>
                  <tbody>
                    {(profile.class_zones || []).length === 0 && (
                      <tr>
                        <td colSpan={5} style={{ color: 'var(--muted)', textAlign: 'center', padding: 16 }}>
                          Bölgesel sınıf tanımı yok; tüm hat varsayılan Class {profile.default_location_class} ile değerlendirilir.
                        </td>
                      </tr>
                    )}
                    {(profile.class_zones || []).map((z, i) => (
                      <tr key={i}>
                        <td className="num">{formatKp(z.start_kp_m)} – {formatKp(z.end_kp_m)}</td>
                        <td>
                          <input
                            type="number"
                            className="text-right"
                            value={z.start_kp_m}
                            onChange={(e) => {
                              const next = [...profile.class_zones];
                              next[i] = { ...z, start_kp_m: Number(e.target.value) };
                              updateField('class_zones', next);
                            }}
                          />
                        </td>
                        <td>
                          <input
                            type="number"
                            className="text-right"
                            value={z.end_kp_m}
                            onChange={(e) => {
                              const next = [...profile.class_zones];
                              next[i] = { ...z, end_kp_m: Number(e.target.value) };
                              updateField('class_zones', next);
                            }}
                          />
                        </td>
                        <td>
                          <select
                            value={z.location_class}
                            onChange={(e) => {
                              const next = [...profile.class_zones];
                              next[i] = { ...z, location_class: Number(e.target.value) };
                              updateField('class_zones', next);
                            }}
                          >
                            <option value={1}>Class 1 (1.25×Pd)</option>
                            <option value={2}>Class 2 (1.25×Pd)</option>
                            <option value={3}>Class 3 (1.50×Pd)</option>
                            <option value={4}>Class 4 (1.50×Pd)</option>
                          </select>
                        </td>
                        <td className="text-right">
                          <button
                            type="button"
                            className="icon-btn danger"
                            aria-label="Sınıf bölgesini sil"
                            onClick={() => updateField('class_zones', profile.class_zones.filter((_, idx) => idx !== i))}
                          >
                            <Trash2 size={14} />
                          </button>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <div className="inline-add">
                <input
                  type="number"
                  placeholder="Başlangıç KP (m)"
                  value={newClass.start_kp_m}
                  onChange={(e) => setNewClass({ ...newClass, start_kp_m: Number(e.target.value) })}
                />
                <input
                  type="number"
                  placeholder="Bitiş KP (m)"
                  value={newClass.end_kp_m}
                  onChange={(e) => setNewClass({ ...newClass, end_kp_m: Number(e.target.value) })}
                />
                <select
                  value={newClass.location_class}
                  onChange={(e) => setNewClass({ ...newClass, location_class: Number(e.target.value) })}
                >
                  <option value={1}>Class 1</option>
                  <option value={2}>Class 2</option>
                  <option value={3}>Class 3</option>
                  <option value={4}>Class 4</option>
                </select>
                <button
                  type="button"
                  className="btn btn-outline"
                  onClick={() => updateField('class_zones', [...(profile.class_zones || []), newClass])}
                >
                  <Plus size={14} /> Bölge Ekle
                </button>
              </div>
            </>
          )}

          {activeTab === 'ws' && (
            <>
              <div className="table-scroll-fixed">
                <table className="data-table">
                  <thead>
                    <tr>
                      <th>KP</th>
                      <th className="num text-right">KP (m)</th>
                      <th>Su Kaynağı / Deşarj Noktası</th>
                      <th>Kullanım Amacı</th>
                      <th>Yol Erişimi</th>
                      <th style={{ width: 50 }}></th>
                    </tr>
                  </thead>
                  <tbody>
                    {(profile.water_sources || []).length === 0 && (
                      <tr>
                        <td colSpan={6} style={{ color: 'var(--muted)', textAlign: 'center', padding: 16 }}>
                          Tanımlı su alma veya deşarj noktası bulunmuyor.
                        </td>
                      </tr>
                    )}
                    {(profile.water_sources || []).map((ws, i) => (
                      <tr key={i}>
                        <td className="num">{formatKp(ws.kp_m)}</td>
                        <td className="num text-right">{ws.kp_m}</td>
                        <td>{ws.name}</td>
                        <td>
                          {ws.purpose === 'supply'
                            ? 'Dolum'
                            : ws.purpose === 'discharge'
                            ? 'Deşarj'
                            : 'Dolum + Deşarj'}
                        </td>
                        <td>{ws.has_road_access ? 'Var' : 'Sınırlı'}</td>
                        <td className="text-right">
                          <button
                            type="button"
                            className="icon-btn danger"
                            aria-label="Su kaynağını sil"
                            onClick={() => updateField('water_sources', profile.water_sources.filter((_, idx) => idx !== i))}
                          >
                            <Trash2 size={14} />
                          </button>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <div className="inline-add">
                <input
                  type="number"
                  placeholder="KP (m)"
                  value={newWs.kp_m}
                  onChange={(e) => setNewWs({ ...newWs, kp_m: Number(e.target.value) })}
                />
                <input
                  type="text"
                  placeholder="Kaynak / deşarj noktası adı"
                  value={newWs.name}
                  onChange={(e) => setNewWs({ ...newWs, name: e.target.value })}
                />
                <select
                  value={newWs.purpose}
                  onChange={(e) => setNewWs({ ...newWs, purpose: e.target.value })}
                >
                  <option value="both">Dolum + Deşarj</option>
                  <option value="supply">Yalnızca Dolum</option>
                  <option value="discharge">Yalnızca Deşarj</option>
                </select>
                <button
                  type="button"
                  className="btn btn-outline"
                  onClick={() => updateField('water_sources', [...(profile.water_sources || []), newWs])}
                >
                  <Plus size={14} /> Kaynak Ekle
                </button>
              </div>
            </>
          )}

          {activeTab === 'sheets' && (
            <div className="table-scroll-fixed">
              <table className="data-table">
                <thead>
                  <tr>
                    <th>Dosya</th>
                    <th>Okuma Modu</th>
                    <th>KP Aralığı</th>
                    <th className="num text-right">Nokta</th>
                    <th className="num text-right">WT Seg.</th>
                    <th className="num text-right">Özel Nokta</th>
                    <th className="num text-right">Güven</th>
                  </tr>
                </thead>
                <tbody>
                  {sheets.map((s, i) => (
                    <tr key={i} className={s.confidence < 0.75 ? 'low-conf-row' : undefined}>
                      <td>{s.filename}</td>
                      <td>{s.parser_mode}</td>
                      <td className="num">{s.min_kp_m !== null ? `${formatKp(s.min_kp_m)} – ${formatKp(s.max_kp_m)}` : '—'}</td>
                      <td className="num text-right">{s.point_count}</td>
                      <td className="num text-right">{s.wt_segment_count}</td>
                      <td className="num text-right">{s.feature_count}</td>
                      <td className="num text-right">
                        %{(s.confidence * 100).toFixed(0)}
                        {s.confidence < 0.75 && (
                          <span className="badge warn" style={{ marginLeft: 6 }}>Düşük</span>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}

          {activeTab === 'p3d' && preview3dNode}
        </div>
      </div>

      <div className="action-bar">
        {needsWtChoice && (
          <span className="muted" style={{ fontSize: '0.82rem' }}>
            Devam etmek için yukarıda çoklu et kalınlığı stratejisini seçin.
          </span>
        )}
        <button
          type="button"
          className="btn btn-primary btn-lg"
          onClick={onOptimize}
          disabled={busy || !hydraulicWindow.valid || needsWtChoice}
        >
          {busy ? 'Bölümler Hesaplanıyor...' : 'Bölümleri Hesapla'}
        </button>
      </div>
    </div>
  );
}
