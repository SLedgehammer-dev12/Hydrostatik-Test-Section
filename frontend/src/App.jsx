import React, { useEffect, useState } from 'react';
import { Upload, CheckCircle2, AlertCircle, Sliders, Activity, Download, RefreshCw } from 'lucide-react';
import ValidationPanel from './components/ValidationPanel.jsx';
import InteractiveProfileChart from './components/InteractiveProfileChart.jsx';
import Pipeline3DViewer from './components/Pipeline3DViewer.jsx';
import ExportPanel from './components/ExportPanel.jsx';
import UpdateModal from './components/UpdateModal.jsx';
import { formatKp, fmtNum } from './utils/formatters.js';

const DEFAULT_POLICY = {
  max_length_m: 20000,
  max_volume_m3: 12500,
  smys_limit_pct: 100,
  pressure_margin_bar: 0,
  water_temp_c: 15,
  split_on_wt_change: false,
  split_on_class_change: false,
  split_at_stations: true,
  forbid_header_in_crossings: true,
  crossing_buffer_m: 25,
  isolate_crossings_as_pretest: false,
  locked_split_kps: [],
  water_source_preference_weight: 1.0,
  local_smys_check: false,
  penalize_steep_headers: true,
};

function formatNetworkError(err, fallback) {
  const msg = err?.message || '';
  if (msg.includes('Failed to fetch') || msg.includes('NetworkError') || msg.includes('Load failed')) {
    return "Yerel sunucuya (127.0.0.1:8090) bağlanılamadı. Lütfen HydroSection.app veya 'python3 run_app.py' ile sunucunun çalıştığından emin olun.";
  }
  return msg || fallback;
}

