import React, { useEffect, useState } from 'react';
import {
  CheckCircle2,
  Download,
  ExternalLink,
  FolderOpen,
  RefreshCw,
  ShieldCheck,
  WifiOff,
  X,
} from 'lucide-react';

function formatBytes(bytes) {
  if (!bytes || Number.isNaN(Number(bytes))) return '';
  const mb = Number(bytes) / (1024 * 1024);
  return `${mb.toFixed(1)} MB`;
}

export default function UpdateModal({ open, onClose, currentVersion = '1.5.0' }) {
  const [checking, setChecking] = useState(false);
  const [downloading, setDownloading] = useState(false);
  const [info, setInfo] = useState(null);
  const [downloaded, setDownloaded] = useState(null);
  const [errMsg, setErrMsg] = useState('');

  const runCheck = async () => {
    setChecking(true);
    setErrMsg('');
    try {
      const resp = await fetch('/api/updates/check');
      if (!resp.ok) throw new Error(`Kontrol hatası (${resp.status})`);
      const data = await resp.json();
      setInfo(data);
    } catch (err) {
      setErrMsg(err?.message || 'Güncelleme kontrolü başarısız oldu.');
    } finally {
      setChecking(false);
    }
  };

  useEffect(() => {
    if (!open) return undefined;
    runCheck();
    const handleKey = (e) => {
      if (e.key === 'Escape') onClose();
    };
    window.addEventListener('keydown', handleKey);
    return () => window.removeEventListener('keydown', handleKey);
  }, [open]);

  if (!open) return null;

  const handleDownload = async () => {
    if (!info?.download_url || !info?.asset_name) return;
    setDownloading(true);
    setErrMsg('');
    setDownloaded(null);
    try {
      const resp = await fetch('/api/updates/download', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          download_url: info.download_url,
          asset_name: info.asset_name,
          sha256_url: info.sha256_url,
        }),
      });
      const data = await resp.json().catch(() => null);
      if (!resp.ok) {
        throw new Error(data?.detail || `İndirme hatası (${resp.status})`);
      }
      setDownloaded(data);
    } catch (err) {
      setErrMsg(err?.message || 'Güncelleme indirilemedi.');
    } finally {
      setDownloading(false);
    }
  };

  const handleOpenInstaller = async () => {
    if (!downloaded?.file_path) return;
    setErrMsg('');
    try {
      const resp = await fetch('/api/updates/open', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ file_path: downloaded.file_path }),
      });
      const data = await resp.json().catch(() => null);
      if (!resp.ok) throw new Error(data?.detail || 'Kurulum dosyası açılamadı.');
    } catch (err) {
      setErrMsg(err?.message || 'Kurulum dosyası açılamadı.');
    }
  };

  const status = info?.status || 'idle';

  return (
    <div
      className="modal-backdrop"
      role="dialog"
      aria-modal="true"
      aria-label="Güncelleme Yönetimi"
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div className="modal-card">
        <div className="modal-header">
          <div>
            <h3>Güncelleme Yönetimi</h3>
            <p className="muted" style={{ margin: 0, fontSize: '0.84rem' }}>
              Yüklü Sürüm: <strong>v{info?.current_version || currentVersion}</strong>
              {info?.platform ? ` • Platform: ${info.platform}` : ''}
            </p>
          </div>
          <button
            type="button"
            className="btn btn-outline"
            onClick={onClose}
            aria-label="Kapat"
            style={{ padding: '6px 10px' }}
          >
            <X size={16} />
          </button>
        </div>

        <div className="stack" style={{ gap: 12 }}>
          {checking && (
            <div className="focus-banner" style={{ margin: 0 }}>
              <RefreshCw size={16} className="spin-icon" />
              <span>GitHub Releases üzerinden güncel sürüm kontrol ediliyor...</span>
            </div>
          )}

          {!checking && info && status === 'up_to_date' && (
            <div className="alert-card ok" style={{ margin: 0 }}>
              <CheckCircle2 size={18} />
              <div>
                <strong>{info.message}</strong>
                <div style={{ fontSize: '0.82rem', marginTop: 2 }}>
                  GitHub son sürüm: {info.tag_name || `v${info.latest_version}`}
                </div>
              </div>
            </div>
          )}

          {!checking && info && status === 'update_available' && (
            <div className="alert-card warning" style={{ margin: 0 }}>
              <Download size={18} />
              <div>
                <strong>{info.message}</strong>
                {info.asset_name && (
                  <div style={{ fontSize: '0.82rem', marginTop: 2 }}>
                    Paket: <code>{info.asset_name}</code> {formatBytes(info.asset_size)}
                  </div>
                )}
              </div>
            </div>
          )}

          {!checking && info && status === 'offline' && (
            <div className="alert-card warning" style={{ margin: 0 }}>
              <WifiOff size={18} />
              <span>{info.message}</span>
            </div>
          )}

          {errMsg && <div className="alert-card danger" style={{ margin: 0 }}>{errMsg}</div>}

          {info?.release_notes && (
            <div>
              <div style={{ fontSize: '0.82rem', fontWeight: 700, marginBottom: 4, color: '#334155' }}>
                Sürüm Notları ({info.tag_name})
              </div>
              <pre className="release-notes-box">{info.release_notes}</pre>
            </div>
          )}

          {downloaded && (
            <div className={`alert-card ${downloaded.verified ? 'ok' : 'warning'}`} style={{ margin: 0 }}>
              <ShieldCheck size={18} />
              <div>
                <strong>
                  {downloaded.verified
                    ? `İndirme ve SHA256 doğrulama tamamlandı: ${downloaded.file_name}`
                    : `İndirme tamamlandı ancak SHA256 doğrulanamadı: ${downloaded.file_name}`}
                </strong>
                <div style={{ fontSize: '0.8rem', marginTop: 2, wordBreak: 'break-all' }}>
                  Konum: {downloaded.file_path}
                  <br />
                  SHA256: <code>{downloaded.sha256}</code>
                </div>
              </div>
            </div>
          )}

          <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', justifyContent: 'flex-end', marginTop: 4 }}>
            <button
              type="button"
              className="btn btn-outline"
              disabled={checking || downloading}
              onClick={runCheck}
            >
              <RefreshCw size={15} />
              Tekrar Kontrol Et
            </button>

            {info?.release_url && (
              <a
                href={info.release_url}
                target="_blank"
                rel="noreferrer"
                className="btn btn-outline"
                style={{ textDecoration: 'none' }}
              >
                <ExternalLink size={15} />
                GitHub&apos;da Aç
              </a>
            )}

            {status === 'update_available' && info?.download_url && !downloaded && (
              <button
                type="button"
                className="btn btn-primary"
                disabled={downloading}
                onClick={handleDownload}
              >
                <Download size={15} />
                {downloading ? 'İndiriliyor...' : 'İndir ve SHA256 Doğrula'}
              </button>
            )}

            {downloaded && (
              <button type="button" className="btn btn-primary" onClick={handleOpenInstaller}>
                <FolderOpen size={15} />
                Kurulumu Aç
              </button>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
