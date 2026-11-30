import React, { useEffect, useRef, useState } from 'react';
import {
  CheckCircle2,
  Download,
  FolderOpen,
  History,
  PlusCircle,
  Save,
  Trash2,
  Upload,
  X,
} from 'lucide-react';
import { fmtNum } from '../utils/formatters.js';

function formatTimestamp(iso) {
  if (!iso) return '';
  try {
    return new Date(iso).toLocaleString('tr-TR', {
      day: '2-digit',
      month: '2-digit',
      year: 'numeric',
      hour: '2-digit',
      minute: '2-digit',
    });
  } catch {
    return iso;
  }
}

export default function ProjectsModal({
  open,
  onClose,
  activeProjectId,
  activeProjectName,
  hasProfile,
  onSaveProject,
  onLoadRecord,
  onDeletedActive,
}) {
  const [projects, setProjects] = useState([]);
  const [loading, setLoading] = useState(false);
  const [busyAction, setBusyAction] = useState(false);
  const [note, setNote] = useState('');
  const [errMsg, setErrMsg] = useState('');
  const [infoMsg, setInfoMsg] = useState('');
  const [expandedProject, setExpandedProject] = useState(null);
  const [confirmDeleteId, setConfirmDeleteId] = useState(null);
  const fileInputRef = useRef(null);

  const loadProjects = async () => {
    setLoading(true);
    setErrMsg('');
    try {
      const resp = await fetch('/api/projects');
      if (!resp.ok) throw new Error(`Projeler alınamadı (${resp.status})`);
      const data = await resp.json();
      setProjects(data.projects || []);
    } catch (err) {
      setErrMsg(err?.message || 'Proje listesi yüklenemedi.');
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    if (!open) return undefined;
    setNote('');
    setInfoMsg('');
    setConfirmDeleteId(null);
    setExpandedProject(null);
    loadProjects();
    const onKey = (e) => {
      if (e.key === 'Escape') onClose();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [open]);

  if (!open) return null;

  const handleSave = async (asNew) => {
    setBusyAction(true);
    setErrMsg('');
    setInfoMsg('');
    try {
      const saved = await onSaveProject(note, asNew);
      if (saved) {
        setNote('');
        setInfoMsg(`"${saved.name}" (REV ${saved.revision_no}) kaydedildi.`);
        await loadProjects();
      }
    } catch (err) {
      setErrMsg(err?.message || 'Proje kaydedilemedi.');
    } finally {
      setBusyAction(false);
    }
  };

  const handleOpenProject = async (projectId, revisionNo = null) => {
    setBusyAction(true);
    setErrMsg('');
    try {
      const url = revisionNo
        ? `/api/projects/${encodeURIComponent(projectId)}/revisions/${revisionNo}`
        : `/api/projects/${encodeURIComponent(projectId)}`;
      const resp = await fetch(url);
      const data = await resp.json().catch(() => null);
      if (!resp.ok) throw new Error(data?.detail || 'Proje yüklenemedi.');
      onLoadRecord(data);
      onClose();
    } catch (err) {
      setErrMsg(err?.message || 'Proje yüklenemedi.');
    } finally {
      setBusyAction(false);
    }
  };

  const handleToggleRevisions = async (projectId) => {
    if (expandedProject?.id === projectId) {
      setExpandedProject(null);
      return;
    }
    setBusyAction(true);
    setErrMsg('');
    try {
      const resp = await fetch(`/api/projects/${encodeURIComponent(projectId)}`);
      const data = await resp.json().catch(() => null);
      if (!resp.ok) throw new Error(data?.detail || 'Revizyonlar alınamadı.');
      setExpandedProject({ id: projectId, revisions: data.revisions || [] });
    } catch (err) {
      setErrMsg(err?.message || 'Revizyonlar alınamadı.');
    } finally {
      setBusyAction(false);
    }
  };

  const handleDelete = async (projectId) => {
    setBusyAction(true);
    setErrMsg('');
    try {
      const resp = await fetch(`/api/projects/${encodeURIComponent(projectId)}`, {
        method: 'DELETE',
      });
      const data = await resp.json().catch(() => null);
      if (!resp.ok) throw new Error(data?.detail || 'Proje silinemedi.');
      setConfirmDeleteId(null);
      if (expandedProject?.id === projectId) setExpandedProject(null);
      if (projectId === activeProjectId) onDeletedActive(projectId);
      await loadProjects();
    } catch (err) {
      setErrMsg(err?.message || 'Proje silinemedi.');
    } finally {
      setBusyAction(false);
    }
  };

  const handleExportBundle = async (projectId, projectName) => {
    setErrMsg('');
    try {
      const resp = await fetch(`/api/projects/${encodeURIComponent(projectId)}/export`);
      if (!resp.ok) throw new Error('Proje paketi indirilemedi.');
      const blob = await resp.blob();
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = `${(projectName || 'proje').replace(/[^a-zA-Z0-9_-]+/g, '_')}.hydroproj.json`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch (err) {
      setErrMsg(err?.message || 'Proje paketi indirilemedi.');
    }
  };

  const handleImportFile = async (e) => {
    const file = e.target.files?.[0];
    e.target.value = '';
    if (!file) return;
    setBusyAction(true);
    setErrMsg('');
    try {
      const raw = await file.text();
      const bundle = JSON.parse(raw);
      const resp = await fetch('/api/projects/import', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ bundle }),
      });
      const data = await resp.json().catch(() => null);
      if (!resp.ok) throw new Error(data?.detail || 'Proje paketi içe aktarılamadı.');
      onLoadRecord(data);
      onClose();
    } catch (err) {
      setErrMsg(err?.message || 'Proje paketi okunamadı.');
    } finally {
      setBusyAction(false);
    }
  };

  return (
    <div
      className="modal-backdrop"
      role="dialog"
      aria-modal="true"
      aria-label="Kayıtlı Projeler ve Revizyonlar"
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div className="modal-card modal-card-wide">
        <div className="modal-header">
          <div>
            <h3>Kayıtlı Projeler &amp; Revizyon Deposu</h3>
            <p className="muted" style={{ margin: 0, fontSize: '0.84rem' }}>
              Yerel SQLite veritabanında tüm proje verileriniz, revizyonlarınız ve .hydroproj.json paketleri güvenle saklanır.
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
          {hasProfile && (
            <div className="project-save-box">
              <div style={{ fontWeight: 700, fontSize: '0.9rem', marginBottom: 6 }}>
                Aktif Çalışma: {activeProjectName}
              </div>
              <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'center' }}>
                <input
                  type="text"
                  value={note}
                  onChange={(e) => setNote(e.target.value)}
                  placeholder="Revizyon notu (ör. WT güncellendi, vadi bölmesi kilitlendi)"
                  style={{ flex: '1 1 240px', padding: '7px 10px', borderRadius: 8, border: '1px solid var(--border)' }}
                />
                {activeProjectId && (
                  <button
                    type="button"
                    className="btn btn-primary"
                    disabled={busyAction}
                    onClick={() => handleSave(false)}
                  >
                    <Save size={15} />
                    Yeni Revizyon Kaydet
                  </button>
                )}
                <button
                  type="button"
                  className={activeProjectId ? 'btn btn-outline' : 'btn btn-primary'}
                  disabled={busyAction}
                  onClick={() => handleSave(true)}
                >
                  <PlusCircle size={15} />
                  {activeProjectId ? 'Farklı Proje Kaydet' : 'Veritabanına Kaydet'}
                </button>
              </div>
            </div>
          )}

          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 8 }}>
            <strong style={{ fontSize: '0.92rem' }}>Yerel Veritabanı Projeleri ({projects.length})</strong>
            <div>
              <input
                ref={fileInputRef}
                type="file"
                accept=".json,.hydroproj.json"
                style={{ display: 'none' }}
                onChange={handleImportFile}
              />
              <button
                type="button"
                className="btn btn-outline"
                disabled={busyAction}
                onClick={() => fileInputRef.current?.click()}
              >
                <Upload size={15} />
                .hydroproj.json İçe Aktar
              </button>
            </div>
          </div>

          {errMsg && <div className="alert-card danger" style={{ margin: 0 }}>{errMsg}</div>}
          {infoMsg && (
            <div className="alert-card ok" style={{ margin: 0 }}>
              <CheckCircle2 size={16} />
              <span>{infoMsg}</span>
            </div>
          )}

          {loading ? (
            <p className="muted">Projeler yükleniyor...</p>
          ) : projects.length === 0 ? (
            <div className="alert-card info" style={{ margin: 0 }}>
              Henüz kayıtlı proje yok. Bir profil oluşturup veya yükleyip &quot;Kaydet&quot; ile veritabanına ekleyebilirsiniz.
            </div>
          ) : (
            <div className="project-list">
              {projects.map((p) => {
                const isActive = p.id === activeProjectId;
                const isExpanded = expandedProject?.id === p.id;
                return (
                  <div key={p.id} className={`project-item ${isActive ? 'active' : ''}`}>
                    <div className="project-item-main">
                      <div>
                        <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                          <strong>{p.name}</strong>
                          <span className="rev-badge">REV {p.current_revision_no}</span>
                          {isActive && <span className="badge ok">Açık</span>}
                          {p.section_count > 0 && (
                            <span className={`pill ${p.feasible_all ? 'pass' : 'fail'}`}>
                              {p.feasible_all ? 'UYGUN' : 'AŞIM'}
                            </span>
                          )}
                        </div>
                        <div className="muted" style={{ fontSize: '0.8rem', margin: '4px 0 0' }}>
                          {p.point_count} nokta • {p.section_count} bölüm • {fmtNum(p.total_length_m / 1000, 2)} km • Güncelleme: {formatTimestamp(p.updated_at)}
                        </div>
                      </div>

                      <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
                        <button
                          type="button"
                          className="btn btn-primary"
                          style={{ padding: '6px 10px', fontSize: '0.8rem' }}
                          disabled={busyAction}
                          onClick={() => handleOpenProject(p.id)}
                        >
                          <FolderOpen size={14} />
                          Aç
                        </button>
                        <button
                          type="button"
                          className="btn btn-outline"
                          style={{ padding: '6px 10px', fontSize: '0.8rem' }}
                          disabled={busyAction}
                          onClick={() => handleToggleRevisions(p.id)}
                        >
                          <History size={14} />
                          Revizyonlar
                        </button>
                        <button
                          type="button"
                          className="btn btn-outline"
                          style={{ padding: '6px 10px', fontSize: '0.8rem' }}
                          disabled={busyAction}
                          onClick={() => handleExportBundle(p.id, p.name)}
                          aria-label={`${p.name} dışa aktar`}
                        >
                          <Download size={14} />
                        </button>
                        {confirmDeleteId === p.id ? (
                          <button
                            type="button"
                            className="btn btn-danger"
                            style={{ padding: '6px 10px', fontSize: '0.8rem' }}
                            disabled={busyAction}
                            onClick={() => handleDelete(p.id)}
                          >
                            Onayla Sil
                          </button>
                        ) : (
                          <button
                            type="button"
                            className="btn btn-outline"
                            style={{ padding: '6px 10px', fontSize: '0.8rem', color: '#dc2626' }}
                            disabled={busyAction}
                            onClick={() => setConfirmDeleteId(p.id)}
                            aria-label={`${p.name} sil`}
                          >
                            <Trash2 size={14} />
                          </button>
                        )}
                      </div>
                    </div>

                    {isExpanded && (
                      <div className="revision-drawer">
                        {expandedProject.revisions.map((rev) => (
                          <div key={rev.revision_no} className="revision-row">
                            <div>
                              <strong>REV {rev.revision_no}</strong>
                              <span className="muted" style={{ marginLeft: 8, fontSize: '0.78rem' }}>
                                {formatTimestamp(rev.created_at)}
                              </span>
                              {rev.note && (
                                <span style={{ marginLeft: 8, fontSize: '0.8rem', color: '#334155' }}>
                                  — {rev.note}
                                </span>
                              )}
                            </div>
                            <button
                              type="button"
                              className="btn btn-outline"
                              style={{ padding: '4px 9px', fontSize: '0.76rem' }}
                              disabled={busyAction}
                              onClick={() => handleOpenProject(p.id, rev.revision_no)}
                            >
                              Bu Revizyonu Yükle
                            </button>
                          </div>
                        ))}
                      </div>
                    )}
                  </div>
                );
              })}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