export default function App() {
  const [step, setStep] = useState(1);
  const [health, setHealth] = useState(null);
  const [projectName, setProjectName] = useState('Yeni Boru Hattı Projesi');
  const [files, setFiles] = useState([]);
  const [sheets, setSheets] = useState([]);
  const [profile, setProfile] = useState(null);
  const [distinctWts, setDistinctWts] = useState([]);
  const [policy, setPolicy] = useState(DEFAULT_POLICY);
  const [plan, setPlan] = useState(null);
  const [lockedSplits, setLockedSplits] = useState([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [updateModalOpen, setUpdateModalOpen] = useState(false);
  const [selectedSectionNo, setSelectedSectionNo] = useState('all');
  const [hoveredKp, setHoveredKp] = useState(null);

  useEffect(() => {
    fetch('/api/health')
      .then((r) => r.json())
      .then(setHealth)
      .catch(() => {});
  }, []);

  const handleUploadAndParse = async () => {
    if (files.length === 0) {
      setError('Lütfen en az bir DWG, DXF, PDF, görsel veya Excel/CSV dosyası seçin.');
      return;
    }
    setBusy(true);
    setError('');
    try {
      const form = new FormData();
      form.append('project_name', projectName);
      files.forEach((f) => form.append('files', f));
      const resp = await fetch('/api/parse', { method: 'POST', body: form });
      const data = await resp.json();
      if (!resp.ok) throw new Error(data.detail || 'Pafta okunamadı.');
      setProfile(data.profile);
      setSheets(data.sheets || []);
      setDistinctWts(data.distinct_wall_thicknesses || []);
      setLockedSplits([]);
      setPlan(null);
      setStep(2);
    } catch (err) {
      setError(formatNetworkError(err, 'Pafta okunamadı.'));
    } finally {
      setBusy(false);
    }
  };

  const handleLoadDemo = async () => {
    setBusy(true);
    setError('');
    try {
      const resp = await fetch('/api/demo-profile', { method: 'POST' });
      const data = await resp.json();
      setProfile(data.profile);
      setSheets(data.sheets || []);
      setDistinctWts(data.distinct_wall_thicknesses || []);
      setLockedSplits([]);
      setPlan(null);
      setStep(2);
    } catch (err) {
      setError(formatNetworkError(err, 'Örnek profil yüklenemedi.'));
    } finally {
      setBusy(false);
    }
  };

  const runOptimize = async (customLocked = lockedSplits) => {
    if (!profile) return;
    setBusy(true);
    setError('');
    try {
      const nextPolicy = { ...policy, locked_split_kps: customLocked };
      const resp = await fetch('/api/optimize', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ profile, policy: nextPolicy }),
      });
      const data = await resp.json();
      if (!resp.ok) throw new Error(data.detail || 'Optimizasyon hatası.');
      setPlan(data);
      setStep(3);
    } catch (err) {
      setError(formatNetworkError(err, 'Optimizasyon hatası.'));
    } finally {
      setBusy(false);
    }
  };

  const evaluateSplits = async (splitKps) => {
    if (!profile) return;
    try {
      const resp = await fetch('/api/evaluate', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          profile,
          split_kps: splitKps,
          policy: { ...policy, locked_split_kps: lockedSplits },
        }),
      });
      const data = await resp.json();
      if (resp.ok) setPlan(data);
    } catch {
      // ignore transient drag errors
    }
  };

  const handleDragSplit = (idx, newKp, commit) => {
    if (!plan) return;
    const prevKp = plan.split_kps[idx];
    const minBound = plan.split_kps[idx - 1] + 50;
    const maxBound = plan.split_kps[idx + 1] - 50;
    const clamped = Math.max(minBound, Math.min(maxBound, newKp));
    const nextSplits = [...plan.split_kps];
    nextSplits[idx] = clamped;

    // Update locked split KP if it was locked
    if (lockedSplits.some((lk) => Math.abs(lk - prevKp) < 2)) {
      setLockedSplits((prev) => prev.map((lk) => (Math.abs(lk - prevKp) < 2 ? clamped : lk)));
    }

    setPlan({ ...plan, split_kps: nextSplits });
    if (commit) {
      evaluateSplits(nextSplits);
    }
  };

  const handleToggleLock = (kp) => {
    setLockedSplits((prev) => {
      const exists = prev.some((lk) => Math.abs(lk - kp) < 2);
      if (exists) return prev.filter((lk) => Math.abs(lk - kp) >= 2);
      return [...prev, kp].sort((a, b) => a - b);
    });
  };

  const handleAddSplit = (kp) => {
    if (!plan) return;
    const exists = plan.split_kps.some((s) => Math.abs(s - kp) < 2);
    const nextSplits = exists
      ? plan.split_kps
      : [...plan.split_kps, kp].sort((a, b) => a - b);
    setLockedSplits((prev) =>
      prev.some((lk) => Math.abs(lk - kp) < 2) ? prev : [...prev, kp].sort((a, b) => a - b)
    );
    evaluateSplits(nextSplits);
  };

  const handleAddSectionRange = (startKp, endKp) => {
    if (!plan || !profile) return;
    const minKp = profile.points?.[0]?.kp_m ?? plan.split_kps[0];
    const maxKp = profile.points?.[profile.points.length - 1]?.kp_m ?? plan.split_kps[plan.split_kps.length - 1];
    const toInsert = [startKp, endKp].filter(
      (kp) => kp > minKp + 1 && kp < maxKp - 1
    );
    if (toInsert.length === 0) {
      evaluateSplits(plan.split_kps);
      return;
    }
    const nextSplits = [...plan.split_kps];
    const nextLocked = [...lockedSplits];
    toInsert.forEach((kp) => {
      if (!nextSplits.some((s) => Math.abs(s - kp) < 2)) nextSplits.push(kp);
      if (!nextLocked.some((lk) => Math.abs(lk - kp) < 2)) nextLocked.push(kp);
    });
    nextSplits.sort((a, b) => a - b);
    nextLocked.sort((a, b) => a - b);
    setLockedSplits(nextLocked);
    evaluateSplits(nextSplits);
  };

  const handleCreateManualProfile = () => {
    const starter = {
      project_name: projectName || 'Manuel Boru Hattı Projesi',
      od_mm: 406.4,
      default_wall_thickness_mm: 6.4,
      smys_mpa: 415.0,
      material_grade: 'API 5L PSL2 X60',
      design_pressure_bar: 75.0,
      default_location_class: 1,
      points: [
        { kp_m: 0, ground_elev_m: 100.0, pipe_elev_m: 98.5, source_file: 'manuel_giris', confidence: 1.0 },
        { kp_m: 2500, ground_elev_m: 135.0, pipe_elev_m: 133.5, source_file: 'manuel_giris', confidence: 1.0 },
        { kp_m: 5000, ground_elev_m: 110.0, pipe_elev_m: 108.5, source_file: 'manuel_giris', confidence: 1.0 },
      ],
      wt_segments: [
        { start_kp_m: 0, end_kp_m: 5000, wall_thickness_mm: 6.4, confidence: 1.0 },
      ],
      class_zones: [],
      features: [],
      water_sources: [],
      source_files: ['manuel_giris'],
      warnings: [],
      confidence: 1.0,
    };
    setProfile(starter);
    setSheets([]);
    setDistinctWts([6.4]);
    setLockedSplits([]);
    setPlan(null);
    setError('');
    setStep(2);
  };

  const handleRemoveSplit = (kp) => {
    if (!plan) return;
    const nextSplits = plan.split_kps.filter((s) => Math.abs(s - kp) >= 2);
    setLockedSplits((prev) => prev.filter((lk) => Math.abs(lk - kp) >= 2));
    evaluateSplits(nextSplits);
  };

  return (
    <div className="app-shell">
      <header className="topbar">
        <div className="brand-lockup">
          <img src="/favicon.svg" alt="HydroSection Logo" className="brand-logo" />
          <div>
            <h1>HydroSection</h1>
            <p className="subtitle">4-NGTL 0-GN-P-002-5007 R4 Offline Plan–Profil Okuyucu, 3D Görünüm &amp; Bölüm Optimizasyonu</p>
          </div>
        </div>
        <div className="status-badges">
          <span className="badge ok">Yerel / Offline</span>
          <span className="badge">v{health?.version || '1.1.0'}</span>
          {health?.dwg2dxf && <span className="badge">DWG Hazır</span>}
          {health?.ocr_engine && health.ocr_engine !== 'none' && <span className="badge">OCR: {health.ocr_engine}</span>}
          <button
            type="button"
            className="btn-topbar"
            onClick={() => setUpdateModalOpen(true)}
          >
            <RefreshCw size={13} />
            Güncelleme Kontrol Et
          </button>
        </div>
      </header>

      <nav className="stepper">
        {[
          { id: 1, label: '1. Pafta Yükle', icon: Upload },
          { id: 2, label: '2. Doğrula & Kurallar', icon: Sliders, disabled: !profile },
          { id: 3, label: '3. Profil & Bölümler', icon: Activity, disabled: !plan },
          { id: 4, label: '4. Dışa Aktar', icon: Download, disabled: !plan },
        ].map((s) => {
          const Icon = s.icon;
          return (
            <button
              key={s.id}
              type="button"
              disabled={s.disabled}
              className={`step-btn ${step === s.id ? 'active' : ''}`}
              onClick={() => setStep(s.id)}
            >
              <Icon size={16} />
              <span>{s.label}</span>
            </button>
          );
        })}
      </nav>

      {error && (
        <div className="alert-card danger">
          <AlertCircle size={18} />
          <span>{error}</span>
        </div>
      )}

      {step === 1 && (
        <div className="card">
          <h3>Plan–Profil Paftalarını Yükleyin (Çoklu Dosya)</h3>
          <p className="muted">
            Birden fazla <code>.DWG</code>, <code>.DXF</code>, <code>.PDF</code> (vektörel veya taranmış), görsel (<code>.PNG/.JPG</code>), <code>.XLSX/.CSV</code> veya Google Earth (<code>.KML/.KMZ</code>) dosyasını seçin. Program tüm paftaları KP sırasına göre otomatik birleştirir.
          </p>

          <div className="form-grid" style={{ maxWidth: 460, marginBottom: 16 }}>
            <label>
              <span>Proje Adı</span>
              <input type="text" value={projectName} onChange={(e) => setProjectName(e.target.value)} />
            </label>
          </div>

          <label className="dropzone">
            <Upload size={32} />
            <strong>Dosyaları seçmek için tıklayın</strong>
            <span>Desteklenenler: .dwg, .dxf, .pdf, .png, .jpg, .tiff, .xlsx, .xls, .csv, .kml, .kmz</span>
            <input
              type="file"
              multiple
              accept=".dwg,.dxf,.pdf,.png,.jpg,.jpeg,.tif,.tiff,.bmp,.webp,.xlsx,.xls,.csv,.kml,.kmz"
              onChange={(e) => setFiles(Array.from(e.target.files || []))}
            />
          </label>

          {files.length > 0 && (
            <div className="file-list">
              <strong>Seçilen Dosyalar ({files.length}):</strong>
              <ul>
                {files.map((f, i) => (
                  <li key={i}>{f.name} ({(f.size / 1024).toFixed(1)} KB)</li>
                ))}
              </ul>
            </div>
          )}

          <div className="action-bar">
            <button type="button" className="btn btn-outline" onClick={handleCreateManualProfile} disabled={busy}>
              Sıfırdan Manuel Profil Oluştur
            </button>
            <button type="button" className="btn btn-outline" onClick={handleLoadDemo} disabled={busy}>
              Örnek Çoklu-WT Profili Yükle
            </button>
            <button type="button" className="btn btn-primary" onClick={handleUploadAndParse} disabled={busy || files.length === 0}>
              {busy ? 'Paftalar Okunuyor...' : 'Paftaları Oku ve Birleştir'}
            </button>
          </div>
        </div>
      )}

      {step === 2 && profile && (
        <div className="stack">
          {sheets.length > 0 && (
            <div className="card">
              <h3>Okunan Pafta Özeti (KP Sırasına Göre Birleştirildi)</h3>
              <table className="data-table">
                <thead>
                  <tr>
                    <th>Dosya</th>
                    <th>Tip / Mod</th>
                    <th>KP Aralığı</th>
                    <th>Nokta</th>
                    <th>WT Seg.</th>
                    <th>Özel Nokta</th>
                    <th>Güven</th>
                  </tr>
                </thead>
                <tbody>
                  {sheets.map((s, i) => (
                    <tr key={i}>
                      <td>{s.filename}</td>
                      <td>{s.parser_mode}</td>
                      <td>{s.min_kp_m !== null ? `${formatKp(s.min_kp_m)} – ${formatKp(s.max_kp_m)}` : '-'}</td>
                      <td>{s.point_count}</td>
                      <td>{s.wt_segment_count}</td>
                      <td>{s.feature_count}</td>
                      <td>%{(s.confidence * 100).toFixed(0)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}

          <Pipeline3DViewer profile={profile} mode="profile" />

          <ValidationPanel
            profile={profile}
            policy={policy}
            distinctWts={distinctWts}
            onProfileChange={setProfile}
            onPolicyChange={setPolicy}
            onOptimize={() => runOptimize(lockedSplits)}
            busy={busy}
          />
        </div>
      )}

      {step === 3 && plan && (
        <div className="stack">
          <div className="kpi-grid">
            <div className="kpi-card">
              <span>Bölüm Sayısı</span>
              <strong>{plan.section_count}</strong>
            </div>
            <div className="kpi-card">
              <span>Toplam Uzunluk</span>
              <strong>{fmtNum(plan.total_length_m / 1000, 2)} km</strong>
            </div>
            <div className="kpi-card">
              <span>Toplam / Net Su İhtiyacı</span>
              <strong>
                {fmtNum(plan.total_volume_m3, 1)} / {fmtNum(plan.net_water_demand_m3 || plan.total_volume_m3, 1)} m³
              </strong>
            </div>
            <div className={`kpi-card ${plan.feasible_all ? 'ok' : 'fail'}`}>
              <span>Şartname Uyumu</span>
              <strong>{plan.feasible_all ? 'TÜMÜ UYGUN' : 'SINIR AŞIMI VAR'}</strong>
            </div>
          </div>

          <Pipeline3DViewer
            profile={profile}
            plan={plan}
            lockedSplits={lockedSplits}
            mode="sections"
            selectedSectionNo={selectedSectionNo}
            onSelectSectionNo={setSelectedSectionNo}
            hoveredKp={hoveredKp}
            onHoverKp={setHoveredKp}
          />

          <InteractiveProfileChart
            profile={profile}
            plan={plan}
            lockedSplits={lockedSplits}
            onToggleLock={handleToggleLock}
            onDragSplit={handleDragSplit}
            onAddSplit={handleAddSplit}
            onAddSectionRange={handleAddSectionRange}
            onRemoveSplit={handleRemoveSplit}
            onReoptimizeRemaining={() => runOptimize(lockedSplits)}
            selectedSectionNo={selectedSectionNo}
            onSelectSectionNo={setSelectedSectionNo}
            hoveredKp={hoveredKp}
            onHoverKp={setHoveredKp}
            busy={busy}
          />

          <div className="card">
            <h3>Test Bölümleri Hesap Özeti (NGTL 5007)</h3>
            <div className="table-scroll">
              <table className="data-table">
                <thead>
                  <tr>
                    <th>Bölüm</th>
                    <th>KP Aralığı</th>
                    <th>Uzunluk (m)</th>
                    <th>Hacim (m³)</th>
                    <th>Kot Min / Max (m)</th>
                    <th>Pmin (bar)</th>
                    <th>Pmax (bar)</th>
                    <th>Pstart / Pend (bar)</th>
                    <th>Başlık 1.33× (bar)</th>
                    <th>Vp (m³/bar)</th>
                    <th>dP/dT (bar/°C)</th>
                    <th>Limit WT (mm)</th>
                    <th>%SMYS</th>
                    <th>Prob</th>
                    <th>Durum</th>
                  </tr>
                </thead>
                <tbody>
                  {plan.sections.map((s) => (
                    <tr
                      key={s.section_no}
                      style={selectedSectionNo !== 'all' && Number(selectedSectionNo) === s.section_no ? { background: '#eff6ff' } : undefined}
                      onClick={() => setSelectedSectionNo(selectedSectionNo === String(s.section_no) ? 'all' : String(s.section_no))}
                    >
                      <td><strong>{s.label}</strong></td>
                      <td>{s.start_kp_formatted} – {s.end_kp_formatted}</td>
                      <td>{fmtNum(s.length_m, 1)}</td>
                      <td>{fmtNum(s.volume_m3, 1)}</td>
                      <td>{fmtNum(s.min_elevation_m, 1)} / {fmtNum(s.max_elevation_m, 1)}</td>
                      <td>{fmtNum(s.p_min_bar, 2)}</td>
                      <td>{fmtNum(s.p_max_bar, 2)}</td>
                      <td>{fmtNum(s.p_start_bar, 2)} / {fmtNum(s.p_end_bar, 2)}</td>
                      <td>{fmtNum(s.header_rating_bar, 1)}</td>
                      <td>{fmtNum(s.vp_m3_per_bar, 3)}</td>
                      <td>{fmtNum(s.dp_dt_bar_per_c, 2)}</td>
                      <td>{fmtNum(s.limiting_wt_mm, 2)}</td>
                      <td>%{fmtNum(s.smys_utilization_pct, 1)}</td>
                      <td>{s.probes.length} adet</td>
                      <td>
                        {s.feasible ? (
                          <span className="pill pass"><CheckCircle2 size={14} /> UYGUN</span>
                        ) : (
                          <span className="pill fail" title={(s.infeasibility_causes || s.infeasible_reasons).join(' ')}>
                            <AlertCircle size={14} /> AŞIM
                          </span>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <div className="action-bar">
              <button type="button" className="btn btn-outline" onClick={() => setStep(2)}>
                Parametrelere Dön
              </button>
              <button type="button" className="btn btn-primary" onClick={() => setStep(4)}>
                Rapor ve Dışa Aktarım Adımına Geç
              </button>
            </div>
          </div>
        </div>
      )}

      {step === 4 && plan && (
        <div className="stack">
          <ExportPanel profile={profile} plan={plan} />
          <div className="action-bar">
            <button type="button" className="btn btn-outline" onClick={() => setStep(3)}>
              Etkileşimli Profile Dön
            </button>
          </div>
        </div>
      )}

      <UpdateModal
        open={updateModalOpen}
        onClose={() => setUpdateModalOpen(false)}
        currentVersion={health?.version || '1.1.0'}
      />
    </div>
  );
}
