import React, { useState } from 'react';
import { AlertTriangle, Plus, Trash2 } from 'lucide-react';
import { FEATURE_LABELS, formatKp } from '../utils/formatters.js';

export default function ValidationPanel({
  profile,
  policy,
  distinctWts,
  onProfileChange,
  onPolicyChange,
  onOptimize,
  busy,
}) {
  const [newWt, setNewWt] = useState({ start_kp_m: 0, end_kp_m: 1000, wall_thickness_mm: 8.0 });
  const [newWs, setNewWs] = useState({ kp_m: 0, name: 'Su Kaynağı', has_road_access: true });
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
  const [showAllPoints, setShowAllPoints] = useState(false);

  const updateField = (key, val) => {
    onProfileChange({ ...profile, [key]: val });
  };

  const updatePolicy = (key, val) => {
    onPolicyChange({ ...policy, [key]: val });
  };

  const hasMultiWt = distinctWts.length > 1;

  return (
    <div className="stack">
      {/* Multi-WT explicit decision prompt */}
      {hasMultiWt && (
        <div className="alert-card warning">
          <div className="alert-head">
            <AlertTriangle size={20} />
            <strong>Farklı Et Kalınlıkları Tespit Edildi: {distinctWts.map((w) => `${w} mm`).join(' / ')}</strong>
          </div>
          <p>
            Hatta birden fazla boru et kalınlığı bulunmaktadır. Farklı et kalınlığına sahip segmentler
            <strong> ayrı test bölümü (section)</strong> olarak mı test edilsin, yoksa birleşik test edilip
            <strong> muhafazakâr olarak tüm bölümün en düşük kotu × en ince et kalınlığı</strong> üzerinden mi hesaplansın?
          </p>
          <div className="radio-row">
            <label className={`radio-pill ${!policy.split_on_wt_change ? 'selected' : ''}`}>
              <input
                type="radio"
                name="wt_strategy"
                checked={!policy.split_on_wt_change}
                onChange={() => updatePolicy('split_on_wt_change', false)}
              />
              <span>Birleşik Test (Muhafazakâr: En Düşük Kot × En İnce Et Kalınlığı)</span>
            </label>
            <label className={`radio-pill ${policy.split_on_wt_change ? 'selected' : ''}`}>
              <input
                type="radio"
                name="wt_strategy"
                checked={policy.split_on_wt_change}
                onChange={() => updatePolicy('split_on_wt_change', true)}
              />
              <span>Et Kalınlığı Değişiminde Ayrı Section Olarak Böl</span>
            </label>
          </div>
        </div>
      )}

      {/* Warnings from parser */}
      {profile.warnings?.length > 0 && (
        <div className="alert-card info">
          <strong>Pafta Okuma ve Doğrulama Notları</strong>
          <ul>
            {profile.warnings.map((w, i) => (
              <li key={i}>{w}</li>
            ))}
          </ul>
        </div>
      )}

      <div className="grid-2">
        {/* Pipe & Design Parameters */}
        <div className="card">
          <h3>Boru Hattı ve Dizayn Parametreleri</h3>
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
              <span>Malzeme Kalitesi</span>
              <input
                type="text"
                value={profile.material_grade}
                onChange={(e) => updateField('material_grade', e.target.value)}
              />
            </label>
            <label>
              <span>Dizayn Basıncı P_d (bar)</span>
              <input
                type="number"
                step="0.5"
                value={profile.design_pressure_bar}
                onChange={(e) => updateField('design_pressure_bar', Number(e.target.value))}
              />
            </label>
            <label>
              <span>Varsayılan İnşaat Sınıfı (Class)</span>
              <select
                value={profile.default_location_class}
                onChange={(e) => updateField('default_location_class', Number(e.target.value))}
              >
                <option value={1}>Class 1 (min 1.25 × P_d)</option>
                <option value={2}>Class 2 (min 1.25 × P_d)</option>
                <option value={3}>Class 3 (min 1.50 × P_d)</option>
                <option value={4}>Class 4 (min 1.50 × P_d)</option>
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

        {/* NGTL 5007 Limits & Optimization Rules */}
        <div className="card">
          <h3>Şartname Kısıtları ve Güvenlik Payı</h3>
          <div className="form-grid">
            <label>
              <span>Maksimum Bölüm Uzunluğu (m)</span>
              <input
                type="number"
                step="500"
                value={policy.max_length_m}
                onChange={(e) => updatePolicy('max_length_m', Number(e.target.value))}
              />
            </label>
            <label>
              <span>Maksimum Bölüm Hacmi (m³)</span>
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
              <span>Ek Güvenlik Basınç Marjı (bar)</span>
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
              <span>Pig ve vana istasyonlarında otomatik bölünme yap</span>
            </label>
            <label className="toggle-item">
              <input
                type="checkbox"
                checked={policy.forbid_header_in_crossings}
                onChange={(e) => updatePolicy('forbid_header_in_crossings', e.target.checked)}
              />
              <span>Dere, karayolu, demiryolu ve HDD geçişlerinin içine test başlığı koyma</span>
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
              <span>Nokta bazlı yerel %SMYS kontrolü uygula (vadi basınçlarında lokal et kalınlığını esas al)</span>
            </label>
          </div>
        </div>
      </div>

      {/* Editable Tables: WT segments, Special features, Water sources */}
      <div className="grid-2">
        <div className="card">
          <h3>Et Kalınlığı (WT) Segmentleri</h3>
          <div className="table-scroll">
            <table className="data-table">
              <thead>
                <tr>
                  <th>Başlangıç KP (m)</th>
                  <th>Bitiş KP (m)</th>
                  <th>WT (mm)</th>
                  <th></th>
                </tr>
              </thead>
              <tbody>
                {(profile.wt_segments || []).map((seg, i) => (
                  <tr key={i}>
                    <td>
                      <input
                        type="number"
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
                        value={seg.wall_thickness_mm}
                        onChange={(e) => {
                          const next = [...profile.wt_segments];
                          next[i] = { ...seg, wall_thickness_mm: Number(e.target.value) };
                          updateField('wt_segments', next);
                        }}
                      />
                    </td>
                    <td>
                      <button
                        type="button"
                        className="icon-btn danger"
                        onClick={() => updateField('wt_segments', profile.wt_segments.filter((_, idx) => idx !== i))}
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
            <input type="number" placeholder="Baş. m" value={newWt.start_kp_m} onChange={(e) => setNewWt({ ...newWt, start_kp_m: Number(e.target.value) })} />
            <input type="number" placeholder="Bit. m" value={newWt.end_kp_m} onChange={(e) => setNewWt({ ...newWt, end_kp_m: Number(e.target.value) })} />
            <input type="number" step="0.1" placeholder="WT mm" value={newWt.wall_thickness_mm} onChange={(e) => setNewWt({ ...newWt, wall_thickness_mm: Number(e.target.value) })} />
            <button
              type="button"
              className="btn btn-outline"
              onClick={() => updateField('wt_segments', [...(profile.wt_segments || []), newWt])}
            >
              <Plus size={14} /> Ekle
            </button>
          </div>
        </div>

        <div className="card">
          <h3>Su Kaynağı ve Yol Erişimli Tercihli Başlık KP'leri</h3>
          <div className="table-scroll">
            <table className="data-table">
              <thead>
                <tr>
                  <th>KP (m)</th>
                  <th>Tanım</th>
                  <th>Yol Erişimi</th>
                  <th></th>
                </tr>
              </thead>
              <tbody>
                {(profile.water_sources || []).map((ws, i) => (
                  <tr key={i}>
                    <td>{formatKp(ws.kp_m)} ({ws.kp_m} m)</td>
                    <td>{ws.name}</td>
                    <td>{ws.has_road_access ? 'Var' : 'Sınırlı'}</td>
                    <td>
                      <button
                        type="button"
                        className="icon-btn danger"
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
            <input type="number" placeholder="KP (m)" value={newWs.kp_m} onChange={(e) => setNewWs({ ...newWs, kp_m: Number(e.target.value) })} />
            <input type="text" placeholder="Su kaynağı adı" value={newWs.name} onChange={(e) => setNewWs({ ...newWs, name: e.target.value })} />
            <button
              type="button"
              className="btn btn-outline"
              onClick={() => updateField('water_sources', [...(profile.water_sources || []), newWs])}
            >
              <Plus size={14} /> Ekle
            </button>
          </div>
        </div>
      </div>

      {/* Special Features */}
      <div className="card">
        <h3>Özel Noktalar (İstasyonlar, Dere, Karayolu, Demiryolu, HDD Geçişleri)</h3>
        <div className="table-scroll">
          <table className="data-table">
            <thead>
              <tr>
                <th>KP Aralığı</th>
                <th>Tip</th>
                <th>Adı</th>
                <th>Başlık Yasağı</th>
                <th>Zorunlu Böl</th>
                <th></th>
              </tr>
            </thead>
            <tbody>
              {(profile.features || []).map((f, i) => (
                <tr key={i}>
                  <td>{formatKp(f.kp_start_m)} – {formatKp(f.kp_end_m)}</td>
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
                  <td>
                    <button
                      type="button"
                      className="icon-btn danger"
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
          <input type="number" placeholder="Baş. KP (m)" value={newFeat.kp_start_m} onChange={(e) => setNewFeat({ ...newFeat, kp_start_m: Number(e.target.value) })} />
          <input type="number" placeholder="Bit. KP (m)" value={newFeat.kp_end_m} onChange={(e) => setNewFeat({ ...newFeat, kp_end_m: Number(e.target.value) })} />
          <select value={newFeat.feature_type} onChange={(e) => setNewFeat({ ...newFeat, feature_type: e.target.value })}>
            {Object.entries(FEATURE_LABELS).map(([k, label]) => (
              <option key={k} value={k}>{label}</option>
            ))}
          </select>
          <input type="text" placeholder="Açıklama" value={newFeat.name} onChange={(e) => setNewFeat({ ...newFeat, name: e.target.value })} />
          <button
            type="button"
            className="btn btn-outline"
            onClick={() => updateField('features', [...(profile.features || []), newFeat])}
          >
            <Plus size={14} /> Ekle
          </button>
        </div>
      </div>

      <div className="grid-2">
        {/* Location Class Zones */}
        <div className="card">
          <h3>İnşaat Sınıfı (Class 1–4) Sınırları</h3>
          <div className="table-scroll">
            <table className="data-table">
              <thead>
                <tr>
                  <th>Başlangıç KP (m)</th>
                  <th>Bitiş KP (m)</th>
                  <th>Class</th>
                  <th></th>
                </tr>
              </thead>
              <tbody>
                {(profile.class_zones || []).map((z, i) => (
                  <tr key={i}>
                    <td>
                      <input
                        type="number"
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
                        <option value={1}>Class 1</option>
                        <option value={2}>Class 2</option>
                        <option value={3}>Class 3</option>
                        <option value={4}>Class 4</option>
                      </select>
                    </td>
                    <td>
                      <button
                        type="button"
                        className="icon-btn danger"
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
            <input type="number" placeholder="Baş. m" value={newClass.start_kp_m} onChange={(e) => setNewClass({ ...newClass, start_kp_m: Number(e.target.value) })} />
            <input type="number" placeholder="Bit. m" value={newClass.end_kp_m} onChange={(e) => setNewClass({ ...newClass, end_kp_m: Number(e.target.value) })} />
            <select value={newClass.location_class} onChange={(e) => setNewClass({ ...newClass, location_class: Number(e.target.value) })}>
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
              <Plus size={14} /> Ekle
            </button>
          </div>
        </div>

        {/* KP-Elevation Preview & Edit */}
        <div className="card">
          <div className="card-header">
            <h3>Okunan KP–Kot Profili ({profile.points?.length || 0} nokta)</h3>
            {(profile.points?.length || 0) > 12 && (
              <button type="button" className="btn btn-outline" onClick={() => setShowAllPoints((v) => !v)}>
                {showAllPoints ? 'İlk 12 Noktayı Göster' : 'Tüm Noktaları Göster'}
              </button>
            )}
          </div>
          <div className="table-scroll" style={{ maxHeight: 260 }}>
            <table className="data-table">
              <thead>
                <tr>
                  <th>KP</th>
                  <th>KP (m)</th>
                  <th>Zemin Kotu (m)</th>
                  <th>Boru Kotu (m)</th>
                  <th></th>
                </tr>
              </thead>
              <tbody>
                {(showAllPoints ? profile.points : (profile.points || []).slice(0, 12)).map((pt, i) => (
                  <tr key={i}>
                    <td>{formatKp(pt.kp_m)}</td>
                    <td>
                      <input
                        type="number"
                        value={pt.kp_m}
                        onChange={(e) => {
                          const next = [...profile.points];
                          next[i] = { ...pt, kp_m: Number(e.target.value) };
                          updateField('points', next);
                        }}
                      />
                    </td>
                    <td>
                      <input
                        type="number"
                        step="0.01"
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
                        value={pt.pipe_elev_m ?? ''}
                        placeholder="-"
                        onChange={(e) => {
                          const next = [...profile.points];
                          const v = e.target.value === '' ? null : Number(e.target.value);
                          next[i] = { ...pt, pipe_elev_m: v };
                          updateField('points', next);
                        }}
                      />
                    </td>
                    <td>
                      <button
                        type="button"
                        className="icon-btn danger"
                        disabled={(profile.points?.length || 0) <= 2}
                        title="Noktayı Sil"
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
              <Plus size={14} /> Ekle
            </button>
          </div>
        </div>
      </div>

      <div className="action-bar">
        <button type="button" className="btn btn-primary btn-lg" onClick={onOptimize} disabled={busy}>
          {busy ? 'Bölümler Hesaplanıyor...' : 'Onayla ve Test Bölümlerini Otomatik Oluştur'}
        </button>
      </div>
    </div>
  );
}
