import React, { useEffect, useMemo, useRef, useState } from 'react';
import {
  FileSpreadsheet,
  FileText,
  Layers,
  FileJson,
  BookOpenCheck,
  Globe,
  MapPin,
  Search,
  Download,
} from 'lucide-react';
import { extractApiError } from '../utils/formatters';

function trLower(s) {
  return String(s || '').toLocaleLowerCase('tr-TR');
}

export default function ExportPanel({ profile, plan }) {
  const [downloading, setDownloading] = useState('');
  const [error, setError] = useState('');
  const [reportMeta, setReportMeta] = useState({
    contractor_name: 'YÜKLENİCİ FİRMA',
    client_name: 'BOTAŞ / İDARE',
    document_title: 'HİDROSTATİK TEST VE KURUTMA PROSEDÜRÜ',
    revision: 'REV: 0',
    report_date: new Date().toLocaleDateString('tr-TR'),
  });

  const [locationsData, setLocationsData] = useState(null);
  const [selectedPlate, setSelectedPlate] = useState('06');
  const [selectedDistrict, setSelectedDistrict] = useState('');
  const [searchQuery, setSearchQuery] = useState('');
  const [crsConfig, setCrsConfig] = useState({
    crs_type: 'ITRF96_TM3',
    central_meridian: 33,
    utm_zone: 36,
    swap_xy: false,
    extrude_3d: false,
  });
  const [kmzPreview, setKmzPreview] = useState(null);
  const didAutoApplyRef = useRef(false);
  const sourceSig = useMemo(
    () => `${profile?.project_name || ''}::${(profile?.source_files || []).join('|')}`,
    [profile?.project_name, profile?.source_files]
  );

  useEffect(() => {
    didAutoApplyRef.current = false;
  }, [sourceSig]);

  useEffect(() => {
    let cancelled = false;
    fetch('/api/crs/turkey-locations')
      .then((r) => (r.ok ? r.json() : null))
      .then((data) => {
        if (!cancelled && data) setLocationsData(data);
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, []);

  useEffect(() => {
    if (!profile) return;
    const controller = new AbortController();
    fetch('/api/export/kmz-preview', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ profile, crs_config: crsConfig }),
      signal: controller.signal,
    })
      .then((r) => (r.ok ? r.json() : null))
      .then((data) => {
        if (data) setKmzPreview(data);
      })
      .catch(() => {});
    return () => {
      controller.abort();
    };
  }, [profile, crsConfig]);

  const provinces = locationsData?.provinces || [];
  const selectedProvince = useMemo(
    () => provinces.find((p) => p.plate === selectedPlate) || null,
    [provinces, selectedPlate]
  );

  const applyLocationSelection = (prov, districtName = '') => {
    if (!prov) return;
    const ov = districtName ? prov.district_overrides?.[districtName] : null;
    setSelectedPlate(prov.plate);
    setSelectedDistrict(districtName);
    setCrsConfig((prev) => ({
      ...prev,
      central_meridian: ov?.dom_3deg ?? prov.dom_3deg,
      utm_zone: ov?.utm_6deg ?? prov.utm_6deg,
    }));
  };

  useEffect(() => {
    if (didAutoApplyRef.current || !locationsData || !kmzPreview?.suggested_location) return;
    const sug = kmzPreview.suggested_location;
    const prov = provinces.find((p) => p.plate === sug.plate || p.name === sug.province);
    if (prov) {
      didAutoApplyRef.current = true;
      applyLocationSelection(prov, sug.district || '');
    }
  }, [locationsData, kmzPreview, provinces]);

  const searchResults = useMemo(() => {
    const q = trLower(searchQuery.trim());
    if (q.length < 2 || provinces.length === 0) return [];
    const hits = [];
    for (const prov of provinces) {
      if (trLower(prov.name).includes(q) || prov.plate === q) {
        hits.push({
          key: `${prov.plate}-prov`,
          prov,
          district: '',
          label: `${prov.plate} ${prov.name} (İl Geneli)`,
          dom: prov.dom_3deg,
          utm: prov.utm_6deg,
        });
      }
      for (const dist of prov.districts || []) {
        if (trLower(dist).includes(q)) {
          const ov = prov.district_overrides?.[dist];
          hits.push({
            key: `${prov.plate}-${dist}`,
            prov,
            district: dist,
            label: `${dist} / ${prov.name}`,
            dom: ov?.dom_3deg ?? prov.dom_3deg,
            utm: ov?.utm_6deg ?? prov.utm_6deg,
          });
        }
      }
      if (hits.length >= 18) break;
    }
    return hits.slice(0, 12);
  }, [searchQuery, provinces]);

  const isUtm6 = crsConfig.crs_type === 'WGS84_UTM6' || crsConfig.crs_type === 'ED50_UTM6';
  const kmzDisabled = !!downloading || (kmzPreview !== null && !kmzPreview.has_utm_coords);

  const triggerDownload = async (endpoint, filename, key, extraPayload = {}) => {
    setDownloading(key);
    setError('');
    try {
      const resp = await fetch(endpoint, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ profile, plan, ...extraPayload }),
      });
      if (!resp.ok) {
        const errBody = await resp.json().catch(() => null);
        throw new Error(extractApiError(errBody, `İndirme hatası (${resp.status})`));
      }
      const blob = await resp.blob();
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = filename;
      document.body.appendChild(a);
      a.click();
      a.remove();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch (err) {
      setError(err.message || 'Dışa aktarım sırasında hata oluştu.');
    } finally {
      setDownloading('');
    }
  };

  const exportItems = [
    {
      key: 'detailed_pdf',
      primary: true,
      icon: BookOpenCheck,
      title: 'Kurumsal NGTL 5007 Hesap ve Kesit Raporu',
      ext: '.PDF',
      desc: 'Kapak, özet tablo, her bölüm için formüllü SMYS/P-V hesap sayfası ve 2D basınç zarfı çizimleri',
      disabled: !!downloading,
      onClick: () =>
        triggerDownload(
          '/api/export/detailed-report',
          'hidrostatik_test_detayli_hesap_raporu.pdf',
          'detailed_pdf',
          { report_meta: reportMeta }
        ),
    },
    {
      key: 'pdf',
      primary: false,
      icon: FileText,
      title: 'A3 Plan–Profil Özet Test Paftası',
      ext: '.PDF',
      desc: 'Yatay A3 formatında kot profili, bölüm sınırları ve özet tablo paftası',
      disabled: !!downloading,
      onClick: () => triggerDownload('/api/export/pdf', 'hidrostatik_test_profil_paftasi.pdf', 'pdf'),
    },
    {
      key: 'xlsx',
      primary: false,
      icon: FileSpreadsheet,
      title: 'Mühendislik Hesap Çalışma Kitabı (7 Sekme)',
      ext: '.XLSX',
      desc: 'Formüllü bölüm özeti, NGTL 5.5 A-B tablosu, WT dağılımı, 10.4.3 problar ve birleşik profil',
      disabled: !!downloading,
      onClick: () => triggerDownload('/api/export/excel', 'hidrostatik_test_bolumleri.xlsx', 'xlsx'),
    },
    {
      key: 'dxf',
      primary: false,
      icon: Layers,
      title: 'Katmanlı AutoCAD Profil Çizimi',
      ext: '.DXF',
      desc: '10× düşey abartılı boru/zemin profili, test başlıkları, geçişler ve sıcaklık probları',
      disabled: !!downloading,
      onClick: () => triggerDownload('/api/export/dxf', 'hidrostatik_test_bolumleri.dxf', 'dxf'),
    },
    {
      key: 'kmz',
      primary: false,
      icon: Globe,
      title: 'Google Earth Güzergâh ve Test Planı',
      ext: '.KMZ',
      desc: '6 katmanlı KML/KMZ: test bölümleri, başlıklar, problar, geçişler, su kaynakları ve SOME kurpları',
      disabled: kmzDisabled,
      tooltip: kmzPreview && !kmzPreview.has_utm_coords ? kmzPreview.warning : undefined,
      onClick: () =>
        triggerDownload('/api/export/kmz', 'hidrostatik_test_guzergah.kmz', 'kmz', {
          crs_config: crsConfig,
        }),
    },
    {
      key: 'geojson',
      primary: false,
      icon: Globe,
      title: 'CBS GeoJSON Güzergâh Katmanları',
      ext: '.GEOJSON',
      desc: 'QGIS ve ArcGIS için WGS84 projeksiyonlu RFC 7946 güzergâh ve ekipman verisi',
      disabled: kmzDisabled,
      tooltip: kmzPreview && !kmzPreview.has_utm_coords ? kmzPreview.warning : undefined,
      onClick: () =>
        triggerDownload('/api/export/geojson', 'hidrostatik_test_guzergah.geojson', 'geojson', {
          crs_config: crsConfig,
        }),
    },
    {
      key: 'json',
      primary: false,
      icon: FileJson,
      title: 'HYDRO Test Oturum Paketi',
      ext: '.JSON',
      desc: 'Saha test takip yazılımına doğrudan aktarılabilir TestSession veri paketi',
      disabled: !!downloading,
      onClick: () => triggerDownload('/api/export/hydro-json', 'hydro_test_sessions.json', 'json'),
    },
  ];

  return (
    <div className="layout-export">
      {/* Left Column: Direct Engineering Export List */}
      <div className="card">
        <div className="card-header">
          <div>
            <h2>Rapor ve mühendislik çıktıları</h2>
            <p className="muted" style={{ marginBottom: 0 }}>
              Hesaplanan <span className="num">{plan.section_count}</span> test bölümü için çıktı dosyasını seçip indirin.
            </p>
          </div>
        </div>

        {error && (
          <div className="alert-card danger" style={{ marginBottom: 10 }}>
            <span>{error}</span>
          </div>
        )}

        <div className="export-list">
          {exportItems.map((it) => {
            const Icon = it.icon;
            const isBusy = downloading === it.key;
            return (
              <div
                key={it.key}
                className={`export-row ${it.primary ? 'primary-row' : ''}`}
                title={it.tooltip}
              >
                <div className="export-row-info">
                  <Icon size={19} className="export-row-icon" />
                  <div>
                    <div className="export-row-title">
                      <span>{it.title}</span>
                      <span className="export-ext">{it.ext}</span>
                    </div>
                    <div className="export-row-desc">{it.desc}</div>
                  </div>
                </div>
                <button
                  type="button"
                  className={`btn btn-sm ${it.primary ? 'btn-primary' : 'btn-outline'}`}
                  style={{ flexShrink: 0 }}
                  disabled={it.disabled}
                  onClick={it.onClick}
                >
                  <Download size={13} />
                  <span>{isBusy ? 'Hazırlanıyor...' : 'İndir'}</span>
                </button>
              </div>
            );
          })}
        </div>
      </div>

      {/* Right Column: Contextual Report Title Block & Turkey 81-Province CRS Settings */}
      <div className="stack">
        <div className="card">
          <h2>Kurumsal rapor antet bilgileri</h2>
          <p className="muted">PDF kapak ve sayfa antetlerinde yer alacak kurum ve revizyon bilgileri.</p>
          <div className="form-grid">
            <label>
              <span>İdare / İşveren</span>
              <input
                type="text"
                value={reportMeta.client_name}
                onChange={(e) => setReportMeta({ ...reportMeta, client_name: e.target.value })}
              />
            </label>
            <label>
              <span>Yüklenici Firma</span>
              <input
                type="text"
                value={reportMeta.contractor_name}
                onChange={(e) => setReportMeta({ ...reportMeta, contractor_name: e.target.value })}
              />
            </label>
            <label style={{ gridColumn: '1 / -1' }}>
              <span>Doküman Başlığı</span>
              <input
                type="text"
                value={reportMeta.document_title}
                onChange={(e) => setReportMeta({ ...reportMeta, document_title: e.target.value })}
              />
            </label>
            <label>
              <span>Revizyon</span>
              <input
                type="text"
                className="num"
                value={reportMeta.revision}
                onChange={(e) => setReportMeta({ ...reportMeta, revision: e.target.value })}
              />
            </label>
            <label>
              <span>Rapor Tarihi</span>
              <input
                type="text"
                className="num"
                value={reportMeta.report_date}
                onChange={(e) => setReportMeta({ ...reportMeta, report_date: e.target.value })}
              />
            </label>
          </div>
        </div>

        <div className="card">
          <h2 className="title-with-icon">
            <MapPin size={16} />
            <span>KMZ ve GeoJSON koordinat projeksiyonu (81 İl)</span>
          </h2>
          <p className="muted">
            Paftadaki metrik Y/X koordinatlarını WGS84 enlem/boylamına çevirmek için bölge ve datum seçin.
          </p>

          <div className="form-grid" style={{ marginBottom: 8 }}>
            <label style={{ gridColumn: '1 / -1' }}>
              <span style={{ display: 'inline-flex', alignItems: 'center', gap: 5 }}>
                <Search size={12} /> İl veya ilçe ara (973 ilçe)
              </span>
              <input
                type="text"
                placeholder="Örn: Zonguldak, Didim, Hizan, Kağızman..."
                value={searchQuery}
                onChange={(e) => setSearchQuery(e.target.value)}
              />
            </label>

            {searchResults.length > 0 && (
              <div className="section-filter-bar" style={{ gridColumn: '1 / -1', marginBottom: 2 }}>
                {searchResults.map((hit) => (
                  <button
                    key={hit.key}
                    type="button"
                    className="filter-pill"
                    onClick={() => {
                      applyLocationSelection(hit.prov, hit.district);
                      setSearchQuery('');
                    }}
                  >
                    {hit.label} · DOM {hit.dom}°
                  </button>
                ))}
              </div>
            )}

            <label>
              <span>İl</span>
              <select
                value={selectedPlate}
                onChange={(e) => {
                  const prov = provinces.find((p) => p.plate === e.target.value);
                  applyLocationSelection(prov, '');
                }}
              >
                {provinces.length === 0 && <option value="06">06 Ankara</option>}
                {provinces.map((p) => (
                  <option key={p.plate} value={p.plate}>
                    {p.plate} - {p.name} (DOM {p.dom_3deg}°)
                  </option>
                ))}
              </select>
            </label>

            <label>
              <span>İlçe ({selectedProvince?.districts?.length || 0})</span>
              <select
                value={selectedDistrict}
                onChange={(e) => applyLocationSelection(selectedProvince, e.target.value)}
              >
                <option value="">İl geneli varsayılan</option>
                {(selectedProvince?.districts || []).map((d) => (
                  <option key={d} value={d}>
                    {d}
                  </option>
                ))}
              </select>
            </label>

            <label>
              <span>Projeksiyon / Datum</span>
              <select
                value={crsConfig.crs_type}
                onChange={(e) => setCrsConfig({ ...crsConfig, crs_type: e.target.value })}
              >
                {(locationsData?.crs_options || [
                  { id: 'ITRF96_TM3', label: 'ITRF96 / TUREF 3°' },
                  { id: 'ED50_TM3', label: 'ED50 3° (Gauss-Krüger)' },
                  { id: 'WGS84_UTM6', label: 'WGS84 / ITRF96 UTM 6°' },
                  { id: 'ED50_UTM6', label: 'ED50 UTM 6°' },
                ]).map((opt) => (
                  <option key={opt.id} value={opt.id}>
                    {opt.label}
                  </option>
                ))}
              </select>
            </label>

            <label>
              <span>{isUtm6 ? '6° UTM Dilimi' : '3° Orta Meridyen (DOM)'}</span>
              {isUtm6 ? (
                <select
                  value={crsConfig.utm_zone}
                  onChange={(e) => setCrsConfig({ ...crsConfig, utm_zone: Number(e.target.value) })}
                >
                  {(locationsData?.utm_zones || [35, 36, 37, 38]).map((z) => (
                    <option key={z} value={z}>
                      Zone {z}N ({(z - 30) * 6 - 3}° D)
                    </option>
                  ))}
                </select>
              ) : (
                <select
                  value={crsConfig.central_meridian}
                  onChange={(e) =>
                    setCrsConfig({ ...crsConfig, central_meridian: Number(e.target.value) })
                  }
                >
                  {(locationsData?.dom_zones || [27, 30, 33, 36, 39, 42, 45]).map((dom) => (
                    <option key={dom} value={dom}>
                      DOM {dom}°
                    </option>
                  ))}
                </select>
              )}
            </label>
          </div>

          <div className="toggle-list" style={{ marginBottom: 8 }}>
            <label className="toggle-item">
              <input
                type="checkbox"
                checked={Boolean(crsConfig.swap_xy)}
                onChange={(e) => setCrsConfig({ ...crsConfig, swap_xy: e.target.checked })}
              />
              <span>Easting/Northing (Y/X) eksenlerini yer değiştir</span>
            </label>
            <label className="toggle-item">
              <input
                type="checkbox"
                checked={Boolean(crsConfig.extrude_3d)}
                onChange={(e) => setCrsConfig({ ...crsConfig, extrude_3d: e.target.checked })}
              />
              <span>Google Earth 3D yükseklik perdesi oluştur</span>
            </label>
          </div>

          {kmzPreview && (
            <div className={kmzPreview.warning || !kmzPreview.has_utm_coords ? 'alert-card warning' : 'focus-banner'}>
              {kmzPreview.has_utm_coords ? (
                <div className="num" style={{ fontSize: '0.77rem', display: 'flex', flexDirection: 'column', gap: 3 }}>
                  <div>
                    <strong>Başlangıç:</strong> {kmzPreview.start_lat?.toFixed(5)}°K, {kmzPreview.start_lon?.toFixed(5)}°D ·{' '}
                    <strong>Bitiş:</strong> {kmzPreview.end_lat?.toFixed(5)}°K, {kmzPreview.end_lon?.toFixed(5)}°D
                  </div>
                  {kmzPreview.suggested_location && (
                    <div style={{ fontFamily: 'var(--font-sans)' }}>
                      Tespit edilen bölge:{' '}
                      <strong>
                        {kmzPreview.suggested_location.district
                          ? `${kmzPreview.suggested_location.district} / ${kmzPreview.suggested_location.province}`
                          : kmzPreview.suggested_location.province}
                      </strong>
                    </div>
                  )}
                  {kmzPreview.warning && (
                    <div style={{ fontFamily: 'var(--font-sans)', color: 'var(--warn)', fontWeight: 600 }}>
                      {kmzPreview.warning}
                    </div>
                  )}
                </div>
              ) : (
                <span>{kmzPreview.warning}</span>
              )}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
