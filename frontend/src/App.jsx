import React, { Suspense, lazy, useEffect, useRef, useState } from 'react';
import {
  Upload,
  CheckCircle2,
  AlertCircle,
  Sliders,
  Activity,
  Download,
  RefreshCw,
  FolderOpen,
  Save,
  Undo2,
  Redo2,
  RotateCcw,
  ChevronRight,
  ClipboardCheck,
  X,
} from 'lucide-react';
import ValidationPanel from './components/ValidationPanel.jsx';
import InteractiveProfileChart from './components/InteractiveProfileChart.jsx';
import ExportPanel from './components/ExportPanel.jsx';
import ExistingSectionAudit, { validateSectionRow } from './components/ExistingSectionAudit.jsx';
import UpdateModal from './components/UpdateModal.jsx';
import ProjectsModal from './components/ProjectsModal.jsx';
import OcrProgressPanel from './components/OcrProgressPanel.jsx';
import { extractApiError, formatKp, fmtNum } from './utils/formatters.js';
import { newJobId } from './utils/ocrProgress.js';

const DEFAULT_AUDIT_PIPE_SPEC = {
  od_mm: 406.4,
  default_wall_thickness_mm: 6.4,
  smys_mpa: 415,
  material_grade: 'API 5L PSL2 X60',
  design_pressure_bar: 75,
  default_location_class: 1,
};

const Pipeline3DViewer = lazy(() => import('./components/Pipeline3DViewer.jsx'));

const AUTOSAVE_LS_KEY = 'hydrosection_autosave_v1';
const MAX_HISTORY_STEPS = 25;

