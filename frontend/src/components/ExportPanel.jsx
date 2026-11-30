import React, { useEffect, useMemo, useRef, useState } from 'react';
import { FileSpreadsheet, FileText, Layers, FileJson, BookOpenCheck, Globe, MapPin, Search } from 'lucide-react';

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
        throw new Error(errBody?.detail || `İndirme hatası (${resp.status})`);
      }
      const blob = await resp.blob();
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = filename;
      document.body.appendChild(a);
      a.click();
      a.remove();
      URL.revokeObjectURL(url);
    } catch (err) {
      setError(err.message || 'Dışa aktarım sırasında hata oluştu.');
    } finally {
      setDownloading('');
    }
  };

  return (
    <div className="stack">
      <div className="card">
        <h3>Kurumsal Rapor Antet Bilgileri</h3>
        <p className="muted">
          Detaylı bölüm hesaplama ve 2D profil PDF raporunun kapak ve sayfa antetlerinde yer alacak bilgileri düzenleyin.
        </p>
        <div className="form-grid">
          <label>
            <span>Yüklenici Firma</span>
            <input
              type="text"
              value={reportMeta.contractor_name}
              onChange={(e) => setReportMeta({ ...reportMeta, contractor_name: e.target.value })}
            />
          </label>
          <label>
            <span>İdare / İşveren</span>
            <input
              type="text"
              value={reportMeta.client_name}
              onChange={(e) => setReportMeta({ ...reportMeta, client_name: e.target.value })}
            />
          </label>
          <label>
            <span>Doküman Başlığı</span>
            <input
              type="text"
              value={reportMeta.document_title}
              onChange={(e) => setReportMeta({ ...reportMeta, document_title: e.target.value })}
            />
          </label>
          <label>
            <span>Revizyon / Tarih</span>
            <div style={{ display: 'flex', gap: 8 }}>
              <input
                type="text"
                value={reportMeta.revision}
                onChange={(e) => setReportMeta({ ...reportMeta, revision: e.target.value })}
              />
              <input
                type="text"
                value={reportMeta.report_date}
                onChange={(e) => setReportMeta({ ...reportMeta, report_date: e.target.value })}
              />
            </div>
          </label>
        </div>
      </div>

      <div className="card">
        <h3 className="title-with-icon">
          <MapPin size={18} />
          <span>Google Earth (.kmz) Koordinat Sistemi (Türkiye 81 İl / Tüm İlçeler)</span>
        </h3>
        <p className="muted">
          Paftadaki Y/X metrik koordinatlarını Google Earth enlem/boylamına çevirmek için proje il/ilçesini ve projeksiyonu seçin (Varsayılan: Türkiye ITRF96 / TUREF 3°).
        </p>

        <div className="form-grid" style={{ marginBottom: 10 }}>
          <label>
            <span style={{ display: 'inline-flex', alignItems: 'center', gap: 5 }}>
              <Search size={13} /> Hızlı İl / İlçe Ara (81 İl, 973 İlçe)
            </span>
            <input
              type="text"
              placeholder="İl veya ilçe ara (örn: Didim, Hizan, Polatlı)..."
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
            />
          </label>

          <label>
            <span>İl (Türkiye 81 İl)</span>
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
                  {p.plate} — {p.name} (DOM {p.dom_3deg}° / Zone {p.utm_6deg}N)
                </option>
              ))}
            </select>
          </label>

          <label>
            <span>İlçe ({selectedProvince?.districts?.length || 0} İlçe)</span>
            <select
              value={selectedDistrict}
              onChange={(e) => applyLocationSelection(selectedProvince, e.target.value)}
            >
              <option value="">— İl Geneli Varsayılan —</option>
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
                { id: 'ITRF96_TM3', label: 'ITRF96 / TUREF 3° (Varsayılan)' },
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
            <span>{isUtm6 ? '6° UTM Dilim Numarası (Zone)' : '3° Dilim Orta Meridyeni (DOM)'}</span>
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

        <div className="toggle-list" style={{ marginBottom: 10 }}>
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
            <span>Google Earth&apos;te 3D yükseklik perdesi (absolute extrude) oluştur</span>
          </label>
        </div>

        {searchResults.length > 0 && (
          <div className="section-filter-bar" style={{ marginBottom: 10 }}>
            <span className="muted" style={{ fontSize: '0.78rem', fontWeight: 700, alignSelf: 'center' }}>
              Eşleşenler:
            </span>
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
                {hit.label} • DOM {hit.dom}° / Zone {hit.utm}N
              </button>
            ))}
          </div>
        )}

        {kmzPreview && (
          <div className={kmzPreview.warning || !kmzPreview.has_utm_coords ? 'alert-card warning' : 'focus-banner'}>
            {kmzPreview.has_utm_coords ? (
              <>
                <strong>Canlı Konum Önizleme:</strong>
                <span>Başlangıç: {kmzPreview.start_lat?.toFixed(5)}°K, {kmzPreview.start_lon?.toFixed(5)}°D</span>
                <span>Bitiş: {kmzPreview.end_lat?.toFixed(5)}°K, {kmzPreview.end_lon?.toFixed(5)}°D</span>
                {kmzPreview.suggested_location && (
                  <span>
                    Otomatik Bölge Tahmini:{' '}
                    {kmzPreview.suggested_location.district
                      ? `${kmzPreview.suggested_location.district} / ${kmzPreview.suggested_location.province}`
                      : kmzPreview.suggested_location.province}
                  </span>
                )}
                {kmzPreview.warning && <span style={{ color: '#92400e', fontWeight: 600 }}>⚠ {kmzPreview.warning}</span>}
              </>
            ) : (
              <span>{kmzPreview.warning}</span>
            )}
          </div>
        )}
      </div>

      <div className="card">
        <h3>Rapor ve CAD / HYDRO Dışa Aktarım</h3>
        <p className="muted">
          Oluşturulan {plan.section_count} test bölümü için şartname uyumlu mühendislik çıktılarını tek tıkla indirebilirsiniz.
        </p>
        {error && <div className="alert-card danger">{error}</div>}
        <div className="export-grid">
          <button
            type="button"
            className="export-card featured"
            disabled={!!downloading}
            onClick={() =>
              triggerDownload(
                '/api/export/detailed-report',
                'hidrostatik_test_detayli_hesap_raporu.pdf',
                'detailed_pdf',
                { report_meta: reportMeta }
              )
            }
          >
            <BookOpenCheck size={28} />
            <strong>Detaylı Bölüm Hesap &amp; 2D Profil Raporu (.pdf)</strong>
            <span>
              Kurumsal kapak, SMYS tablosu, her bölüm için formüllü SMYS/Hoop hesap sayfası ve hemen arkasında 2D profil + basınç zarfı çizimi
            </span>
          </button>

          <button
            type="button"
            className="export-card"
            disabled={!!downloading}
            onClick={() => triggerDownload('/api/export/excel', 'hidrostatik_test_bolumleri.xlsx', 'xlsx')}
          >
            <FileSpreadsheet size={28} />
            <strong>Excel Özet Tablosu (.xlsx)</strong>
            <span>Madde 5.1–5.4 verileri, WT dağılımı ve 10.4.3 sıcaklık probları</span>
          </button>

          <button
            type="button"
            className="export-card"
            disabled={!!downloading}
            onClick={() => triggerDownload('/api/export/pdf', 'hidrostatik_test_profil_paftasi.pdf', 'pdf')}
          >
            <FileText size={28} />
            <strong>Özet Test Profili Paftası (.pdf)</strong>
            <span>Tüm hattı gösteren yatay A3 tek sayfa özet pafta</span>
          </button>

          <button
            type="button"
            className="export-card"
            disabled={!!downloading}
            onClick={() => triggerDownload('/api/export/dxf', 'hidrostatik_test_bolumleri.dxf', 'dxf')}
          >
            <Layers size={28} />
            <strong>CAD Çizimi (.dxf)</strong>
            <span>Katmanlı profil, test sınırları, özel geçişler ve sıcaklık probları</span>
          </button>

          <button
            type="button"
            className="export-card"
            disabled={!!downloading || (kmzPreview !== null && !kmzPreview.has_utm_coords)}
            title={
              kmzPreview && !kmzPreview.has_utm_coords
                ? kmzPreview.warning
                : 'Google Earth uydu görüntüsü üzerine kurplu hat ve test bölümlerini indir'
            }
            onClick={() =>
              triggerDownload('/api/export/kmz', 'hidrostatik_test_guzergah.kmz', 'kmz', {
                crs_config: crsConfig,
              })
            }
          >
            <Globe size={28} />
            <strong>Google Earth Güzergâh &amp; Test Planı (.kmz)</strong>
            <span>
              6 katmanlı KML/KMZ: Test bölümleri, ayırma noktaları, problar, geçişler, su kaynakları ve SOME kurpları
            </span>
          </button>

          <button
            type="button"
            className="export-card"
            disabled={!!downloading || (kmzPreview !== null && !kmzPreview.has_utm_coords)}
            onClick={() =>
              triggerDownload('/api/export/geojson', 'hidrostatik_test_guzergah.geojson', 'geojson', {
                crs_config: crsConfig,
              })
            }
          >
            <Globe size={28} />
            <strong>GIS GeoJSON Çıktısı (.geojson)</strong>
            <span>QGIS, ArcGIS ve web haritaları için WGS84 katmanlı RFC 7946 GeoJSON</span>
          </button>

          <button
            type="button"
            className="export-card"
            disabled={!!downloading}
            onClick={() => triggerDownload('/api/export/hydro-json', 'hydro_test_sessions.json', 'json')}
          >
            <FileJson size={28} />
            <strong>HYDRO Oturum JSON (.json)</strong>
            <span>Mevcut HYDRO uygulamasına doğrudan aktarılabilir TestSession paketi</span>
          </button>
        </div>
      </div>
    </div>
  );
}