function deriveDistinctWts(prof) {
  if (!prof) return [];
  const wts = new Set();
  (prof.wt_segments || []).forEach((s) => {
    const val = Number(s?.wall_thickness_mm);
    if (Number.isFinite(val) && val > 0) wts.add(Number(val.toFixed(3)));
  });
  if (wts.size === 0 && Number(prof.default_wall_thickness_mm) > 0) {
    wts.add(Number(Number(prof.default_wall_thickness_mm).toFixed(3)));
  }
  return Array.from(wts).sort((a, b) => a - b);
}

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
  const [workspaceMode, setWorkspaceMode] = useState('planner'); // 'planner' | 'audit'
  const [step, setStep] = useState(1);
  const [health, setHealth] = useState(null);
  const [projectName, setProjectName] = useState('Yeni Boru Hattı Projesi');
  const [files, setFiles] = useState([]);
  const [sheets, setSheets] = useState([]);
  const [profile, setProfile] = useState(null);
  const [distinctWts, setDistinctWts] = useState([]);
  const [wtDecisionConfirmed, setWtDecisionConfirmed] = useState(true);
  const [policy, setPolicy] = useState(DEFAULT_POLICY);
  const [plan, setPlan] = useState(null);
  const [lockedSplits, setLockedSplits] = useState([]);
  const [auditPipeSpec, setAuditPipeSpec] = useState(DEFAULT_AUDIT_PIPE_SPEC);
  const [auditSections, setAuditSections] = useState([]);
  const [auditWarnings, setAuditWarnings] = useState([]);
  const [auditProfile, setAuditProfile] = useState(null);
  const [auditPlan, setAuditPlan] = useState(null);
  const [auditParsing, setAuditParsing] = useState(false);
  const [ocrJob, setOcrJob] = useState(null); // { jobId, fileCount, startedAt }
  const [ocrProgress, setOcrProgress] = useState(null);
  const [ocrElapsedS, setOcrElapsedS] = useState(0);
  const ocrPollRef = useRef(null);
  const [auditStale, setAuditStale] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [updateModalOpen, setUpdateModalOpen] = useState(false);
  const [projectsModalOpen, setProjectsModalOpen] = useState(false);
  const [activeProjectId, setActiveProjectId] = useState(null);
  const [activeRevisionNo, setActiveRevisionNo] = useState(null);
  const [saveStatus, setSaveStatus] = useState('idle'); // 'idle' | 'saved' | 'dirty' | 'saving'
  const [autosaveDraft, setAutosaveDraft] = useState(null);
  const [historyPast, setHistoryPast] = useState([]);
  const [historyFuture, setHistoryFuture] = useState([]);
  const [selectedSectionNo, setSelectedSectionNo] = useState('all');
  const [hoveredKp, setHoveredKp] = useState(null);
  const [planStale, setPlanStale] = useState(false);
  const [dragOver, setDragOver] = useState(false);
  const [step3ViewMode, setStep3ViewMode] = useState('2d'); // '2d' | '3d' | 'split'
  const skipDirtyRef = useRef(false);
  const evalAbortRef = useRef(null);

  const canSaveProject = Boolean(
    profile || auditProfile || (workspaceMode === 'audit' && auditSections.length > 0)
  );

  const hasAuditErrors = auditSections.some((sec) => validateSectionRow(sec).length > 0);
  const needsWtConfirmation = distinctWts.length > 1 && !wtDecisionConfirmed;

  useEffect(() => () => {
    evalAbortRef.current?.abort();
  }, []);

  const isDraftablePayload = (p) =>
    Boolean(p?.profile || (p?.workspaceMode === 'audit' && Array.isArray(p?.auditSections) && p.auditSections.length > 0));

  useEffect(() => {
    fetch('/api/health')
      .then((r) => r.json())
      .then(setHealth)
      .catch(() => {});

    fetch('/api/autosave')
      .then((r) => (r.ok ? r.json() : null))
      .then((data) => {
        if (isDraftablePayload(data?.autosave?.payload)) {
          setAutosaveDraft(data.autosave);
          return;
        }
        try {
          const raw = localStorage.getItem(AUTOSAVE_LS_KEY);
          if (raw) {
            const parsed = JSON.parse(raw);
            if (isDraftablePayload(parsed?.payload)) setAutosaveDraft(parsed);
          }
        } catch {
          // ignore corrupted localStorage
        }
      })
      .catch(() => {
        try {
          const raw = localStorage.getItem(AUTOSAVE_LS_KEY);
          if (raw) {
            const parsed = JSON.parse(raw);
            if (isDraftablePayload(parsed?.payload)) setAutosaveDraft(parsed);
          }
        } catch {
          // ignore
        }
      });
  }, []);

  const buildCurrentPayload = (overrides = {}) => ({
    workspaceMode: overrides.workspaceMode ?? workspaceMode,
    projectName: overrides.projectName ?? projectName,
    profile: overrides.profile !== undefined ? overrides.profile : profile,
    sheets: overrides.sheets !== undefined ? overrides.sheets : sheets,
    policy: overrides.policy !== undefined ? overrides.policy : policy,
    plan: overrides.plan !== undefined ? overrides.plan : plan,
    lockedSplits: overrides.lockedSplits !== undefined ? overrides.lockedSplits : lockedSplits,
    auditPipeSpec: overrides.auditPipeSpec !== undefined ? overrides.auditPipeSpec : auditPipeSpec,
    auditSections: overrides.auditSections !== undefined ? overrides.auditSections : auditSections,
    auditWarnings: overrides.auditWarnings !== undefined ? overrides.auditWarnings : auditWarnings,
    auditProfile: overrides.auditProfile !== undefined ? overrides.auditProfile : auditProfile,
    auditPlan: overrides.auditPlan !== undefined ? overrides.auditPlan : auditPlan,
  });

  const pushHistory = () => {
    if (!canSaveProject) return;
    const snap = buildCurrentPayload();
    setHistoryPast((prev) => [...prev.slice(-(MAX_HISTORY_STEPS - 1)), snap]);
    setHistoryFuture([]);
  };

  const applySnapshot = (snap) => {
    setWorkspaceMode(snap.workspaceMode || 'planner');
    setProjectName(snap.projectName || 'Yeni Boru Hattı Projesi');
    setProfile(snap.profile || null);
    setSheets(snap.sheets || []);
    setDistinctWts(deriveDistinctWts(snap.profile));
    setPolicy(snap.policy || DEFAULT_POLICY);
    setPlan(snap.plan || null);
    setLockedSplits(snap.lockedSplits || []);
    if (snap.auditPipeSpec) setAuditPipeSpec(snap.auditPipeSpec);
    if (Array.isArray(snap.auditSections)) setAuditSections(snap.auditSections);
    if (Array.isArray(snap.auditWarnings)) setAuditWarnings(snap.auditWarnings);
    if (snap.auditProfile !== undefined) setAuditProfile(snap.auditProfile);
    if (snap.auditPlan !== undefined) setAuditPlan(snap.auditPlan);
    setSaveStatus('dirty');
  };

  const handleUndo = () => {
    if (historyPast.length === 0) return;
    const prevSnap = historyPast[historyPast.length - 1];
    const currentSnap = buildCurrentPayload();
    setHistoryPast((prev) => prev.slice(0, -1));
    setHistoryFuture((prev) => [currentSnap, ...prev.slice(0, MAX_HISTORY_STEPS - 1)]);
    applySnapshot(prevSnap);
  };

  const handleRedo = () => {
    if (historyFuture.length === 0) return;
    const nextSnap = historyFuture[0];
    const currentSnap = buildCurrentPayload();
    setHistoryFuture((prev) => prev.slice(1));
    setHistoryPast((prev) => [...prev.slice(-(MAX_HISTORY_STEPS - 1)), currentSnap]);
    applySnapshot(nextSnap);
  };

  useEffect(() => {
    const onKeyDown = (e) => {
      const tag = document.activeElement?.tagName;
      if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') return;
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'z') {
        e.preventDefault();
        if (e.shiftKey) handleRedo();
        else handleUndo();
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [
    historyPast,
    historyFuture,
    workspaceMode,
    profile,
    sheets,
    policy,
    plan,
    lockedSplits,
    projectName,
    auditPipeSpec,
    auditSections,
    auditWarnings,
    auditProfile,
    auditPlan,
  ]);

  useEffect(() => {
    const onBeforeUnload = (e) => {
      if (canSaveProject && saveStatus === 'dirty') {
        e.preventDefault();
        e.returnValue = '';
      }
    };
    window.addEventListener('beforeunload', onBeforeUnload);
    return () => window.removeEventListener('beforeunload', onBeforeUnload);
  }, [canSaveProject, saveStatus]);

  useEffect(() => {
    if (!canSaveProject) return undefined;
    if (skipDirtyRef.current) {
      skipDirtyRef.current = false;
      return undefined;
    }
    if (saveStatus !== 'dirty') return undefined;

    const payload = buildCurrentPayload();
    try {
      localStorage.setItem(
        AUTOSAVE_LS_KEY,
        JSON.stringify({
          project_id: activeProjectId,
          project_name: projectName,
          updated_at: new Date().toISOString(),
          payload,
        })
      );
    } catch {
      // ignore storage quota errors
    }

    const timer = setTimeout(() => {
      fetch('/api/autosave', {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          project_id: activeProjectId,
          project_name: projectName,
          payload,
        }),
      }).catch(() => {});
    }, 2500);

    return () => clearTimeout(timer);
  }, [
    canSaveProject,
    workspaceMode,
    profile,
    policy,
    plan,
    lockedSplits,
    auditPipeSpec,
    auditSections,
    projectName,
    saveStatus,
    activeProjectId,
  ]);

  const handleSaveProject = async (note = '', asNew = false) => {
    if (!canSaveProject) return null;
    setSaveStatus('saving');
    setError('');
    try {
      const payload = buildCurrentPayload();
      const resp = await fetch('/api/projects', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          project_id: asNew ? null : activeProjectId,
          name: projectName || profile?.project_name || 'Yeni Boru Hattı Projesi',
          note,
          payload,
        }),
      });
      const data = await resp.json().catch(() => null);
      if (!resp.ok) throw new Error(data?.detail || 'Proje kaydedilemedi.');
      setActiveProjectId(data.id);
      setActiveRevisionNo(data.revision_no);
      setSaveStatus('saved');
      setAutosaveDraft(null);
      try {
        localStorage.removeItem(AUTOSAVE_LS_KEY);
      } catch {
        // ignore
      }
      fetch('/api/autosave', { method: 'DELETE' }).catch(() => {});
      return data;
    } catch (err) {
      setSaveStatus('dirty');
      const msg = formatNetworkError(err, 'Proje kaydedilemedi.');
      setError(msg);
      throw new Error(msg);
    }
  };

  const handleLoadProjectRecord = (record) => {
    evalAbortRef.current?.abort();
    const p = record?.payload || {};
    const mode = p.workspaceMode === 'audit' ? 'audit' : 'planner';
    const loadedAuditProfile = p.auditProfile !== undefined ? p.auditProfile : mode === 'audit' ? p.profile || null : null;
    const loadedAuditPlan = p.auditPlan !== undefined ? p.auditPlan : mode === 'audit' ? p.plan || null : null;
    const loadedPlannerProfile = mode === 'audit' && p.auditProfile === undefined ? null : p.profile || null;
    const loadedPlannerPlan = mode === 'audit' && p.auditPlan === undefined ? null : p.plan || null;
    skipDirtyRef.current = true;
    setWorkspaceMode(mode);
    setProjectName(record?.name || p.projectName || loadedPlannerProfile?.project_name || 'Proje');
    setProfile(loadedPlannerProfile);
    setSheets(p.sheets || []);
    const wts = deriveDistinctWts(loadedPlannerProfile);
    setDistinctWts(wts);
    setWtDecisionConfirmed(true);
    setPolicy(p.policy || DEFAULT_POLICY);
    setPlan(loadedPlannerPlan);
    setLockedSplits(p.lockedSplits || []);
    setAuditPipeSpec(p.auditPipeSpec || DEFAULT_AUDIT_PIPE_SPEC);
    setAuditSections(Array.isArray(p.auditSections) ? p.auditSections : []);
    setAuditWarnings(Array.isArray(p.auditWarnings) ? p.auditWarnings : []);
    setAuditProfile(loadedAuditProfile);
    setAuditPlan(loadedAuditPlan);
    setAuditStale(false);
    setPlanStale(false);
    setActiveProjectId(record?.id || null);
    setActiveRevisionNo(record?.revision_no || null);
    setSaveStatus('saved');
    setAutosaveDraft(null);
    setHistoryPast([]);
    setHistoryFuture([]);
    setSelectedSectionNo('all');
    setError('');
    if (mode === 'planner') {
      setStep(loadedPlannerPlan ? 3 : 2);
    }
  };

  const handleRestoreAutosave = () => {
    if (!isDraftablePayload(autosaveDraft?.payload)) return;
    evalAbortRef.current?.abort();
    const p = autosaveDraft.payload;
    const mode = p.workspaceMode === 'audit' ? 'audit' : 'planner';
    const loadedAuditProfile = p.auditProfile !== undefined ? p.auditProfile : mode === 'audit' ? p.profile || null : null;
    const loadedAuditPlan = p.auditPlan !== undefined ? p.auditPlan : mode === 'audit' ? p.plan || null : null;
    const loadedPlannerProfile = mode === 'audit' && p.auditProfile === undefined ? null : p.profile || null;
    const loadedPlannerPlan = mode === 'audit' && p.auditPlan === undefined ? null : p.plan || null;
    skipDirtyRef.current = true;
    setWorkspaceMode(mode);
    setProjectName(autosaveDraft.project_name || p.projectName || 'Taslak Proje');
    setProfile(loadedPlannerProfile);
    setSheets(p.sheets || []);
    setDistinctWts(deriveDistinctWts(loadedPlannerProfile));
    setWtDecisionConfirmed(true);
    setPolicy(p.policy || DEFAULT_POLICY);
    setPlan(loadedPlannerPlan);
    setLockedSplits(p.lockedSplits || []);
    setAuditPipeSpec(p.auditPipeSpec || DEFAULT_AUDIT_PIPE_SPEC);
    setAuditSections(Array.isArray(p.auditSections) ? p.auditSections : []);
    setAuditWarnings(Array.isArray(p.auditWarnings) ? p.auditWarnings : []);
    setAuditProfile(loadedAuditProfile);
    setAuditPlan(loadedAuditPlan);
    setAuditStale(false);
    setPlanStale(false);
    setSelectedSectionNo('all');
    setActiveProjectId(autosaveDraft.project_id || null);
    setActiveRevisionNo(null);
    setSaveStatus('dirty');
    setAutosaveDraft(null);
    setHistoryPast([]);
    setHistoryFuture([]);
    if (mode === 'planner') {
      setStep(loadedPlannerPlan ? 3 : 2);
    }
  };

  const handleDiscardAutosave = () => {
    setAutosaveDraft(null);
    try {
      localStorage.removeItem(AUTOSAVE_LS_KEY);
    } catch {
      // ignore
    }
    fetch('/api/autosave', { method: 'DELETE' }).catch(() => {});
  };

  const stopOcrJob = () => {
    if (ocrPollRef.current) {
      clearInterval(ocrPollRef.current);
      ocrPollRef.current = null;
    }
    setOcrJob(null);
    setOcrProgress(null);
    setOcrElapsedS(0);
  };

  /** Okuma isteği sürerken `/api/progress/{jobId}` yoklanır; süre sayacı her saniye güncellenir. */
  const startOcrJob = (fileCount) => {
    stopOcrJob();
    const jobId = newJobId();
    const startedAt = Date.now();
    setOcrJob({ jobId, fileCount, startedAt });
    setOcrProgress(null);
    setOcrElapsedS(0);
    ocrPollRef.current = setInterval(async () => {
      setOcrElapsedS((Date.now() - startedAt) / 1000);
      try {
        const r = await fetch(`/api/progress/${jobId}`);
        if (r.ok) setOcrProgress(await r.json());
      } catch {
        // geçici ağ hatası: bir sonraki yoklamada tekrar denenir
      }
    }, 700);
    return jobId;
  };

  useEffect(() => () => {
    if (ocrPollRef.current) clearInterval(ocrPollRef.current);
  }, []);

  const handleUploadAndParse = async () => {
    if (files.length === 0) {
      setError('Lütfen en az bir DWG, DXF, PDF, görsel veya Excel/CSV dosyası seçin.');
      return;
    }
    setBusy(true);
    setError('');
    const jobId = startOcrJob(files.length);
    try {
      const form = new FormData();
      form.append('project_name', projectName);
      form.append('job_id', jobId);
      files.forEach((f) => form.append('files', f));
      const resp = await fetch('/api/parse', { method: 'POST', body: form });
      const data = await resp.json().catch(() => null);
      if (!resp.ok) throw new Error(extractApiError(data, 'Pafta okunamadı.'));
      const wts = data.distinct_wall_thicknesses || [];
      setProfile(data.profile);
      setSheets(data.sheets || []);
      setDistinctWts(wts);
      setWtDecisionConfirmed(wts.length <= 1);
      setLockedSplits([]);
      setPlan(null);
      setPlanStale(false);
      setSelectedSectionNo('all');
      setActiveProjectId(null);
      setActiveRevisionNo(null);
      setHistoryPast([]);
      setHistoryFuture([]);
      setSaveStatus('dirty');
      setStep(2);
    } catch (err) {
      setError(formatNetworkError(err, 'Pafta okunamadı.'));
    } finally {
      stopOcrJob();
      setBusy(false);
    }
  };

  const handleLoadDemo = async () => {
    setBusy(true);
    setError('');
    try {
      const resp = await fetch('/api/demo-profile', { method: 'POST' });
      const data = await resp.json().catch(() => null);
      if (!resp.ok || !data?.profile) {
        throw new Error(extractApiError(data, 'Örnek profil yüklenemedi.'));
      }
      const wts = data.distinct_wall_thicknesses || [];
      setProfile(data.profile);
      if (data.profile.project_name) setProjectName(data.profile.project_name);
      setSheets(data.sheets || []);
      setDistinctWts(wts);
      setWtDecisionConfirmed(wts.length <= 1);
      setLockedSplits([]);
      setPlan(null);
      setPlanStale(false);
      setSelectedSectionNo('all');
      setActiveProjectId(null);
      setActiveRevisionNo(null);
      setHistoryPast([]);
      setHistoryFuture([]);
      setSaveStatus('dirty');
      setStep(2);
    } catch (err) {
      setError(formatNetworkError(err, 'Örnek profil yüklenemedi.'));
    } finally {
      setBusy(false);
    }
  };

  const handleAuditUploadFiles = async (pickedFiles, { append = false } = {}) => {
    if (!pickedFiles || pickedFiles.length === 0) return;
    setAuditParsing(true);
    setError('');
    const jobId = startOcrJob(pickedFiles.length);
    try {
      const form = new FormData();
      form.append('job_id', jobId);
      pickedFiles.forEach((f) => form.append('files', f));
      const resp = await fetch('/api/audit/parse-sections', { method: 'POST', body: form });
      const data = await resp.json().catch(() => null);
      if (!resp.ok) throw new Error(extractApiError(data, 'Bölüm paftaları okunamadı.'));

      const formattedSecs = (data.sections || []).map((s, i) => ({
        ...s,
        section_no: i + 1,
        start_kp_text: formatKp(s.start_kp_m),
        end_kp_text: formatKp(s.end_kp_m),
      }));

      if (append) {
        const merged = [...auditSections, ...formattedSecs].map((s, i) => ({
          ...s,
          section_no: i + 1,
        }));
        setAuditSections(merged);
      } else {
        setAuditSections(formattedSecs);
        setAuditPlan(null);
        setAuditProfile(null);
      }

      const meta = data.detected_metadata || {};
      setAuditPipeSpec((prev) => ({
        od_mm: meta.od_mm || prev.od_mm,
        default_wall_thickness_mm: meta.default_wall_thickness_mm || prev.default_wall_thickness_mm,
        smys_mpa: meta.smys_mpa || prev.smys_mpa,
        material_grade: meta.material_grade || prev.material_grade,
        design_pressure_bar: meta.design_pressure_bar || prev.design_pressure_bar,
        default_location_class: meta.default_location_class || prev.default_location_class,
      }));
      setAuditWarnings(data.warnings || []);
      setAuditStale(true);
      setSaveStatus('dirty');
    } catch (err) {
      setError(formatNetworkError(err, 'Bölüm paftaları okunamadı.'));
    } finally {
      stopOcrJob();
      setAuditParsing(false);
    }
  };

  const handleAuditEvaluate = async () => {
    if (auditSections.length === 0) {
      setError('Kontrol için en az bir test bölümü ekleyin.');
      return;
    }
    if (hasAuditErrors) {
      setError('Tablodaki hatalı test bölümü satırlarını düzeltmeden hidrolik kontrol başlatılamaz.');
      return;
    }
    setBusy(true);
    setError('');
    try {
      const cleanSections = auditSections.map((s, i) => ({
        section_no: i + 1,
        name: (s.name || '').trim() || `Bölüm ${i + 1}`,
        source_file: s.source_file || 'manuel',
        start_kp_m: Number(s.start_kp_m),
        end_kp_m: Number(s.end_kp_m),
        hs_m: Number(s.hs_m),
        he_m: Number(s.he_m),
        hmax_m: Number(s.hmax_m),
        hmin_m: Number(s.hmin_m),
        hmax_kp_m: s.hmax_kp_m ?? null,
        hmin_kp_m: s.hmin_kp_m ?? null,
        location_class: s.location_class ? Number(s.location_class) : null,
        wt_segments: (s.wt_segments || []).map((w) => ({
          start_kp_m: Number(w.start_kp_m),
          end_kp_m: Number(w.end_kp_m),
          wall_thickness_mm: Number(w.wall_thickness_mm),
          confidence: Number(w.confidence ?? 1.0),
        })),
        points: s.points || [],
        features: s.features || [],
        water_sources: s.water_sources || [],
        confidence: Number(s.confidence ?? 1.0),
        warnings: s.warnings || [],
        manual_override: Boolean(s.manual_override),
      }));

      const resp = await fetch('/api/audit/evaluate', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          project_name: projectName || 'Mevcut Bölüm Kontrolü',
          od_mm: Number(auditPipeSpec.od_mm),
          default_wall_thickness_mm: Number(auditPipeSpec.default_wall_thickness_mm),
          smys_mpa: Number(auditPipeSpec.smys_mpa),
          material_grade: auditPipeSpec.material_grade || 'API 5L X60',
          design_pressure_bar: Number(auditPipeSpec.design_pressure_bar),
          default_location_class: Number(auditPipeSpec.default_location_class),
          sections: cleanSections,
          policy,
        }),
      });
      const data = await resp.json().catch(() => null);
      if (!resp.ok) throw new Error(extractApiError(data, 'Bölüm kontrolü hesaplanamadı.'));
      setAuditProfile(data.profile);
      setAuditPlan(data.plan);
      setAuditStale(false);
      setSaveStatus('dirty');
    } catch (err) {
      setError(formatNetworkError(err, 'Bölüm kontrolü hesaplanamadı.'));
    } finally {
      setBusy(false);
    }
  };

  const runOptimize = async (customLocked = lockedSplits) => {
    if (!profile) return;
    evalAbortRef.current?.abort();
    setBusy(true);
    setError('');
    try {
      const nextPolicy = { ...policy, locked_split_kps: customLocked };
      const resp = await fetch('/api/optimize', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ profile, policy: nextPolicy }),
      });
      const data = await resp.json().catch(() => null);
      if (!resp.ok) throw new Error(extractApiError(data, 'Optimizasyon hatası.'));
      pushHistory();
      setPlan(data);
      setPlanStale(false);
      setSaveStatus('dirty');
      setStep(3);
    } catch (err) {
      setError(formatNetworkError(err, 'Optimizasyon hatası.'));
    } finally {
      setBusy(false);
    }
  };

  const evaluateSplits = async (splitKps, nextLocked = lockedSplits, rollbackSnap = null) => {
    if (!profile) return;
    if (evalAbortRef.current) {
      evalAbortRef.current.abort();
    }
    const ctrl = new AbortController();
    evalAbortRef.current = ctrl;
    try {
      const resp = await fetch('/api/evaluate', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        signal: ctrl.signal,
        body: JSON.stringify({
          profile,
          split_kps: splitKps,
          policy: { ...policy, locked_split_kps: nextLocked },
        }),
      });
      const data = await resp.json().catch(() => null);
      if (!resp.ok) {
        throw new Error(extractApiError(data, `Bölüm değerlendirme hatası (${resp.status})`));
      }
      setPlan(data);
      setPlanStale(false);
      setSaveStatus('dirty');
      setError('');
    } catch (err) {
      if (err?.name === 'AbortError') return;
      if (rollbackSnap) {
        setPlan(rollbackSnap.plan || null);
        setLockedSplits(rollbackSnap.lockedSplits || []);
      }
      setError(formatNetworkError(err, 'Bölüm sınırları güncellenemedi.'));
    }
  };

  const dragStartSnapRef = useRef(null);

  const handleDragSplit = (idx, newKp, commit) => {
    if (!plan) return;
    if (!dragStartSnapRef.current) {
      dragStartSnapRef.current = buildCurrentPayload();
    }
    const prevKp = plan.split_kps[idx];
    const prevNeighbor = plan.split_kps[idx - 1];
    const nextNeighbor = plan.split_kps[idx + 1];
    const pad = Math.min(50, Math.max(1, (nextNeighbor - prevNeighbor) * 0.25));
    const clamped = Math.max(prevNeighbor + pad, Math.min(nextNeighbor - pad, newKp));
    const nextSplits = [...plan.split_kps];
    nextSplits[idx] = clamped;

    // Update locked split KP if it was locked
    const nextLocked = lockedSplits.some((lk) => Math.abs(lk - prevKp) < 2)
      ? lockedSplits.map((lk) => (Math.abs(lk - prevKp) < 2 ? clamped : lk))
      : lockedSplits;
    if (nextLocked !== lockedSplits) {
      setLockedSplits(nextLocked);
    }

    setPlan({ ...plan, split_kps: nextSplits });
    if (commit) {
      const snap = dragStartSnapRef.current;
      if (snap) {
        setHistoryPast((prev) => [...prev.slice(-(MAX_HISTORY_STEPS - 1)), snap]);
        setHistoryFuture([]);
        dragStartSnapRef.current = null;
      }
      evaluateSplits(nextSplits, nextLocked, snap);
    }
  };

  const handleToggleLock = (kp) => {
    pushHistory();
    const exists = lockedSplits.some((lk) => Math.abs(lk - kp) < 2);
    const nextLocked = exists
      ? lockedSplits.filter((lk) => Math.abs(lk - kp) >= 2)
      : [...lockedSplits, kp].sort((a, b) => a - b);
    setLockedSplits(nextLocked);
    if (plan) {
      setPlan({ ...plan, locked_split_kps: nextLocked });
    }
    setSaveStatus('dirty');
  };

  const handleAddSplit = (kp) => {
    if (!plan) return;
    pushHistory();
    const exists = plan.split_kps.some((s) => Math.abs(s - kp) < 2);
    const nextSplits = exists
      ? plan.split_kps
      : [...plan.split_kps, kp].sort((a, b) => a - b);
    const nextLocked = lockedSplits.some((lk) => Math.abs(lk - kp) < 2)
      ? lockedSplits
      : [...lockedSplits, kp].sort((a, b) => a - b);
    setLockedSplits(nextLocked);
    evaluateSplits(nextSplits, nextLocked);
  };

  const handleAddSectionRange = (startKp, endKp) => {
    if (!plan || !profile) return;
    pushHistory();
    const minKp = profile.points?.[0]?.kp_m ?? plan.split_kps[0];
    const maxKp = profile.points?.[profile.points.length - 1]?.kp_m ?? plan.split_kps[plan.split_kps.length - 1];
    const toInsert = [startKp, endKp].filter(
      (kp) => kp > minKp + 1 && kp < maxKp - 1
    );
    if (toInsert.length === 0) {
      evaluateSplits(plan.split_kps, lockedSplits);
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
    evaluateSplits(nextSplits, nextLocked);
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
    setActiveProjectId(null);
    setActiveRevisionNo(null);
    setHistoryPast([]);
    setHistoryFuture([]);
    setSaveStatus('dirty');
    setError('');
    setStep(2);
  };

  const handleRemoveSplit = (kp) => {
    if (!plan) return;
    pushHistory();
    const nextSplits = plan.split_kps.filter((s) => Math.abs(s - kp) >= 2);
    const nextLocked = lockedSplits.filter((lk) => Math.abs(lk - kp) >= 2);
    setLockedSplits(nextLocked);
    evaluateSplits(nextSplits, nextLocked);
  };

  const appendSelectedFiles = (incomingList) => {
    const incoming = Array.from(incomingList || []);
    if (incoming.length === 0) return;
    const ignoredExts = new Set(['.dwl', '.dwl2', '.bak', '.ctb', '.stb', '.log', '.tmp', '.err', '.sv$']);
    const ignoredNames = new Set(['.ds_store', 'thumbs.db']);
    const dgnNames = [];
    const usable = [];

    incoming.forEach((f) => {
      const lowerName = (f.name || '').toLowerCase();
      const dotIdx = lowerName.lastIndexOf('.');
      const ext = dotIdx >= 0 ? lowerName.slice(dotIdx) : '';
      if (ignoredNames.has(lowerName) || ignoredExts.has(ext)) {
        return;
      }
      if (ext === '.dgn') {
        dgnNames.push(f.name);
        return;
      }
      usable.push(f);
    });

    if (dgnNames.length > 0) {
      setError(
        `MicroStation (.DGN) dosyaları doğrudan okunamaz (${dgnNames.slice(0, 3).join(', ')}${
          dgnNames.length > 3 ? ` +${dgnNames.length - 3}` : ''
        }). Lütfen MicroStation veya AutoCAD üzerinden .DWG ya da .DXF olarak dışa aktarıp yükleyin.`
      );
    }
    if (usable.length === 0) return;

    setFiles((prev) => {
      const seen = new Set(prev.map((f) => `${f.name}:${f.size}`));
      const merged = [...prev];
      usable.forEach((f) => {
        const key = `${f.name}:${f.size}`;
        if (!seen.has(key)) {
          seen.add(key);
          merged.push(f);
        }
      });
      return merged;
    });
  };

  const totalSelectedMb = (files.reduce((acc, f) => acc + (f.size || 0), 0) / (1024 * 1024)).toFixed(2);

  const stepsMeta = [
    { id: 1, label: 'Pafta Yükleme', done: Boolean(profile) },
    { id: 2, label: 'Doğrulama ve Kısıtlar', disabled: !profile, done: Boolean(plan) },
    { id: 3, label: 'Kesit ve Bölümler', disabled: !plan, done: Boolean(plan && step === 4) },
    { id: 4, label: 'Çıktı Merkezi', disabled: !plan, done: false },
  ];

  const sysCapabilities = [
    `v${health?.version || '1.5.1'}`,
    'Çevrimdışı',
    health?.dwg2dxf ? 'DWG' : null,
    health?.ocr_engine && health.ocr_engine !== 'none' ? `OCR:${health.ocr_engine}` : null,
  ].filter(Boolean).join(' · ');

  return (
    <>
      <div className="workbench-header-wrap">
        <header className="command-bar">
          <div className="brand-lockup">
            <img src="/favicon.svg" alt="HydroSection" className="brand-logo" />
            <h1 className="brand-title">HydroSection</h1>
            <span className="cmd-divider">|</span>
            <input
              type="text"
              className="cmd-project-input"
              aria-label="Aktif proje adı"
              value={projectName}
              onChange={(e) => {
                const nextName = e.target.value;
                setProjectName(nextName);
                if (profile) {
                  setProfile((prev) => (prev ? { ...prev, project_name: nextName } : prev));
                }
                if (plan) {
                  setPlan((prev) => (prev ? { ...prev, project_name: nextName } : prev));
                }
                if (canSaveProject) {
                  setSaveStatus('dirty');
                }
              }}
            />
            {canSaveProject && (
              <span className={`badge ${saveStatus === 'saved' ? 'ok' : 'warn'}`}>
                {saveStatus === 'saving'
                  ? 'Kaydediliyor...'
                  : saveStatus === 'saved'
                  ? `Kayıtlı${activeRevisionNo ? ` · Rev ${activeRevisionNo}` : ''}`
                  : 'Kaydedilmedi'}
              </span>
            )}
          </div>

          <div className="command-actions">
            {profile && (
              <>
                <button
                  type="button"
                  className="btn btn-sm"
                  disabled={historyPast.length === 0}
                  onClick={handleUndo}
                  title="Geri Al (Ctrl/Cmd+Z)"
                  aria-label="Geri Al"
                >
                  <Undo2 size={14} />
                </button>
                <button
                  type="button"
                  className="btn btn-sm"
                  disabled={historyFuture.length === 0}
                  onClick={handleRedo}
                  title="Yinele (Ctrl/Cmd+Shift+Z)"
                  aria-label="Yinele"
                >
                  <Redo2 size={14} />
                </button>
              </>
            )}
            <button
              type="button"
              className="btn btn-sm"
              onClick={() => setProjectsModalOpen(true)}
            >
              <FolderOpen size={14} />
              Projeler
            </button>
            {canSaveProject && (
              <button
                type="button"
                className="btn btn-sm"
                disabled={saveStatus === 'saving'}
                onClick={() => handleSaveProject('', false)}
                title="Projeyi yerel veritabanına kaydet"
              >
                <Save size={14} />
                {activeProjectId ? 'Revizyon Kaydet' : 'Kaydet'}
              </button>
            )}
            <button
              type="button"
              className="btn btn-sm"
              onClick={() => setUpdateModalOpen(true)}
              title="Sürüm ve güncelleme kontrolü"
            >
              <RefreshCw size={13} />
              Güncelleme
            </button>
            <span className="cmd-divider">|</span>
            <span className="sys-status-text">{sysCapabilities}</span>
          </div>
        </header>

        <div className="workflow-strip-bg">
          <div className="workflow-strip">
            <div style={{ display: 'flex', alignItems: 'center', gap: 14, flexWrap: 'wrap' }}>
              <div className="mode-switch" role="tablist" aria-label="Çalışma Modu">
                <button
                  type="button"
                  role="tab"
                  aria-selected={workspaceMode === 'planner'}
                  className={`mode-switch-btn ${workspaceMode === 'planner' ? 'active' : ''}`}
                  onClick={() => {
                    setWorkspaceMode('planner');
                    setError('');
                  }}
                >
                  <Activity size={13} />
                  Yeni Bölümleme Planı
                </button>
                <button
                  type="button"
                  role="tab"
                  aria-selected={workspaceMode === 'audit'}
                  className={`mode-switch-btn ${workspaceMode === 'audit' ? 'active' : ''}`}
                  onClick={() => {
                    setWorkspaceMode('audit');
                    setError('');
                  }}
                >
                  <ClipboardCheck size={13} />
                  Mevcut Test Bölümü Kontrol
                </button>
              </div>

              {workspaceMode === 'planner' && (
                <nav className="stepper" aria-label="İş akışı adımları">
                  {stepsMeta.map((s, idx) => (
                    <React.Fragment key={s.id}>
                      {idx > 0 && <ChevronRight size={14} className="step-chevron" aria-hidden="true" />}
                      <button
                        type="button"
                        disabled={s.disabled}
                        className={`step-btn ${step === s.id ? 'active' : ''} ${s.done && step !== s.id ? 'done' : ''}`}
                        onClick={() => setStep(s.id)}
                      >
                        <span className="step-num">{s.id}</span>
                        <span>{s.label}</span>
                      </button>
                    </React.Fragment>
                  ))}
                </nav>
              )}
            </div>

            <div className="toolbar">
              {workspaceMode === 'planner' && step === 1 && (
                <button
                  type="button"
                  className="btn btn-primary btn-sm"
                  onClick={handleUploadAndParse}
                  disabled={busy || files.length === 0}
                >
                  <span>{busy ? 'Paftalar Okunuyor...' : 'Paftaları Oku ve Birleştir'}</span>
                  <ChevronRight size={14} />
                </button>
              )}
              {workspaceMode === 'planner' && step === 2 && profile && (
                <button
                  type="button"
                  className="btn btn-primary btn-sm"
                  onClick={() => runOptimize(lockedSplits)}
                  disabled={busy || needsWtConfirmation}
                  title={needsWtConfirmation ? 'Önce çoklu et kalınlığı stratejisini seçin' : undefined}
                >
                  <span>{busy ? 'Hesaplanıyor...' : 'Bölümleri Hesapla'}</span>
                  <ChevronRight size={14} />
                </button>
              )}
              {workspaceMode === 'planner' && step === 3 && plan && (
                <button
                  type="button"
                  className="btn btn-primary btn-sm"
                  onClick={() => setStep(4)}
                >
                  <span>Çıktı Merkezine Geç</span>
                  <ChevronRight size={14} />
                </button>
              )}
              {workspaceMode === 'audit' && auditSections.length > 0 && (
                <button
                  type="button"
                  className="btn btn-primary btn-sm"
                  onClick={handleAuditEvaluate}
                  disabled={busy || auditParsing || hasAuditErrors}
                  title={hasAuditErrors ? 'Önce tablodaki satır hatalarını düzeltin' : undefined}
                >
                  <Activity size={14} />
                  <span>{busy ? 'Hesaplanıyor...' : 'Hidrolik Kontrolü Hesapla'}</span>
                </button>
              )}
            </div>
          </div>
        </div>
      </div>

      <main className="app-shell">
        {workspaceMode === 'planner' && error && (
          <div className="alert-card danger" style={{ marginBottom: 12 }}>
            <AlertCircle size={17} />
            <span>{error}</span>
          </div>
        )}

        {(workspaceMode === 'audit' || step === 1) && autosaveDraft && (
          <div className="alert-card warning" style={{ marginBottom: 12 }}>
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 12, flexWrap: 'wrap' }}>
              <div>
                <strong>Kaydedilmemiş taslak bulundu:</strong>{' '}
                <span>{autosaveDraft.project_name}</span>
                {autosaveDraft.updated_at && (
                  <span className="num" style={{ marginLeft: 8, fontSize: '0.78rem', opacity: 0.85 }}>
                    ({new Date(autosaveDraft.updated_at).toLocaleString('tr-TR')})
                  </span>
                )}
              </div>
              <div className="toolbar">
                <button type="button" className="btn btn-primary btn-sm" onClick={handleRestoreAutosave}>
                  <RotateCcw size={13} />
                  Taslağı Yükle
                </button>
                <button type="button" className="btn btn-outline btn-sm" onClick={handleDiscardAutosave}>
                  Sil
                </button>
              </div>
            </div>
          </div>
        )}

        {workspaceMode === 'audit' && (
          <ExistingSectionAudit
            projectName={projectName}
            pipeSpec={auditPipeSpec}
            sections={auditSections}
            policy={policy}
            profile={auditProfile}
            plan={auditPlan}
            parseWarnings={auditWarnings}
            onPipeSpecChange={(nextSpec) => {
              setAuditPipeSpec(nextSpec);
              setAuditStale(Boolean(auditPlan));
              if (auditSections.length > 0 || auditProfile) setSaveStatus('dirty');
            }}
            onSectionsChange={(nextSecs) => {
              setAuditSections(nextSecs);
              setAuditStale(Boolean(auditPlan));
              if (nextSecs.length > 0 || auditProfile) setSaveStatus('dirty');
            }}
            onPolicyChange={(nextPolicy) => {
              setPolicy(nextPolicy);
              setAuditStale(Boolean(auditPlan));
              if (auditSections.length > 0 || auditProfile) setSaveStatus('dirty');
            }}
            onEvaluate={handleAuditEvaluate}
            onUploadFiles={handleAuditUploadFiles}
            busy={busy}
            parsing={auditParsing}
            progressPanel={
              ocrJob ? (
                <OcrProgressPanel progress={ocrProgress} elapsedS={ocrElapsedS} fileCount={ocrJob.fileCount} />
              ) : null
            }
            auditStale={auditStale}
            error={error}
          />
        )}

        {workspaceMode === 'planner' && step === 1 && (
          <div className="layout-upload">
            <div className="card">
              <div className="card-header">
                <h2>Plan–profil paftaları</h2>
                <span className="num" style={{ fontSize: '0.76rem', color: 'var(--muted)' }}>
                  Maks. 500 dosya · 512 MB/dosya · 2 GB toplam
                </span>
              </div>

              <label
                className={`dropzone ${dragOver ? 'drag-over' : ''}`}
                onDragOver={(e) => {
                  e.preventDefault();
                  setDragOver(true);
                }}
                onDragLeave={() => setDragOver(false)}
                onDrop={(e) => {
                  e.preventDefault();
                  setDragOver(false);
                  appendSelectedFiles(e.dataTransfer?.files);
                }}
              >
                <Upload size={26} style={{ color: 'var(--primary)' }} />
                <strong>Paftaları buraya bırakın veya dosya seçin</strong>
                <span style={{ fontSize: '0.8rem', color: 'var(--muted)' }}>
                  DWG, DXF, PDF (vektörel/taranmış), PNG, JPG, TIFF, XLSX, XLSM, XLS, CSV, TSV, TXT, NCN, KML, KMZ, GeoJSON, GPX, LandXML
                </span>
                <input
                  type="file"
                  multiple
                  accept=".dwg,.dxf,.pdf,.png,.jpg,.jpeg,.tif,.tiff,.bmp,.webp,.xlsx,.xlsm,.xls,.csv,.tsv,.txt,.ncn,.kml,.kmz,.geojson,.gpx,.xml"
                  onChange={(e) => {
                    appendSelectedFiles(e.target.files);
                    e.target.value = '';
                  }}
                />
              </label>

              {files.length > 0 && (
                <div style={{ marginTop: 12 }}>
                  <div className="card-header" style={{ marginBottom: 6 }}>
                    <span style={{ fontSize: '0.82rem', fontWeight: 600 }}>
                      Seçilen paftalar (<span className="num">{files.length}</span> dosya · <span className="num">{totalSelectedMb} MB</span>)
                    </span>
                    <button
                      type="button"
                      className="btn btn-outline btn-sm"
                      onClick={() => setFiles([])}
                    >
                      Listeyi Temizle
                    </button>
                  </div>
                  <div className="table-scroll-fixed" style={{ maxHeight: 220 }}>
                    <table className="data-table">
                      <thead>
                        <tr>
                          <th>Dosya Adı</th>
                          <th className="num text-right">Boyut</th>
                          <th style={{ width: 38 }}></th>
                        </tr>
                      </thead>
                      <tbody>
                        {files.map((f, i) => (
                          <tr key={`${f.name}-${f.size}-${i}`}>
                            <td>{f.name}</td>
                            <td className="num text-right">{(f.size / 1024).toFixed(1)} KB</td>
                            <td className="text-right">
                              <button
                                type="button"
                                className="icon-btn danger"
                                aria-label={`${f.name} dosyasını kaldır`}
                                onClick={() => setFiles((prev) => prev.filter((_, idx) => idx !== i))}
                              >
                                <X size={13} />
                              </button>
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </div>
              )}
            </div>

            <div className="stack">
              <div className="card">
                <h2>Proje tanımı</h2>
                <div className="form-grid" style={{ gridTemplateColumns: '1fr', marginBottom: 10 }}>
                  <label>
                    <span>Proje Adı</span>
                    <input
                      type="text"
                      value={projectName}
                      onChange={(e) => {
                        setProjectName(e.target.value);
                        if (profile) setSaveStatus('dirty');
                      }}
                    />
                  </label>
                </div>
                <button
                  type="button"
                  className="btn btn-primary"
                  style={{ width: '100%' }}
                  onClick={handleUploadAndParse}
                  disabled={busy || files.length === 0}
                >
                  {busy ? 'Paftalar Okunuyor...' : 'Paftaları Oku ve Birleştir'}
                </button>
                {ocrJob && workspaceMode === 'planner' && (
                  <OcrProgressPanel progress={ocrProgress} elapsedS={ocrElapsedS} fileCount={ocrJob.fileCount} />
                )}
              </div>

              <div className="card">
                <h2>Hızlı başlangıç</h2>
                <p className="muted">
                  Kayıtlı projelerinizi açabilir, manuel KP–kot profili girebilir veya örnek veri setini inceleyebilirsiniz.
                </p>
                <div className="stack" style={{ gap: 8 }}>
                  <button
                    type="button"
                    className="btn btn-outline"
                    style={{ justifyContent: 'flex-start' }}
                    onClick={() => setProjectsModalOpen(true)}
                    disabled={busy}
                  >
                    <FolderOpen size={15} />
                    Kayıtlı Projelerden Aç
                  </button>
                  <button
                    type="button"
                    className="btn btn-outline"
                    style={{ justifyContent: 'flex-start' }}
                    onClick={handleCreateManualProfile}
                    disabled={busy}
                  >
                    <Sliders size={15} />
                    Sıfırdan Manuel Profil Oluştur
                  </button>
                  <button
                    type="button"
                    className="btn btn-outline"
                    style={{ justifyContent: 'flex-start' }}
                    onClick={handleLoadDemo}
                    disabled={busy}
                  >
                    <Activity size={15} />
                    Örnek 16&quot; Çoklu-WT Hattı Yükle
                  </button>
                </div>
              </div>
            </div>
          </div>
        )}

        {workspaceMode === 'planner' && step === 2 && profile && (
          <ValidationPanel
            profile={profile}
            sheets={sheets}
            policy={policy}
            distinctWts={distinctWts}
            wtDecisionConfirmed={wtDecisionConfirmed}
            onConfirmWtDecision={() => setWtDecisionConfirmed(true)}
            preview3dNode={
              <Suspense fallback={<div className="card">3D sahne yükleniyor...</div>}>
                <Pipeline3DViewer profile={profile} policy={policy} mode="profile" />
              </Suspense>
            }
            onProfileChange={(nextProf) => {
              pushHistory();
              setProfile(nextProf);
              if (nextProf.project_name && nextProf.project_name !== projectName) {
                setProjectName(nextProf.project_name);
              }
              const nextWts = deriveDistinctWts(nextProf);
              if (nextWts.length > 1 && distinctWts.length <= 1) {
                setWtDecisionConfirmed(false);
              }
              setDistinctWts(nextWts);
              if (plan) setPlanStale(true);
              setSaveStatus('dirty');
            }}
            onPolicyChange={(nextPolicy) => {
              pushHistory();
              setPolicy(nextPolicy);
              if (plan) setPlanStale(true);
              setSaveStatus('dirty');
            }}
            onOptimize={() => runOptimize(lockedSplits)}
            busy={busy}
          />
        )}

        {workspaceMode === 'planner' && step === 3 && plan && (
          <div className="stack">
            {planStale && (
              <div className="alert-card warning">
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 12, flexWrap: 'wrap' }}>
                  <span>
                    <strong>Plan güncel değil:</strong> Boru veya kısıt parametreleri değişti. Çıktı almadan önce bölümleri yeniden hesaplayın.
                  </span>
                  <button type="button" className="btn btn-primary btn-sm" disabled={busy} onClick={() => runOptimize(lockedSplits)}>
                    Planı Güncelle
                  </button>
                </div>
              </div>
            )}

            <div className="summary-strip">
              <div className="summary-metrics">
                <span>Bölüm: <strong>{plan.section_count}</strong></span>
                <span className="cmd-divider">|</span>
                <span>Uzunluk: <strong>{fmtNum(plan.total_length_m / 1000, 2)} km</strong></span>
                <span className="cmd-divider">|</span>
                <span>
                  Toplam / Net Su: <strong>{fmtNum(plan.total_volume_m3, 1)}</strong> /{' '}
                  <strong>{fmtNum(plan.net_water_demand_m3 || plan.total_volume_m3, 1)} m³</strong>
                </span>
                <span className="cmd-divider">|</span>
                <span className={`pill ${plan.feasible_all ? 'pass' : 'fail'}`}>
                  {plan.feasible_all ? <CheckCircle2 size={13} /> : <AlertCircle size={13} />}
                  {plan.feasible_all ? 'Tümü Uygun (NGTL 5007)' : 'Sınır Aşımı Var'}
                </span>
              </div>

              <div className="preset-row" role="tablist" aria-label="Görünüm modu">
                {[
                  { id: '2d', label: '2D Kesit ve Basınç Zarfı' },
                  { id: '3d', label: '3D Arazi ve Kanal' },
                  { id: 'split', label: '2D + 3D Birlikte' },
                ].map((vm) => (
                  <button
                    key={vm.id}
                    type="button"
                    className={`preset-chip ${step3ViewMode === vm.id ? 'active' : ''}`}
                    style={{ fontFamily: 'var(--font-sans)', height: 28, padding: '0 10px' }}
                    onClick={() => setStep3ViewMode(vm.id)}
                  >
                    {vm.label}
                  </button>
                ))}
              </div>
            </div>

            {(step3ViewMode === '3d' || step3ViewMode === 'split') && (
              <Suspense fallback={<div className="card">3D sahne yükleniyor...</div>}>
                <Pipeline3DViewer
                  profile={profile}
                  plan={plan}
                  policy={policy}
                  lockedSplits={lockedSplits}
                  mode="sections"
                  selectedSectionNo={selectedSectionNo}
                  onSelectSectionNo={setSelectedSectionNo}
                  hoveredKp={hoveredKp}
                  onHoverKp={setHoveredKp}
                />
              </Suspense>
            )}

            {(step3ViewMode === '2d' || step3ViewMode === 'split') && (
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
            )}

            <div className="card">
              <div className="card-header">
                <h2>Test bölümleri hesap özeti (NGTL 5007)</h2>
                {selectedSectionNo !== 'all' && (
                  <button type="button" className="btn btn-outline btn-sm" onClick={() => setSelectedSectionNo('all')}>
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
                      <th className="num text-right">Kot Min / Max (m)</th>
                      <th className="num text-right">Pmin (bar)</th>
                      <th className="num text-right">Pmax (bar)</th>
                      <th className="num text-right">Pbaş / Pbit (bar)</th>
                      <th className="num text-right">Başlık 1.33× (bar)</th>
                      <th className="num text-right">Vp (m³/bar)</th>
                      <th className="num text-right">dP/dT (bar/°C)</th>
                      <th className="num text-right">Limit WT (mm)</th>
                      <th className="num text-right">%SMYS</th>
                      <th className="num text-right">Prob</th>
                      <th>Durum</th>
                    </tr>
                  </thead>
                  <tbody>
                    {plan.sections.map((s) => {
                      const isSel = selectedSectionNo !== 'all' && Number(selectedSectionNo) === s.section_no;
                      const reasons = s.infeasibility_causes || s.infeasible_reasons || [];
                      return (
                        <React.Fragment key={s.section_no}>
                          <tr
                            className={`${isSel ? 'row-selected' : ''} ${!s.feasible ? 'row-violation' : ''}`}
                            style={{ cursor: 'pointer' }}
                            onClick={() =>
                              setSelectedSectionNo(selectedSectionNo === String(s.section_no) ? 'all' : String(s.section_no))
                            }
                          >
                            <td><strong>{s.label}</strong></td>
                            <td className="num">{s.start_kp_formatted} – {s.end_kp_formatted}</td>
                            <td className="num text-right">{fmtNum(s.length_m, 1)}</td>
                            <td className="num text-right">{fmtNum(s.volume_m3, 1)}</td>
                            <td className="num text-right">{fmtNum(s.min_elevation_m, 1)} / {fmtNum(s.max_elevation_m, 1)}</td>
                            <td className="num text-right">{fmtNum(s.p_min_bar, 2)}</td>
                            <td className="num text-right">{fmtNum(s.p_max_bar, 2)}</td>
                            <td className="num text-right">{fmtNum(s.p_start_bar, 2)} / {fmtNum(s.p_end_bar, 2)}</td>
                            <td className="num text-right">{fmtNum(s.header_rating_bar, 1)}</td>
                            <td className="num text-right">{fmtNum(s.vp_m3_per_bar, 3)}</td>
                            <td className="num text-right">{fmtNum(s.dp_dt_bar_per_c, 2)}</td>
                            <td className="num text-right">{fmtNum(s.limiting_wt_mm, 2)}</td>
                            <td className="num text-right">%{fmtNum(s.smys_utilization_pct, 1)}</td>
                            <td className="num text-right">{s.probes.length}</td>
                            <td>
                              {s.feasible ? (
                                <span className="pill pass"><CheckCircle2 size={13} /> Uygun</span>
                              ) : (
                                <span className="pill fail"><AlertCircle size={13} /> Aşım</span>
                              )}
                            </td>
                          </tr>
                          {!s.feasible && reasons.length > 0 && (
                            <tr className="violation-detail-row">
                              <td colSpan={15}>
                                <strong>{s.label} Sınır Aşımı:</strong> {reasons.join(' · ')}
                              </td>
                            </tr>
                          )}
                        </React.Fragment>
                      );
                    })}
                  </tbody>
                </table>
              </div>
              <div className="action-bar">
                <button type="button" className="btn btn-outline" onClick={() => setStep(2)}>
                  Kısıtlara Dön
                </button>
                <button type="button" className="btn btn-primary" onClick={() => setStep(4)}>
                  Çıktı Merkezine Geç
                </button>
              </div>
            </div>
          </div>
        )}

        {workspaceMode === 'planner' && step === 4 && plan && (
          <div className="stack">
            {planStale && (
              <div className="alert-card warning">
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 12, flexWrap: 'wrap' }}>
                  <span>
                    <strong>Plan güncel değil:</strong> Adım 2&apos;deki profil veya kısıt değişiklikleri mevcut plana henüz uygulanmadı.
                  </span>
                  <button type="button" className="btn btn-primary btn-sm" disabled={busy} onClick={() => runOptimize(lockedSplits)}>
                    Planı Güncelle
                  </button>
                </div>
              </div>
            )}
            <ExportPanel profile={profile} plan={plan} />
            <div className="action-bar">
              <button type="button" className="btn btn-outline" onClick={() => setStep(3)}>
                Kesit ve Bölümlere Dön
              </button>
            </div>
          </div>
        )}

        <UpdateModal
          open={updateModalOpen}
          onClose={() => setUpdateModalOpen(false)}
          currentVersion={health?.version || '1.5.1'}
        />

        <ProjectsModal
          open={projectsModalOpen}
          onClose={() => setProjectsModalOpen(false)}
          activeProjectId={activeProjectId}
          activeProjectName={projectName}
          hasProfile={canSaveProject}
          onSaveProject={handleSaveProject}
          onLoadRecord={handleLoadProjectRecord}
          onDeletedActive={() => {
            setActiveProjectId(null);
            setActiveRevisionNo(null);
            setSaveStatus(canSaveProject ? 'dirty' : 'idle');
          }}
        />
      </main>
    </>
  );
}
