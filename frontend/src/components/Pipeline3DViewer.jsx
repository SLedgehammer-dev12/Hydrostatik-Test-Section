import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import * as THREE from 'three';
import { OrbitControls } from 'three/examples/jsm/controls/OrbitControls.js';
import {
  Box,
  RotateCcw,
  Eye,
  Thermometer,
  Camera,
  Tag,
  Compass,
  Ruler,
  Maximize2,
  Minimize2,
  Gauge,
  X,
  Video,
  Square,
  Play,
  Pause,
  Image as ImageIcon,
} from 'lucide-react';
import { fmtNum, formatKp, parseKpInput, SECTION_COLORS, smysColorForPct } from '../utils/formatters.js';
import {
  buildTerrainAndTrench,
  computeTrenchLevels,
  createEarthTextures,
  updateEarthTexturesRepeat,
} from '../utils/terrain3d.js';
import { buildFeature3D, createLabelSprite } from '../utils/features3d.js';

const WT_COLORS = ['#0369a1', '#0f766e', '#b45309', '#7c3aed', '#be185d'];

function interpolateElevAt(points, kp, usePipe = true) {
  if (!points || points.length === 0) return 0;
  const val = (p) => (usePipe ? (p.pipe_elev_m ?? p.ground_elev_m) : p.ground_elev_m);
  if (kp <= points[0].kp_m) return val(points[0]);
  if (kp >= points[points.length - 1].kp_m) return val(points[points.length - 1]);
  let lo = 0;
  let hi = points.length - 1;
  while (lo + 1 < hi) {
    const mid = (lo + hi) >> 1;
    if (points[mid].kp_m <= kp) lo = mid;
    else hi = mid;
  }
  const p0 = points[lo];
  const p1 = points[hi];
  const span = p1.kp_m - p0.kp_m;
  if (span <= 1e-6) return val(p0);
  const frac = (kp - p0.kp_m) / span;
  return val(p0) + frac * (val(p1) - val(p0));
}

function interpolatePlanAt(points, kp) {
  if (!points || points.length === 0) return { planX: 0, planZ: 0 };
  const hasAny = points.some((p) => p.plan_x_m != null && p.plan_z_m != null);
  if (!hasAny) return { planX: kp, planZ: 0 };
  const getX = (p) => p.plan_x_m ?? p.kp_m;
  const getZ = (p) => p.plan_z_m ?? 0;
  if (kp <= points[0].kp_m) return { planX: getX(points[0]), planZ: getZ(points[0]) };
  const last = points[points.length - 1];
  if (kp >= last.kp_m) return { planX: getX(last), planZ: getZ(last) };
  let lo = 0;
  let hi = points.length - 1;
  while (lo + 1 < hi) {
    const mid = (lo + hi) >> 1;
    if (points[mid].kp_m <= kp) lo = mid;
    else hi = mid;
  }
  const p0 = points[lo];
  const p1 = points[hi];
  const span = p1.kp_m - p0.kp_m;
  if (span <= 1e-6) return { planX: getX(p0), planZ: getZ(p0) };
  const frac = (kp - p0.kp_m) / span;
  return {
    planX: getX(p0) + frac * (getX(p1) - getX(p0)),
    planZ: getZ(p0) + frac * (getZ(p1) - getZ(p0)),
  };
}

function sliceSegmentPoints(points, startKp, endKp) {
  const res = [[startKp, interpolateElevAt(points, startKp, true)]];
  for (const pt of points) {
    if (pt.kp_m > startKp + 1 && pt.kp_m < endKp - 1) {
      res.push([pt.kp_m, pt.pipe_elev_m ?? pt.ground_elev_m]);
    }
  }
  res.push([endKp, interpolateElevAt(points, endKp, true)]);
  return res;
}

function adaptiveSamplePoints(viewPoints, targetCount, importantKps = [], denseWindowCenter = null, denseRadiusM = 500) {
  if (viewPoints.length <= targetCount && denseWindowCenter === null) return viewPoints;
  const keepIdx = new Set([0, viewPoints.length - 1]);
  const step = Math.max(1, Math.floor(viewPoints.length / targetCount));
  for (let i = 0; i < viewPoints.length; i++) {
    if (i % step === 0) keepIdx.add(i);
    if (denseWindowCenter !== null && Math.abs(viewPoints[i].kp_m - denseWindowCenter) <= denseRadiusM) {
      keepIdx.add(i);
    }
    if (i > 0 && i < viewPoints.length - 1) {
      const ePrev = viewPoints[i - 1].ground_elev_m;
      const eCur = viewPoints[i].ground_elev_m;
      const eNext = viewPoints[i + 1].ground_elev_m;
      if ((eCur > ePrev && eCur > eNext) || (eCur < ePrev && eCur < eNext)) {
        keepIdx.add(i);
      }
    }
  }
  // Also retain nearest point to every crossing, split boundary, and curve endpoint
  for (const tk of importantKps) {
    if (!Number.isFinite(tk)) continue;
    let lo = 0;
    let hi = viewPoints.length - 1;
    while (lo + 1 < hi) {
      const mid = (lo + hi) >> 1;
      if (viewPoints[mid].kp_m <= tk) lo = mid;
      else hi = mid;
    }
    const best = Math.abs(viewPoints[lo].kp_m - tk) <= Math.abs(viewPoints[hi].kp_m - tk) ? lo : hi;
    keepIdx.add(best);
  }
  return Array.from(keepIdx)
    .sort((a, b) => a - b)
    .map((idx) => viewPoints[idx]);
}

function computeLocalStressAt(sec, kp, pipeElev, profile, policy) {
  if (!sec) return null;
  const elevSpan = sec.max_elevation_m - sec.min_elevation_m;
  const headFactor =
    elevSpan > 0.05 && sec.hydraulic_span_bar > 0
      ? sec.hydraulic_span_bar / elevSpan
      : 0.0980665;
  const pLocal = sec.p_min_bar + Math.max(0, sec.max_elevation_m - pipeElev) * headFactor;
  const wtList = sec.wt_breakdown || [];
  let wt = sec.limiting_wt_mm;
  let od = sec.limiting_od_mm || profile?.od_mm || 406.4;
  let smys = sec.limiting_smys_mpa || profile?.smys_mpa || 415.0;
  const useLocalWt = Boolean(policy?.local_smys_check || policy?.split_on_wt_change);
  if (useLocalWt && wtList.length > 0) {
    const seg = wtList.find((w) => kp >= w.start_kp_m - 0.5 && kp <= w.end_kp_m + 0.5);
    if (seg) {
      wt = seg.wall_thickness_mm;
      od = seg.od_mm || od;
      smys = seg.smys_mpa || smys;
    }
  }
  // Hoop stress sigma_h (MPa) = P(bar) * 0.1 * D(mm) / (2 * t(mm))
  const hoopMpa = (0.1 * pLocal * od) / Math.max(2 * wt, 0.2);
  const smysPct = smys > 0 ? (hoopMpa / smys) * 100 : 0;
  return { pLocal, hoopMpa, smysPct, wt, od, smys };
}

function disposeObjectSubtree(obj) {
  if (!obj) return;
  obj.traverse((child) => {
    if (child.isInstancedMesh && typeof child.dispose === 'function') {
      child.dispose();
    }
    if (child.geometry && typeof child.geometry.dispose === 'function') {
      child.geometry.dispose();
    }
    const mats = Array.isArray(child.material) ? child.material : child.material ? [child.material] : [];
    mats.forEach((m) => {
      if (m && typeof m.dispose === 'function') m.dispose();
    });
  });
}

export default function Pipeline3DViewer({
  profile,
  plan = null,
  policy = null,
  lockedSplits = [],
  mode = 'profile', // 'profile' | 'sections'
  selectedSectionNo = null,
  onSelectSectionNo = null,
  hoveredKp = null,
  onHoverKp = null,
}) {
  const mountRef = useRef(null);
  const engineRef = useRef(null);
  const prevTrueKpRef = useRef(null);
  const lastSceneKeyRef = useRef('');
  const recorderRef = useRef(null);
  const recordedChunksRef = useRef([]);
  const recordTimerRef = useRef(null);
  const tourRafRef = useRef(0);
  const tourProgressRef = useRef(0);

  const [internalFocusNo, setInternalFocusNo] = useState('all');
  const focusSectionNo = selectedSectionNo !== null ? selectedSectionNo : internalFocusNo;
  const setFocusSection = useCallback(
    (next) => {
      if (onSelectSectionNo) onSelectSectionNo(next);
      else setInternalFocusNo(next);
    },
    [onSelectSectionNo]
  );

  const [isFullscreen, setIsFullscreen] = useState(false);
  const [scaleMode, setScaleMode] = useState('schematic'); // 'schematic' | 'true_1_1'
  const [axisMode, setAxisMode] = useState('3d_curved'); // '3d_curved' | 'straight'
  const [pipeColorMode, setPipeColorMode] = useState('sections'); // 'sections' | 'smys' | 'wt'
  const [trueScaleKp, setTrueScaleKp] = useState(0);
  const [manualKpText, setManualKpText] = useState('0+000');
  const [horizontalScale, setHorizontalScale] = useState(2.5);
  const [verticalExag, setVerticalExag] = useState(6);
  const [trenchMode, setTrenchMode] = useState('open_trench'); // 'open_trench' | 'cutaway' | 'xray'
  const [cameraPreset, setCameraPreset] = useState('overview'); // 'overview' | 'trench' | 'side'
  const [showTerrain, setShowTerrain] = useState(true);
  const [showProbes, setShowProbes] = useState(true);
  const [showFeatureLabels, setShowFeatureLabels] = useState(true);
  const [inspectedPoint, setInspectedPoint] = useState(null);
  const [webglError, setWebglError] = useState('');
  const [isRecording, setIsRecording] = useState(false);
  const [recordSeconds, setRecordSeconds] = useState(0);
  const [isTourPlaying, setIsTourPlaying] = useState(false);
  const [tourSpeed, setTourSpeed] = useState(1);
  const [captureNotice, setCaptureNotice] = useState('');

  const points = useMemo(
    () => [...(profile?.points || [])].sort((a, b) => a.kp_m - b.kp_m),
    [profile]
  );

  const hasPlanCoords = useMemo(
    () => points.some((p) => p.plan_x_m != null && p.plan_z_m != null),
    [points]
  );
  const isTrueScale = scaleMode === 'true_1_1';
  const isCurved = axisMode === '3d_curved' && hasPlanCoords;
  const curveCount = useMemo(
    () => (profile?.horizontal_curves || []).filter((c) => (c.radius_m || 0) > 0).length,
    [profile?.horizontal_curves]
  );

  const sections = plan?.sections || [];
  const activeSection = useMemo(
    () => (focusSectionNo === 'all' ? null : sections.find((s) => s.section_no === Number(focusSectionNo)) || null),
    [focusSectionNo, sections]
  );

  useEffect(() => {
    if (focusSectionNo !== 'all' && !sections.some((s) => s.section_no === Number(focusSectionNo))) {
      setFocusSection('all');
    }
  }, [sections, focusSectionNo, setFocusSection]);

  const viewPoints = useMemo(() => {
    if (!activeSection || points.length < 2) return points;
    const sKp = activeSection.start_kp_m;
    const eKp = activeSection.end_kp_m;
    const startPlan = interpolatePlanAt(points, sKp);
    const endPlan = interpolatePlanAt(points, eKp);
    const sliced = [
      {
        kp_m: sKp,
        ground_elev_m: interpolateElevAt(points, sKp, false),
        pipe_elev_m: interpolateElevAt(points, sKp, true),
        plan_x_m: hasPlanCoords ? startPlan.planX : null,
        plan_z_m: hasPlanCoords ? startPlan.planZ : null,
      },
    ];
    for (const pt of points) {
      if (pt.kp_m > sKp + 0.5 && pt.kp_m < eKp - 0.5) {
        sliced.push(pt);
      }
    }
    sliced.push({
      kp_m: eKp,
      ground_elev_m: interpolateElevAt(points, eKp, false),
      pipe_elev_m: interpolateElevAt(points, eKp, true),
      plan_x_m: hasPlanCoords ? endPlan.planX : null,
      plan_z_m: hasPlanCoords ? endPlan.planZ : null,
    });
    return sliced;
  }, [points, activeSection, hasPlanCoords]);

  const viewFeatures = useMemo(() => {
    const feats = profile?.features || [];
    if (!activeSection) return feats;
    return feats.filter(
      (f) => f.kp_end_m >= activeSection.start_kp_m - 25 && f.kp_start_m <= activeSection.end_kp_m + 25
    );
  }, [profile?.features, activeSection]);

  const viewWaterSources = useMemo(() => {
    const wsList = profile?.water_sources || [];
    if (!activeSection) return wsList;
    return wsList.filter(
      (w) => w.kp_m >= activeSection.start_kp_m - 25 && w.kp_m <= activeSection.end_kp_m + 25
    );
  }, [profile?.water_sources, activeSection]);

  const viewCurves = useMemo(() => {
    const curves = profile?.horizontal_curves || [];
    if (!activeSection) return curves;
    return curves.filter(
      (c) => c.kp_m >= activeSection.start_kp_m - 25 && c.kp_m <= activeSection.end_kp_m + 25
    );
  }, [profile?.horizontal_curves, activeSection]);

  const sceneTransform = useMemo(() => {
    if (viewPoints.length < 2) {
      return {
        minKp: 0,
        maxKp: 1000,
        midKp: 500,
        midEl: 0,
        minEl: 0,
        maxEl: 100,
        spanKp: 1000,
        midPlanX: 500,
        midPlanZ: 0,
        worldScale: 0.02,
        vertScale: 0.01,
        effVerticalExag: 1,
      };
    }
    const minKp = viewPoints[0].kp_m;
    const maxKp = Math.max(viewPoints[viewPoints.length - 1].kp_m, minKp + 10);
    const spanKp = maxKp - minKp;
    const elevs = viewPoints.map((p) => p.ground_elev_m);
    const minEl = Math.min(...elevs);
    const maxEl = Math.max(...elevs);
    const midKp = 0.5 * (minKp + maxKp);
    const midEl = 0.5 * (minEl + maxEl);

    let midPlanX = midKp;
    let midPlanZ = 0;
    let horizSpan = spanKp;
    if (isCurved) {
      const pxs = viewPoints.map((p) => p.plan_x_m ?? p.kp_m);
      const pzs = viewPoints.map((p) => p.plan_z_m ?? 0);
      const minPX = Math.min(...pxs);
      const maxPX = Math.max(...pxs);
      const minPZ = Math.min(...pzs);
      const maxPZ = Math.max(...pzs);
      midPlanX = 0.5 * (minPX + maxPX);
      midPlanZ = 0.5 * (minPZ + maxPZ);
      horizSpan = Math.max(spanKp, maxPX - minPX, maxPZ - minPZ, 10);
    }

    const baseScale = 120.0 / Math.max(horizSpan, 10);
    const worldScale = isTrueScale ? 1.0 : baseScale * horizontalScale;
    const vertScale = isTrueScale ? 1.0 : 120.0 / spanKp;
    const effVerticalExag = isTrueScale ? 1.0 : verticalExag;
    return {
      minKp,
      maxKp,
      midKp,
      midEl,
      minEl,
      maxEl,
      spanKp,
      midPlanX,
      midPlanZ,
      worldScale,
      vertScale,
      effVerticalExag,
    };
  }, [viewPoints, horizontalScale, verticalExag, isTrueScale, isCurved]);

  useEffect(() => {
    setTrueScaleKp((prev) => {
      if (prev >= sceneTransform.minKp && prev <= sceneTransform.maxKp && prev !== null) return prev;
      return Math.round(sceneTransform.midKp);
    });
  }, [sceneTransform.minKp, sceneTransform.maxKp, sceneTransform.midKp]);

  const pipeRadius = useMemo(() => {
    const odM = (profile?.od_mm || 406.4) / 1000.0;
    if (isTrueScale) return odM * 0.5;
    return Math.min(0.58, Math.max(0.30, odM * 0.92));
  }, [profile?.od_mm, isTrueScale]);

  const toWorld = useCallback(
    (kp, elev) => {
      const { midKp, midEl, midPlanX, midPlanZ, worldScale, vertScale, effVerticalExag } = sceneTransform;
      const y = (elev - midEl) * vertScale * effVerticalExag;
      if (isCurved) {
        const { planX, planZ } = interpolatePlanAt(viewPoints, kp);
        return new THREE.Vector3((planX - midPlanX) * worldScale, y, -(planZ - midPlanZ) * worldScale);
      }
      return new THREE.Vector3((kp - midKp) * worldScale, y, 0);
    },
    [sceneTransform, isCurved, viewPoints]
  );

  const toPipeWorld = useCallback(
    (kp, pipeElevOverride = null) => {
      const groundEl = interpolateElevAt(viewPoints, kp, false);
      const rawPipeEl = pipeElevOverride !== null ? pipeElevOverride : interpolateElevAt(viewPoints, kp, true);
      const gW = toWorld(kp, groundEl);
      const pW = toWorld(kp, rawPipeEl);
      if (!showTerrain) return pW;
      const { seatedPipeY } = computeTrenchLevels(gW.y, pW.y, pipeRadius, isTrueScale);
      return new THREE.Vector3(pW.x, seatedPipeY, pW.z);
    },
    [viewPoints, toWorld, showTerrain, pipeRadius, isTrueScale]
  );

  const getTangentAt = useCallback(
    (kp) => {
      if (!isCurved || viewPoints.length < 2) return { x: 1, z: 0 };
      const eps = Math.min(25, Math.max(1, sceneTransform.spanKp * 0.002));
      const k0 = Math.max(sceneTransform.minKp, kp - eps);
      const k1 = Math.min(sceneTransform.maxKp, kp + eps);
      const p0 = toWorld(k0, 0);
      const p1 = toWorld(k1, 0);
      const dx = p1.x - p0.x;
      const dz = p1.z - p0.z;
      const len = Math.hypot(dx, dz);
      return len > 1e-6 ? { x: dx / len, z: dz / len } : { x: 1, z: 0 };
    },
    [isCurved, viewPoints, sceneTransform, toWorld]
  );

  const telemetry = useMemo(() => {
    if (!isTrueScale || viewPoints.length < 2) return null;
    const kp = Math.min(sceneTransform.maxKp, Math.max(sceneTransform.minKp, trueScaleKp));
    const gEl = interpolateElevAt(viewPoints, kp, false);
    const pEl = interpolateElevAt(viewPoints, kp, true);
    const coverM = Math.max(0, gEl - pEl);
    const gAhead = interpolateElevAt(viewPoints, Math.min(sceneTransform.maxKp, kp + 10), false);
    const gBehind = interpolateElevAt(viewPoints, Math.max(sceneTransform.minKp, kp - 10), false);
    const dK = Math.max(1, Math.min(sceneTransform.maxKp, kp + 10) - Math.max(sceneTransform.minKp, kp - 10));
    const slopePct = ((gAhead - gBehind) / dK) * 100;
    const sec = sections.find((s) => kp >= s.start_kp_m - 0.1 && kp <= s.end_kp_m + 0.1) || null;
    const stress = sec ? computeLocalStressAt(sec, kp, pEl, profile, policy || plan?.policy) : null;
    return { kp, gEl, pEl, coverM, slopePct, sec, stress };
  }, [isTrueScale, trueScaleKp, viewPoints, sceneTransform, sections, profile, policy, plan?.policy]);

  const applyCameraPreset = useCallback(
    (preset = cameraPreset, kpOverride = null) => {
      const eng = engineRef.current;
      if (!eng) return;
      const { camera: cam, controls: ctrl, requestRender } = eng;

      const rawTargetKp =
        kpOverride !== null ? kpOverride : isTrueScale ? trueScaleKp : sceneTransform.midKp;
      const targetKp = Math.min(sceneTransform.maxKp, Math.max(sceneTransform.minKp, rawTargetKp));
      const target = toPipeWorld(targetKp);
      const T = getTangentAt(targetKp);
      const N = { x: -T.z, z: T.x };
      const zDir = trenchMode === 'cutaway' ? -1 : 1;

      if (preset === 'trench') {
        ctrl.target.copy(target);
        if (isTrueScale) {
          const back = 5.5;
          const side = zDir * 5.2;
          const up = trenchMode === 'cutaway' ? 1.8 : 3.4;
          cam.position.set(
            target.x - T.x * back + N.x * side,
            target.y + up,
            target.z - T.z * back + N.z * side
          );
        } else if (trenchMode === 'cutaway') {
          cam.position.set(
            target.x - T.x * 9 - N.x * 21.0,
            target.y + 4.0,
            target.z - T.z * 9 - N.z * 21.0
          );
        } else {
          cam.position.set(
            target.x - T.x * 16 + N.x * 13.5,
            target.y + 9.5,
            target.z - T.z * 16 + N.z * 13.5
          );
        }
      } else if (preset === 'side') {
        const spanW = isTrueScale
          ? Math.min(Math.max(sceneTransform.spanKp * 0.12, 36), 180)
          : 120 * horizontalScale * 0.92;
        ctrl.target.copy(target);
        cam.position.set(
          target.x + N.x * (zDir * spanW),
          target.y + (isTrueScale ? 18 : 10),
          target.z + N.z * (zDir * spanW)
        );
      } else if (isTrueScale) {
        const distSide = Math.min(Math.max(sceneTransform.spanKp * 0.16, 48), 240);
        const distBack = distSide * 0.65;
        ctrl.target.copy(target);
        cam.position.set(
          target.x - T.x * distBack + N.x * (zDir * distSide),
          target.y + distSide * 0.45,
          target.z - T.z * distBack + N.z * (zDir * distSide)
        );
      } else {
        ctrl.target.set(0, 0, 0);
        const backD = 36 * horizontalScale * 0.6;
        const sideD = zDir * (68 + horizontalScale * 24);
        cam.position.set(-backD, 32 + horizontalScale * 4, sideD);
      }
      ctrl.update();
      requestRender();
    },
    [cameraPreset, isTrueScale, trueScaleKp, sceneTransform, toPipeWorld, getTangentAt, trenchMode, horizontalScale]
  );

  // Tangent-following smooth camera translation when sliding 1:1 KP Gezinti
  useEffect(() => {
    const eng = engineRef.current;
    if (!isTrueScale || !eng) {
      prevTrueKpRef.current = trueScaleKp;
      return;
    }
    const { camera: cam, controls: ctrl, sun, requestRender } = eng;
    if (prevTrueKpRef.current === null) {
      prevTrueKpRef.current = trueScaleKp;
      return;
    }
    if (Math.abs(prevTrueKpRef.current - trueScaleKp) < 1) return;
    const pOld = toPipeWorld(prevTrueKpRef.current);
    const pNew = toPipeWorld(trueScaleKp);
    const delta = new THREE.Vector3().subVectors(pNew, pOld);
    const tOld = getTangentAt(prevTrueKpRef.current);
    const tNew = getTangentAt(trueScaleKp);
    const yawOld = Math.atan2(-tOld.z, tOld.x);
    const yawNew = Math.atan2(-tNew.z, tNew.x);
    const dYaw = yawNew - yawOld;

    ctrl.target.add(delta);
    cam.position.add(delta);
    if (Math.abs(dYaw) > 1e-4) {
      const rel = new THREE.Vector3().subVectors(cam.position, ctrl.target);
      rel.applyAxisAngle(new THREE.Vector3(0, 1, 0), dYaw);
      cam.position.copy(ctrl.target).add(rel);
    }
    if (sun) {
      sun.position.set(pNew.x + 45, pNew.y + 75, pNew.z + 55);
      sun.target.position.copy(pNew);
      sun.target.updateMatrixWorld();
    }
    ctrl.update();
    requestRender();
    prevTrueKpRef.current = trueScaleKp;
  }, [trueScaleKp, isTrueScale, toPipeWorld, getTangentAt]);

  const hasWebglHost = points.length >= 2;

  // 1. Persistent WebGLRenderer, Scene, Camera, OrbitControls, ResizeObserver & Raycaster
  useEffect(() => {
    const container = mountRef.current;
    if (!container || !hasWebglHost) return undefined;

    let renderer;
    try {
      renderer = new THREE.WebGLRenderer({
        antialias: true,
        alpha: false,
        logarithmicDepthBuffer: isTrueScale,
      });
    } catch {
      setWebglError('Tarayıcıda WebGL başlatılamadı.');
      return undefined;
    }
    setWebglError('');

    const onContextLost = (e) => {
      e.preventDefault();
      setWebglError('WebGL grafik bağlamı geçici olarak kesildi; geri yükleme bekleniyor...');
    };
    const onContextRestored = () => {
      setWebglError('');
      engineRef.current?.requestRender?.(4);
    };
    renderer.domElement.addEventListener('webglcontextlost', onContextLost, false);
    renderer.domElement.addEventListener('webglcontextrestored', onContextRestored, false);

    const w = container.clientWidth || 900;
    const h = container.clientHeight || 460;
    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    renderer.setSize(w, h);
    renderer.shadowMap.enabled = true;
    renderer.shadowMap.type = THREE.PCFSoftShadowMap;
    renderer.setClearColor(0xdbeafe, 1);
    container.innerHTML = '';
    container.appendChild(renderer.domElement);

    const scene = new THREE.Scene();
    scene.fog = new THREE.Fog(0xdbeafe, 260, 860);

    const camera = new THREE.PerspectiveCamera(44, w / h, 0.25, 4000);
    const controls = new OrbitControls(camera, renderer.domElement);
    controls.enableDamping = true;
    controls.dampingFactor = 0.08;
    controls.maxPolarAngle = Math.PI * 0.49;

    const hemi = new THREE.HemisphereLight(0xf0f9ff, 0x8a6e4b, 0.85);
    scene.add(hemi);

    const sun = new THREE.DirectionalLight(0xfff7ed, 1.35);
    sun.position.set(45, 75, 55);
    scene.add(sun.target);
    sun.castShadow = true;
    sun.shadow.mapSize.set(1024, 1024);
    sun.shadow.camera.near = 10;
    sun.shadow.camera.far = 420;
    scene.add(sun);

    const fill = new THREE.DirectionalLight(0xbae6fd, 0.45);
    fill.position.set(-45, 25, -55);
    scene.add(fill);

    const groups = {
      terrain: new THREE.Group(),
      pipe: new THREE.Group(),
      probes: new THREE.Group(),
      splits: new THREE.Group(),
      features: new THREE.Group(),
      water: new THREE.Group(),
      some: new THREE.Group(),
      extrema: new THREE.Group(),
      hover: new THREE.Group(),
    };
    Object.values(groups).forEach((g) => scene.add(g));

    // Shared hover cursor ring for 2D->3D sync
    const hoverGeo = new THREE.TorusGeometry(1.0, 0.14, 10, 24);
    const hoverMat = new THREE.MeshBasicMaterial({ color: 0x0ea5e9 });
    const hoverRing = new THREE.Mesh(hoverGeo, hoverMat);
    hoverRing.visible = false;
    groups.hover.add(hoverRing);

    const labelSprites = [];
    const tmpProj = new THREE.Vector3();
    let lastCamSig = '';

    const updateLabelsDeclutter = () => {
      if (labelSprites.length === 0) return;
      const vw = renderer.domElement.clientWidth || w;
      const vh = renderer.domElement.clientHeight || h;
      const candidates = [];
      for (let i = 0; i < labelSprites.length; i++) {
        const sp = labelSprites[i];
        const dist = camera.position.distanceTo(sp.position);
        const hoverY = Math.min(sp.userData.baseOffsetY, Math.max(0.9, dist * 0.065));
        sp.position.y = sp.userData.groundY + hoverY;
        const worldH = Math.min(engineRef.current?.isTrueScale ? 12.0 : 3.2, Math.max(0.28, dist * 0.048));
        sp.scale.set(worldH * 4.0, worldH, 1);

        tmpProj.copy(sp.position).project(camera);
        if (tmpProj.z < -1 || tmpProj.z > 1) {
          sp.visible = false;
          continue;
        }
        const sx = (tmpProj.x * 0.5 + 0.5) * vw;
        const sy = (-tmpProj.y * 0.5 + 0.5) * vh;
        if (sx < -40 || sx > vw + 40 || sy < -20 || sy > vh + 20) {
          sp.visible = false;
          continue;
        }
        candidates.push({ sp, sx, sy, dist, priority: sp.userData.priority || 1 });
      }
      candidates.sort((a, b) => b.priority - a.priority || a.dist - b.dist);
      const placed = [];
      const halfW = 74;
      const halfH = 19;
      for (let i = 0; i < candidates.length; i++) {
        const c = candidates[i];
        let overlaps = false;
        for (let j = 0; j < placed.length; j++) {
          const p = placed[j];
          if (Math.abs(c.sx - p.sx) < halfW * 2 && Math.abs(c.sy - p.sy) < halfH * 2) {
            overlaps = true;
            break;
          }
        }
        c.sp.visible = !overlaps;
        if (!overlaps) placed.push(c);
      }
    };

    let rafPending = 0;
    let settleFrames = 0;
    const renderTick = () => {
      rafPending = 0;
      const moved = controls.update();
      const camSig = `${camera.position.x.toFixed(2)},${camera.position.y.toFixed(2)},${camera.position.z.toFixed(2)},${controls.target.x.toFixed(2)},${controls.target.z.toFixed(2)}`;
      if (camSig !== lastCamSig) {
        lastCamSig = camSig;
        updateLabelsDeclutter();
        if (sun) {
          sun.target.position.copy(controls.target);
          sun.position.set(controls.target.x + 45, controls.target.y + 75, controls.target.z + 55);
          sun.target.updateMatrixWorld();
        }
      }
      renderer.render(scene, camera);
      if (moved || settleFrames > 0) {
        if (settleFrames > 0) settleFrames -= 1;
        rafPending = requestAnimationFrame(renderTick);
      }
    };

    const requestRender = (extraFrames = 2) => {
      settleFrames = Math.max(settleFrames, extraFrames);
      if (!rafPending) {
        rafPending = requestAnimationFrame(renderTick);
      }
    };

    const onControlChange = () => requestRender(6);
    controls.addEventListener('change', onControlChange);

    // Pointer click raycasting on pipe / features
    const raycaster = new THREE.Raycaster();
    const pointerNdc = new THREE.Vector2();
    let downXY = null;
    const onPointerDown = (e) => {
      downXY = [e.clientX, e.clientY];
    };
    const onPointerUp = (e) => {
      if (!downXY || Math.hypot(e.clientX - downXY[0], e.clientY - downXY[1]) > 5) return;
      const rect = renderer.domElement.getBoundingClientRect();
      pointerNdc.x = ((e.clientX - rect.left) / rect.width) * 2 - 1;
      pointerNdc.y = -((e.clientY - rect.top) / rect.height) * 2 + 1;
      raycaster.setFromCamera(pointerNdc, camera);
      const pickables = [...groups.pipe.children, ...groups.features.children];
      const hits = raycaster.intersectObjects(pickables, true);
      if (hits.length > 0) {
        let cur = hits[0].object;
        while (cur && !cur.userData?.inspectInfo && cur.parent) {
          cur = cur.parent;
        }
        if (cur?.userData?.inspectInfo) {
          setInspectedPoint(cur.userData.inspectInfo);
          return;
        }
      }
    };
    renderer.domElement.addEventListener('pointerdown', onPointerDown);
    renderer.domElement.addEventListener('pointerup', onPointerUp);

    const ro = new ResizeObserver((entries) => {
      for (const entry of entries) {
        const cw = entry.contentRect.width;
        const ch = entry.contentRect.height;
        if (cw > 10 && ch > 10) {
          renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
          camera.aspect = cw / ch;
          camera.updateProjectionMatrix();
          renderer.setSize(cw, ch);
          requestRender(2);
        }
      }
    });
    ro.observe(container);

    engineRef.current = {
      renderer,
      scene,
      camera,
      controls,
      sun,
      groups,
      hoverRing,
      labelSprites,
      earthTextures: null,
      earthTexScale: null,
      disposables: [],
      isTrueScale,
      forceDeclutter: () => {
        lastCamSig = '';
        updateLabelsDeclutter();
      },
      requestRender,
    };

    return () => {
      cancelAnimationFrame(rafPending);
      ro.disconnect();
      controls.removeEventListener('change', onControlChange);
      renderer.domElement.removeEventListener('pointerdown', onPointerDown);
      renderer.domElement.removeEventListener('pointerup', onPointerUp);
      renderer.domElement.removeEventListener('webglcontextlost', onContextLost);
      renderer.domElement.removeEventListener('webglcontextrestored', onContextRestored);
      if (recorderRef.current && recorderRef.current.state !== 'inactive') {
        try {
          recorderRef.current.stop();
        } catch {
          // ignore
        }
      }
      if (recordTimerRef.current) clearInterval(recordTimerRef.current);
      if (tourRafRef.current) cancelAnimationFrame(tourRafRef.current);
      controls.dispose();
      Object.values(groups).forEach(disposeObjectSubtree);
      if (engineRef.current?.earthTextures) {
        Object.values(engineRef.current.earthTextures).forEach((t) => t?.dispose?.());
      }
      engineRef.current?.disposables?.forEach((d) => d?.dispose?.());
      renderer.dispose();
      renderer.forceContextLoss();
      engineRef.current = null;
    };
  }, [hasWebglHost, isTrueScale]);

  const denseWindowBucket = isTrueScale ? Math.round(trueScaleKp / 300) * 300 : null;

  // 2. Rebuild scene geometry inside named groups without tearing down WebGL context
  useEffect(() => {
    const eng = engineRef.current;
    if (!eng || viewPoints.length < 2) return;

    const { scene, camera, controls, sun, groups, labelSprites, disposables, forceDeclutter, requestRender } = eng;
    eng.isTrueScale = isTrueScale;

    // Dispose previous dynamic geometry/materials cleanly
    ['terrain', 'pipe', 'probes', 'splits', 'features', 'water', 'some', 'extrema'].forEach((k) => {
      disposeObjectSubtree(groups[k]);
      groups[k].clear();
    });
    disposables.forEach((d) => d?.dispose?.());
    disposables.length = 0;
    labelSprites.length = 0;

    const track = (obj) => {
      disposables.push(obj);
      return obj;
    };

    // Update camera, fog, and sun frustum for current scaleMode
    const fogNear = isTrueScale
      ? Math.max(1200, sceneTransform.spanKp * 0.35)
      : 260 * Math.max(1, horizontalScale * 0.55);
    const fogFar = isTrueScale
      ? Math.max(4500, sceneTransform.spanKp * 1.1)
      : 860 * Math.max(1, horizontalScale * 0.65);
    scene.fog.near = fogNear;
    scene.fog.far = fogFar;
    camera.far = isTrueScale ? Math.max(6000, sceneTransform.spanKp * 1.5) : 1400;
    camera.near = isTrueScale ? 0.25 : 0.1;
    camera.updateProjectionMatrix();
    controls.maxDistance = isTrueScale ? Math.max(1800, sceneTransform.spanKp * 1.2) : 540;
    controls.minDistance = isTrueScale ? 0.8 : 4;

    const shadowHalf = isTrueScale ? 45 : 65 * horizontalScale;
    sun.shadow.camera.left = -shadowHalf;
    sun.shadow.camera.right = shadowHalf;
    sun.shadow.camera.top = shadowHalf;
    sun.shadow.camera.bottom = -shadowHalf;
    sun.shadow.camera.far = isTrueScale ? 280 : 420;
    sun.shadow.camera.updateProjectionMatrix();

    const importantKps = [
      ...viewFeatures.map((f) => 0.5 * (f.kp_start_m + f.kp_end_m)),
      ...(plan?.split_kps || []),
      ...viewCurves.flatMap((c) => [c.to_kp_m, c.kp_m, c.tf_kp_m]).filter((v) => v != null),
    ];
    const targetSampleCount = isCurved || isTrueScale ? 420 : 280;
    const sampled = adaptiveSamplePoints(
      viewPoints,
      targetSampleCount,
      importantKps,
      denseWindowBucket,
      500
    );
    const crossingKps = viewFeatures.map((f) => 0.5 * (f.kp_start_m + f.kp_end_m));

    // Generate earth canvas textures once per WebGL context and update repeat scale cheaply
    const texScale = isTrueScale ? Math.max(4, sceneTransform.spanKp / 160) : horizontalScale;
    if (!eng.earthTextures) {
      eng.earthTextures = createEarthTextures(texScale);
      eng.earthTexScale = texScale;
    } else if (Math.abs((eng.earthTexScale || 0) - texScale) > 0.05) {
      updateEarthTexturesRepeat(eng.earthTextures, texScale);
      eng.earthTexScale = texScale;
    }

    if (sampled.length >= 2) {
      const { group: tGroup, disposables: tDisposables } = buildTerrainAndTrench({
        sampledPoints: sampled,
        toWorld,
        pipeRadius,
        minElev: sceneTransform.minEl,
        maxElev: sceneTransform.maxEl,
        spanKp: sceneTransform.spanKp,
        trenchMode,
        textures: eng.earthTextures,
        crossingKps,
        isTrueScale,
        isCurved,
      });
      disposables.push(...tDisposables);
      groups.terrain.add(tGroup);
    }
    groups.terrain.visible = showTerrain;

    // Build smooth pipeline tube (optionally colored vertex-by-vertex by hoop stress / %SMYS)
    const addPipeTube = (segPts, baseColorHex, secObj = null) => {
      if (segPts.length < 2) return;
      const maxPts = isCurved || isTrueScale ? 420 : 240;
      const sStep = Math.max(1, Math.floor(segPts.length / maxPts));
      const reduced = segPts.filter((_, i) => i % sStep === 0 || i === segPts.length - 1);
      const vecs = reduced.map(([kp, el]) => toPipeWorld(kp, el));
      if (vecs.length < 2) return;
      const curvePath = new THREE.CurvePath();
      for (let i = 0; i < vecs.length - 1; i++) {
        if (vecs[i].distanceToSquared(vecs[i + 1]) > 1e-8) {
          curvePath.add(new THREE.LineCurve3(vecs[i], vecs[i + 1]));
        }
      }
      if (curvePath.curves.length === 0) return;
      const tubularSegments = Math.min(720, Math.max(24, vecs.length * 4));
      const radialSegments = 14;
      const geo = track(new THREE.TubeGeometry(curvePath, tubularSegments, pipeRadius, radialSegments, false));

      const useSmysVertexColors = pipeColorMode === 'smys' && mode === 'sections' && secObj !== null;
      if (useSmysVertexColors) {
        const posAttr = geo.attributes.position;
        const colors = new Float32Array(posAttr.count * 3);
        const sKp = secObj.start_kp_m;
        const eKp = secObj.end_kp_m;
        const vertsPerRing = radialSegments + 1;
        for (let ring = 0; ring <= tubularSegments; ring++) {
          const frac = ring / Math.max(1, tubularSegments);
          const kp = sKp + frac * (eKp - sKp);
          const pipeEl = interpolateElevAt(viewPoints, kp, true);
          const st = computeLocalStressAt(secObj, kp, pipeEl, profile, policy || plan?.policy);
          const [r, g, b] = smysColorForPct(st?.smysPct ?? 50);
          for (let v = 0; v < vertsPerRing; v++) {
            const idx3 = (ring * vertsPerRing + v) * 3;
            if (idx3 + 2 < colors.length) {
              colors[idx3] = r;
              colors[idx3 + 1] = g;
              colors[idx3 + 2] = b;
            }
          }
        }
        geo.setAttribute('color', new THREE.BufferAttribute(colors, 3));
      }

      const mat = track(
        new THREE.MeshStandardMaterial({
          color: useSmysVertexColors ? 0xffffff : baseColorHex,
          vertexColors: useSmysVertexColors,
          metalness: 0.32,
          roughness: 0.44,
        })
      );
      const mesh = new THREE.Mesh(geo, mat);
      mesh.castShadow = true;
      if (secObj) {
        mesh.userData.inspectInfo = {
          title: `${secObj.label} (${secObj.start_kp_formatted} – ${secObj.end_kp_formatted})`,
          detail: `Pmin/Pmax: ${fmtNum(secObj.p_min_bar, 1)} / ${fmtNum(secObj.p_max_bar, 1)} bar • %SMYS: %${fmtNum(secObj.smys_utilization_pct, 1)} • Başlık 1.33×: ${fmtNum(secObj.header_rating_bar, 1)} bar`,
          sectionNo: secObj.section_no,
        };
      }
      groups.pipe.add(mesh);
    };

    if (mode === 'sections' && sections.length > 0 && pipeColorMode !== 'wt') {
      const visibleSections = activeSection ? [activeSection] : sections;
      const probeTransforms = [];
      const probeTipTransforms = [];
      const dummyPr = new THREE.Object3D();

      visibleSections.forEach((sec) => {
        const secIdx = Math.max(0, sections.findIndex((s) => s.section_no === sec.section_no));
        const baseHex = sec.feasible ? SECTION_COLORS[secIdx % SECTION_COLORS.length] : '#dc2626';
        const segPts = sliceSegmentPoints(sampled, sec.start_kp_m, sec.end_kp_m);
        addPipeTube(segPts, new THREE.Color(baseHex), sec);

        // Temperature probes collected for InstancedMesh
        if (sec.probes?.length) {
          const prH = isTrueScale ? 1.8 : 2.8;
          sec.probes.forEach((pr) => {
            const pos = toPipeWorld(pr.kp_m);
            dummyPr.position.set(pos.x, pos.y + prH * 0.52, pos.z);
            dummyPr.rotation.set(0, 0, 0);
            dummyPr.scale.set(1, 1, 1);
            dummyPr.updateMatrix();
            probeTransforms.push(dummyPr.matrix.clone());

            dummyPr.position.set(pos.x, pos.y + prH * 1.04, pos.z);
            dummyPr.updateMatrix();
            probeTipTransforms.push(dummyPr.matrix.clone());
          });
        }

        // Section High Point (P_min / Air Vent) & Low Point (P_max / Critical SMYS) markers
        const hiPos = toPipeWorld(sec.max_elevation_kp_m);
        const loPos = toPipeWorld(sec.min_elevation_kp_m);
        const markerR = isTrueScale ? 0.35 : 0.65;
        const hiMat = track(new THREE.MeshStandardMaterial({ color: 0x06b6d4, roughness: 0.35 }));
        const loMat = track(new THREE.MeshStandardMaterial({ color: sec.feasible ? 0xef4444 : 0xd946ef, roughness: 0.35 }));
        const hiMesh = new THREE.Mesh(track(new THREE.OctahedronGeometry(markerR, 0)), hiMat);
        hiMesh.position.set(hiPos.x, hiPos.y + (isTrueScale ? 1.8 : 2.9), hiPos.z);
        groups.extrema.add(hiMesh);

        const loMesh = new THREE.Mesh(track(new THREE.OctahedronGeometry(markerR * 1.15, 0)), loMat);
        loMesh.position.set(loPos.x, loPos.y + (isTrueScale ? 1.8 : 2.9), loPos.z);
        groups.extrema.add(loMesh);

        const spMax = createLabelSprite(
          `B${sec.section_no} Tepe (Pmin)`,
          `KP ${formatKp(sec.max_elevation_kp_m)} • ${fmtNum(sec.p_min_bar, 1)} bar`,
          '#06b6d4',
          track
        );
        spMax.userData = { isFeatureLabel: true, priority: 1, groundY: hiPos.y, baseOffsetY: isTrueScale ? 3.2 : 4.6 };
        spMax.position.set(hiPos.x, hiPos.y + spMax.userData.baseOffsetY, hiPos.z);
        groups.extrema.add(spMax);
        labelSprites.push(spMax);

        const spMin = createLabelSprite(
          `B${sec.section_no} Dip (Max %SMYS)`,
          `KP ${formatKp(sec.min_elevation_kp_m)} • ${fmtNum(sec.p_max_bar, 1)} bar (%${fmtNum(sec.smys_utilization_pct, 1)})`,
          '#ef4444',
          track
        );
        spMin.userData = { isFeatureLabel: true, priority: 2, groundY: loPos.y, baseOffsetY: isTrueScale ? 3.4 : 4.9 };
        spMin.position.set(loPos.x, loPos.y + spMin.userData.baseOffsetY, loPos.z);
        groups.extrema.add(spMin);
        labelSprites.push(spMin);
      });

      if (probeTransforms.length > 0) {
        const prR = isTrueScale ? 0.045 : 0.11;
        const prH = isTrueScale ? 1.8 : 2.8;
        const probeGeo = track(new THREE.CylinderGeometry(prR, prR, prH, 8));
        const probeTipGeo = track(new THREE.SphereGeometry(prR * 2.2, 10, 10));
        const probeMat = track(new THREE.MeshStandardMaterial({ color: 0x059669, roughness: 0.4 }));
        const instPin = new THREE.InstancedMesh(probeGeo, probeMat, probeTransforms.length);
        const instTip = new THREE.InstancedMesh(probeTipGeo, probeMat, probeTipTransforms.length);
        probeTransforms.forEach((m, i) => instPin.setMatrixAt(i, m));
        probeTipTransforms.forEach((m, i) => instTip.setMatrixAt(i, m));
        instPin.instanceMatrix.needsUpdate = true;
        instTip.instanceMatrix.needsUpdate = true;
        groups.probes.add(instPin);
        groups.probes.add(instTip);
      }

      const splitKps = activeSection
        ? [activeSection.start_kp_m, activeSection.end_kp_m]
        : (plan?.split_kps || []);
      splitKps.forEach((kp, idx) => {
        const isEdge = idx === 0 || idx === splitKps.length - 1;
        const isLocked = lockedSplits.some((lk) => Math.abs(lk - kp) < 2);
        const pos = toPipeWorld(kp);
        const tan = getTangentAt(kp);
        const color = isEdge ? 0x475569 : isLocked ? 0x9333ea : 0x2563eb;
        const ringR = isTrueScale ? Math.max(pipeRadius * 1.85, 0.38) : 1.05;
        const tubeR = isTrueScale ? 0.055 : 0.16;
        const ringGeo = track(new THREE.TorusGeometry(ringR, tubeR, 12, 24));
        const ringMat = track(new THREE.MeshStandardMaterial({ color, roughness: 0.4 }));
        const ring = new THREE.Mesh(ringGeo, ringMat);
        ring.rotation.y = Math.atan2(-tan.z, tan.x) + Math.PI / 2;
        ring.position.copy(pos);
        groups.splits.add(ring);

        const postH = isTrueScale ? 2.6 : 4.6;
        const postGeo = track(new THREE.CylinderGeometry(tubeR * 0.85, tubeR * 0.85, postH, 8));
        const post = new THREE.Mesh(postGeo, ringMat);
        post.position.set(pos.x, pos.y + postH * 0.5, pos.z);
        groups.splits.add(post);
      });
    } else if (profile?.wt_segments?.length) {
      const distinctWts = [...new Set(profile.wt_segments.map((s) => Number(s.wall_thickness_mm.toFixed(2))))];
      profile.wt_segments.forEach((seg) => {
        if (activeSection && (seg.end_kp_m < activeSection.start_kp_m || seg.start_kp_m > activeSection.end_kp_m)) {
          return;
        }
        const sK = activeSection ? Math.max(seg.start_kp_m, activeSection.start_kp_m) : seg.start_kp_m;
        const eK = activeSection ? Math.min(seg.end_kp_m, activeSection.end_kp_m) : seg.end_kp_m;
        if (eK - sK <= 0.5) return;
        const wtIdx = Math.max(0, distinctWts.indexOf(Number(seg.wall_thickness_mm.toFixed(2))));
        const segPts = sliceSegmentPoints(sampled, sK, eK);
        addPipeTube(segPts, new THREE.Color(WT_COLORS[wtIdx % WT_COLORS.length]), null);
      });
    } else {
      const fullPts = sampled.map((p) => [p.kp_m, p.pipe_elev_m ?? p.ground_elev_m]);
      addPipeTube(fullPts, 0x0369a1, null);
    }

    groups.probes.visible = showProbes;

    // Features
    viewFeatures.forEach((feat) => {
      const { group: featGroup, disposables: fDisposables, labelSprite } = buildFeature3D(feat, {
        interpolateElevAt,
        points: viewPoints,
        toWorld,
        toPipeWorld,
        getTangentAt,
        worldScale: sceneTransform.worldScale,
        pipeRadius,
        showLabels: true,
        trenchMode,
        isTrueScale,
        isCurved,
      });
      disposables.push(...fDisposables);
      featGroup.userData.inspectInfo = {
        title: `${feat.name} (${formatKp(feat.kp_start_m)})`,
        detail: `Tip: ${feat.feature_type} • KP ${formatKp(feat.kp_start_m)}–${formatKp(feat.kp_end_m)}`,
      };
      if (labelSprite) {
        labelSprite.visible = showFeatureLabels;
        labelSprites.push(labelSprite);
      }
      groups.features.add(featGroup);
    });

    // Water Sources
    viewWaterSources.forEach((ws) => {
      const el = interpolateElevAt(viewPoints, ws.kp_m, false);
      const pos = toWorld(ws.kp_m, el);
      const tan = getTangentAt(ws.kp_m);
      const rightN = { x: -tan.z, z: tan.x };
      const latOff = isTrueScale ? 3.8 : 4.8;
      const geo = track(new THREE.ConeGeometry(isTrueScale ? 0.55 : 0.85, isTrueScale ? 1.6 : 2.4, 12));
      const mat = track(new THREE.MeshStandardMaterial({ color: 0x0ea5e9, roughness: 0.35 }));
      const cone = new THREE.Mesh(geo, mat);
      cone.position.set(pos.x + rightN.x * latOff, pos.y + (isTrueScale ? 1.4 : 2.0), pos.z + rightN.z * latOff);
      cone.rotation.x = Math.PI;
      groups.water.add(cone);
    });

    // SOME Curve markers via InstancedMesh
    if (isCurved && viewCurves.length > 0) {
      const validCurves = viewCurves.filter((c) => (c.radius_m || 0) > 0);
      if (validCurves.length > 0) {
        const someMat = track(new THREE.MeshStandardMaterial({ color: 0xf97316, roughness: 0.45 }));
        const markerGeo = track(new THREE.CylinderGeometry(isTrueScale ? 0.14 : 0.32, isTrueScale ? 0.14 : 0.32, isTrueScale ? 2.2 : 3.2, 10));
        const capGeo = track(new THREE.OctahedronGeometry(isTrueScale ? 0.32 : 0.62, 0));
        const instPosts = new THREE.InstancedMesh(markerGeo, someMat, validCurves.length);
        const instCaps = new THREE.InstancedMesh(capGeo, someMat, validCurves.length);
        const dummyS = new THREE.Object3D();
        validCurves.forEach((c, i) => {
          const gEl = interpolateElevAt(viewPoints, c.kp_m, false);
          const pos = toWorld(c.kp_m, gEl);
          const tan = getTangentAt(c.kp_m);
          const rightN = { x: -tan.z, z: tan.x };
          const lat = trenchMode === 'cutaway' ? 2.8 : -2.8;
          dummyS.position.set(pos.x + rightN.x * lat, pos.y + (isTrueScale ? 1.1 : 1.6), pos.z + rightN.z * lat);
          dummyS.updateMatrix();
          instPosts.setMatrixAt(i, dummyS.matrix);
          dummyS.position.set(pos.x + rightN.x * lat, pos.y + (isTrueScale ? 2.3 : 3.3), pos.z + rightN.z * lat);
          dummyS.updateMatrix();
          instCaps.setMatrixAt(i, dummyS.matrix);
        });
        instPosts.instanceMatrix.needsUpdate = true;
        instCaps.instanceMatrix.needsUpdate = true;
        groups.some.add(instPosts);
        groups.some.add(instCaps);
      }
    }

    prevTrueKpRef.current = Math.min(sceneTransform.maxKp, Math.max(sceneTransform.minKp, trueScaleKp));
    const sceneKey = [
      mode,
      scaleMode,
      axisMode,
      pipeColorMode,
      focusSectionNo,
      trenchMode,
      horizontalScale,
      verticalExag,
      viewPoints.length,
      sections.length,
    ].join('|');
    if (lastSceneKeyRef.current !== sceneKey) {
      lastSceneKeyRef.current = sceneKey;
      applyCameraPreset(cameraPreset);
    }
    forceDeclutter();
    requestRender(4);
  }, [
    hasWebglHost,
    viewPoints,
    viewFeatures,
    viewWaterSources,
    viewCurves,
    activeSection,
    sections,
    plan,
    policy,
    lockedSplits,
    mode,
    pipeColorMode,
    focusSectionNo,
    scaleMode,
    axisMode,
    isTrueScale,
    isCurved,
    horizontalScale,
    verticalExag,
    trenchMode,
    profile,
    sceneTransform,
    pipeRadius,
    denseWindowBucket,
  ]);

  // 3. Pure visibility toggles without geometry rebuild
  useEffect(() => {
    const eng = engineRef.current;
    if (!eng) return;
    eng.groups.terrain.visible = showTerrain;
    eng.groups.probes.visible = showProbes;
    eng.labelSprites.forEach((sp) => {
      sp.visible = showFeatureLabels;
    });
    if (showFeatureLabels) eng.forceDeclutter();
    eng.requestRender(2);
  }, [showTerrain, showProbes, showFeatureLabels]);

  // 4. Sync hoveredKp marker from 2D chart onto 3D pipeline
  useEffect(() => {
    const eng = engineRef.current;
    if (!eng) return;
    const { hoverRing, requestRender } = eng;
    if (hoveredKp === null || hoveredKp < sceneTransform.minKp || hoveredKp > sceneTransform.maxKp) {
      hoverRing.visible = false;
      requestRender(1);
      return;
    }
    const pos = toPipeWorld(hoveredKp);
    const tan = getTangentAt(hoveredKp);
    hoverRing.position.copy(pos);
    hoverRing.rotation.y = Math.atan2(-tan.z, tan.x) + Math.PI / 2;
    const r = Math.max(pipeRadius * 2.1, isTrueScale ? 0.5 : 1.15);
    hoverRing.scale.set(r, r, r);
    hoverRing.visible = true;
    requestRender(1);
  }, [hoveredKp, sceneTransform, toPipeWorld, getTangentAt, pipeRadius, isTrueScale]);

  // 5. Keyboard shortcuts: ESC, F (fullscreen), R (reset camera), 1/2/3 presets, Left/Right KP step
  useEffect(() => {
    const handleKey = (e) => {
      if (e.target && ['INPUT', 'TEXTAREA', 'SELECT'].includes(e.target.tagName)) return;
      if (e.key === 'Escape' && isFullscreen) setIsFullscreen(false);
      else if (e.key === 'f' || e.key === 'F') setIsFullscreen((v) => !v);
      else if (e.key === 'r' || e.key === 'R') applyCameraPreset(cameraPreset);
      else if (e.key === '1') {
        setCameraPreset('overview');
        applyCameraPreset('overview');
      } else if (e.key === '2') {
        setCameraPreset('trench');
        applyCameraPreset('trench');
      } else if (e.key === '3') {
        setCameraPreset('side');
        applyCameraPreset('side');
      } else if (isTrueScale && (e.key === 'ArrowRight' || e.key === 'ArrowLeft')) {
        e.preventDefault();
        const delta = (e.key === 'ArrowRight' ? 1 : -1) * Math.max(25, Math.round(sceneTransform.spanKp / 200));
        setTrueScaleKp((prev) => Math.min(sceneTransform.maxKp, Math.max(sceneTransform.minKp, prev + delta)));
      }
    };
    window.addEventListener('keydown', handleKey);
    return () => window.removeEventListener('keydown', handleKey);
  }, [isFullscreen, isTrueScale, cameraPreset, applyCameraPreset, sceneTransform]);

  useEffect(() => {
    if (!isFullscreen) return undefined;
    const prevOverflow = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    return () => {
      document.body.style.overflow = prevOverflow;
    };
  }, [isFullscreen]);

  useEffect(() => {
    setManualKpText(formatKp(trueScaleKp));
  }, [trueScaleKp]);

  const handleManualKpGo = (e) => {
    e.preventDefault();
    const parsed = parseKpInput(manualKpText);
    if (parsed === null) return;
    const clamped = Math.min(sceneTransform.maxKp, Math.max(sceneTransform.minKp, parsed));
    setTrueScaleKp(clamped);
    setManualKpText(formatKp(clamped));
  };

  const handleCapturePng = () => {
    const eng = engineRef.current;
    if (!eng) return;
    try {
      eng.renderer.render(eng.scene, eng.camera);
      eng.renderer.domElement.toBlob((blob) => {
        if (!blob) return;
        const url = URL.createObjectURL(blob);
        const a = document.createElement('a');
        const safeName = (profile?.project_name || 'hat_3d').replace(/[^a-zA-Z0-9_-]+/g, '_');
        a.href = url;
        a.download = `${safeName}_3d.png`;
        document.body.appendChild(a);
        a.click();
        a.remove();
        setTimeout(() => URL.revokeObjectURL(url), 1000);
        setCaptureNotice('3D PNG ekran görüntüsü indirildi.');
        setTimeout(() => setCaptureNotice(''), 3000);
      }, 'image/png');
    } catch {
      setCaptureNotice('PNG yakalanamadı.');
    }
  };

  const handleToggleRecording = () => {
    const eng = engineRef.current;
    if (!eng) return;

    if (isRecording && recorderRef.current) {
      try {
        recorderRef.current.stop();
      } catch {
        // ignore
      }
      setIsRecording(false);
      if (recordTimerRef.current) {
        clearInterval(recordTimerRef.current);
        recordTimerRef.current = null;
      }
      return;
    }

    const canvas = eng.renderer.domElement;
    if (typeof MediaRecorder === 'undefined' || typeof canvas.captureStream !== 'function') {
      setCaptureNotice('Bu tarayıcı/WebView MediaRecorder video kaydını desteklemiyor.');
      setTimeout(() => setCaptureNotice(''), 4000);
      return;
    }

    const mimeCandidates = ['video/webm;codecs=vp9', 'video/webm;codecs=vp8', 'video/webm', 'video/mp4'];
    const mimeType = mimeCandidates.find((m) => MediaRecorder.isTypeSupported(m)) || '';
    try {
      const stream = canvas.captureStream(30);
      const recorder = mimeType ? new MediaRecorder(stream, { mimeType }) : new MediaRecorder(stream);
      recordedChunksRef.current = [];
      recorder.ondataavailable = (ev) => {
        if (ev.data && ev.data.size > 0) recordedChunksRef.current.push(ev.data);
      };
      recorder.onstop = () => {
        const finalType = recorder.mimeType || mimeType || 'video/webm';
        const ext = finalType.includes('mp4') ? 'mp4' : 'webm';
        const blob = new Blob(recordedChunksRef.current, { type: finalType });
        const url = URL.createObjectURL(blob);
        const a = document.createElement('a');
        const safeName = (profile?.project_name || 'hat_3d').replace(/[^a-zA-Z0-9_-]+/g, '_');
        a.href = url;
        a.download = `${safeName}_3d.${ext}`;
        document.body.appendChild(a);
        a.click();
        a.remove();
        setTimeout(() => URL.revokeObjectURL(url), 1000);
        stream.getTracks().forEach((t) => t.stop());
        setCaptureNotice(`3D video kaydı (.${ext}) indirildi.`);
        setTimeout(() => setCaptureNotice(''), 3500);
      };
      recorder.start(250);
      recorderRef.current = recorder;
      setRecordSeconds(0);
      setIsRecording(true);
      recordTimerRef.current = setInterval(() => {
        setRecordSeconds((s) => s + 1);
      }, 1000);
    } catch {
      setCaptureNotice('Video kaydı başlatılamadı.');
    }
  };

  useEffect(() => {
    if (!isRecording) return undefined;
    const id = setInterval(() => {
      engineRef.current?.requestRender?.(1);
    }, 33);
    return () => clearInterval(id);
  }, [isRecording]);

  useEffect(() => {
    const eng = engineRef.current;
    if (!isTourPlaying || !eng || viewPoints.length < 2) return undefined;
    const { camera: cam, controls: ctrl, requestRender } = eng;
    let lastTs = performance.now();
    const durationMs = 24000 / tourSpeed;

    const onUserStart = () => {
      setIsTourPlaying(false);
    };
    ctrl.addEventListener('start', onUserStart);

    const stepTour = (now) => {
      const dt = Math.min(100, now - lastTs);
      lastTs = now;
      tourProgressRef.current += dt / durationMs;
      if (tourProgressRef.current >= 1) {
        tourProgressRef.current = 0;
        setIsTourPlaying(false);
        return;
      }
      const kp = sceneTransform.minKp + tourProgressRef.current * sceneTransform.spanKp;
      const target = toPipeWorld(kp);
      const tan = getTangentAt(kp);
      const norm = { x: -tan.z, z: tan.x };
      const dist = isTrueScale ? 22 : Math.max(18, 22 * horizontalScale);
      const height = isTrueScale ? 12 : Math.max(12, 14 * horizontalScale);
      cam.position.set(
        target.x - tan.x * dist + norm.x * dist * 0.65,
        target.y + height,
        target.z - tan.z * dist + norm.z * dist * 0.65
      );
      ctrl.target.copy(target);
      ctrl.update();
      requestRender(1);
      tourRafRef.current = requestAnimationFrame(stepTour);
    };
    tourRafRef.current = requestAnimationFrame(stepTour);

    return () => {
      ctrl.removeEventListener('start', onUserStart);
      if (tourRafRef.current) cancelAnimationFrame(tourRafRef.current);
      tourRafRef.current = 0;
    };
  }, [isTourPlaying, tourSpeed, viewPoints.length, sceneTransform, toPipeWorld, getTangentAt, isTrueScale, horizontalScale]);

  if (points.length < 2) return null;

  return (
    <div className={`card${isFullscreen ? ' card-3d-fullscreen' : ''}`}>
      <div className="card-header">
        <div>
          <h3 className="title-with-icon">
            <Box size={18} />
            <span>3D Boru Hattı, Hoop Stres (%SMYS) &amp; Arazi Görünümü</span>
          </h3>
          <p className="muted">
            Trapez kazı kanalı, kum yastıklama, NGTL 5007 %SMYS gerilme ısı haritası ve 3 eksenli boru hattı görünümü (Kısayollar: 1/2/3 bakış, R sıfırla, F tam ekran).
          </p>
        </div>

        <div className="toolbar">
          <label
            className="slider-control"
            style={isTrueScale ? { opacity: 0.45 } : undefined}
            title={isTrueScale ? '1:1 gerçek ölçekte yatay oran sabittir' : 'Yatay ölçek katsayısı'}
          >
            <span>Yatay: {isTrueScale ? '1:1' : `${horizontalScale.toFixed(1)}x`}</span>
            <input
              type="range"
              min="1"
              max="5"
              step="0.5"
              disabled={isTrueScale}
              value={horizontalScale}
              onChange={(e) => setHorizontalScale(Number(e.target.value))}
            />
          </label>
          <label
            className="slider-control"
            style={isTrueScale ? { opacity: 0.45 } : undefined}
            title={isTrueScale ? '1:1 gerçek ölçekte düşey oran sabittir' : 'Düşey abartı katsayısı'}
          >
            <span>Düşey: {isTrueScale ? '1:1' : `${verticalExag}x`}</span>
            <input
              type="range"
              min="1"
              max="15"
              step="1"
              disabled={isTrueScale}
              value={verticalExag}
              onChange={(e) => setVerticalExag(Number(e.target.value))}
            />
          </label>
          <button
            type="button"
            className={`btn ${showTerrain ? 'btn-accent' : 'btn-outline'}`}
            onClick={() => setShowTerrain((v) => !v)}
          >
            <Eye size={15} />
            Arazi &amp; Kanal
          </button>
          {mode === 'sections' && (
            <button
              type="button"
              className={`btn ${showProbes ? 'btn-accent' : 'btn-outline'}`}
              onClick={() => setShowProbes((v) => !v)}
            >
              <Thermometer size={15} />
              Problar
            </button>
          )}
          <button
            type="button"
            className={`btn ${showFeatureLabels ? 'btn-accent' : 'btn-outline'}`}
            onClick={() => setShowFeatureLabels((v) => !v)}
          >
            <Tag size={15} />
            Etiketler
          </button>
          <button type="button" className="btn btn-outline" onClick={() => applyCameraPreset(cameraPreset)}>
            <RotateCcw size={15} />
            Sıfırla
          </button>
          <button
            type="button"
            className="btn btn-outline"
            onClick={handleCapturePng}
            title="3D sahnenin PNG ekran görüntüsünü kaydet"
          >
            <ImageIcon size={15} />
            PNG Kaydet
          </button>
          <button
            type="button"
            className={`btn ${isRecording ? 'btn-danger' : 'btn-outline'}`}
            onClick={handleToggleRecording}
            title="3D sahneyi video olarak kaydet"
          >
            {isRecording ? (
              <>
                <Square size={14} />
                <span className="rec-dot" />
                REC {String(Math.floor(recordSeconds / 60)).padStart(2, '0')}:{String(recordSeconds % 60).padStart(2, '0')}
              </>
            ) : (
              <>
                <Video size={15} />
                Video Kaydet
              </>
            )}
          </button>
          <button
            type="button"
            className={`btn ${isTourPlaying ? 'btn-accent' : 'btn-outline'}`}
            onClick={() => setIsTourPlaying((v) => !v)}
            title="Hat boyunca otomatik 3D kamera turu"
          >
            {isTourPlaying ? <Pause size={15} /> : <Play size={15} />}
            {isTourPlaying ? 'Turu Durdur' : 'Kamera Turu'}
          </button>
          <button
            type="button"
            className="btn btn-outline"
            onClick={() => setTourSpeed((s) => (s === 1 ? 2 : 1))}
            title="Kamera turu hızı"
            style={{ padding: '7px 10px' }}
          >
            {tourSpeed}×
          </button>
          <button
            type="button"
            className={`btn ${isFullscreen ? 'btn-accent' : 'btn-outline'}`}
            onClick={() => setIsFullscreen((v) => !v)}
            title={isFullscreen ? 'Tam ekrandan çık (ESC)' : '3D Görünümü Tam Sayfa Yap (F)'}
          >
            {isFullscreen ? <Minimize2 size={15} /> : <Maximize2 size={15} />}
            {isFullscreen ? 'Küçült (ESC)' : 'Tam Sayfa'}
          </button>
        </div>
      </div>

      {/* Grouped Mode Bars: Scale, Axis, Pipe Color Mode, Trench & Camera */}
      <div className="section-filter-bar">
        <span className="muted" style={{ fontSize: '0.8rem', fontWeight: 700, alignSelf: 'center' }}>
          <Ruler size={13} style={{ verticalAlign: 'middle', marginRight: 4 }} />
          Ölçek:
        </span>
        {[
          { id: 'schematic', label: 'Şematik' },
          { id: 'true_1_1', label: '1:1 Gerçek Ölçek' },
        ].map((s) => (
          <button
            key={s.id}
            type="button"
            className={`filter-pill ${scaleMode === s.id ? 'active' : ''}`}
            onClick={() => setScaleMode(s.id)}
          >
            {s.label}
          </button>
        ))}

        <span className="muted" style={{ fontSize: '0.8rem', fontWeight: 700, alignSelf: 'center', marginLeft: 8 }}>
          <Compass size={13} style={{ verticalAlign: 'middle', marginRight: 4 }} />
          Eksen:
        </span>
        <button
          type="button"
          className={`filter-pill ${isCurved ? 'active' : ''}`}
          disabled={!hasPlanCoords}
          style={!hasPlanCoords ? { opacity: 0.5, cursor: 'not-allowed' } : undefined}
          title={hasPlanCoords ? 'Pafta kurp/SOME verisiyle 3 eksende göster' : 'Yüklenen dosyada yatay kurp / koordinat bulunamadı'}
          onClick={() => setAxisMode('3d_curved')}
        >
          3 Eksen ({curveCount} kurp)
        </button>
        <button
          type="button"
          className={`filter-pill ${!isCurved ? 'active' : ''}`}
          onClick={() => setAxisMode('straight')}
        >
          Düz Eksen
        </button>

        {mode === 'sections' && sections.length > 0 && (
          <>
            <span className="muted" style={{ fontSize: '0.8rem', fontWeight: 700, alignSelf: 'center', marginLeft: 8 }}>
              <Gauge size={13} style={{ verticalAlign: 'middle', marginRight: 4 }} />
              Boru Rengi:
            </span>
            {[
              { id: 'sections', label: 'Test Bölümleri' },
              { id: 'smys', label: '%SMYS (Hoop Stres)' },
              { id: 'wt', label: 'Et Kalınlığı' },
            ].map((cm) => (
              <button
                key={cm.id}
                type="button"
                className={`filter-pill ${pipeColorMode === cm.id ? 'active' : ''}`}
                onClick={() => setPipeColorMode(cm.id)}
              >
                {cm.label}
              </button>
            ))}
          </>
        )}
      </div>

      {isTrueScale && (
        <>
          <div className="focus-banner">
            <strong>1:1 Gerçek Ölçek (1 birim = 1 m)</strong>
            <span>Boru Çapı D = {fmtNum(profile?.od_mm || 406.4, 1)} mm</span>
            <div style={{ display: 'flex', alignItems: 'center', gap: 10, marginLeft: 'auto', flexWrap: 'wrap' }}>
              <label style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                <span style={{ fontWeight: 700 }}>1:1 KP Gezinti: {formatKp(trueScaleKp)}</span>
                <input
                  type="range"
                  min={sceneTransform.minKp}
                  max={sceneTransform.maxKp}
                  step={Math.max(5, Math.round(sceneTransform.spanKp / 500))}
                  value={Math.min(sceneTransform.maxKp, Math.max(sceneTransform.minKp, trueScaleKp))}
                  onChange={(e) => {
                    const v = Number(e.target.value);
                    setTrueScaleKp(v);
                    if (onHoverKp) onHoverKp(v);
                  }}
                  style={{ width: 200 }}
                />
              </label>
              <form onSubmit={handleManualKpGo} style={{ display: 'flex', alignItems: 'center', gap: 5 }}>
                <input
                  type="text"
                  aria-label="Manuel KP gir"
                  placeholder="örn: 4+485"
                  value={manualKpText}
                  onChange={(e) => setManualKpText(e.target.value)}
                  style={{
                    width: 92,
                    padding: '3px 7px',
                    borderRadius: 6,
                    border: '1px solid #93c5fd',
                    fontSize: '0.82rem',
                    background: '#fff',
                  }}
                />
                <button type="submit" className="filter-pill active" style={{ padding: '3px 10px' }}>
                  Git
                </button>
              </form>
            </div>
          </div>

          {telemetry && (
            <div className="telemetry-hud-1-1">
              <span><strong>KP:</strong> {formatKp(telemetry.kp)}</span>
              <span><strong>Zemin:</strong> {fmtNum(telemetry.gEl, 2)} m</span>
              <span><strong>Boru:</strong> {fmtNum(telemetry.pEl, 2)} m</span>
              <span><strong>Örtü:</strong> {fmtNum(telemetry.coverM, 2)} m</span>
              <span><strong>Eğim:</strong> %{fmtNum(telemetry.slopePct, 1)}</span>
              {telemetry.sec && (
                <>
                  <span><strong>{telemetry.sec.label}</strong></span>
                  <span><strong>P_local:</strong> {fmtNum(telemetry.stress?.pLocal, 2)} bar</span>
                  <span><strong>σ_h:</strong> {fmtNum(telemetry.stress?.hoopMpa, 1)} MPa</span>
                  <span><strong>%SMYS:</strong> %{fmtNum(telemetry.stress?.smysPct, 1)} (WT {fmtNum(telemetry.stress?.wt, 2)} mm)</span>
                </>
              )}
            </div>
          )}
        </>
      )}

      {/* Trench cutaway mode & camera view selector */}
      <div className="section-filter-bar">
        <span className="muted" style={{ fontSize: '0.8rem', fontWeight: 700, alignSelf: 'center' }}>Kanal Modu:</span>
        {[
          { id: 'open_trench', label: 'Açık Kanal' },
          { id: 'cutaway', label: 'Yarım Kesit (Boru Aksı)' },
          { id: 'xray', label: 'Şeffaf Zemin' },
        ].map((m) => (
          <button
            key={m.id}
            type="button"
            className={`filter-pill ${trenchMode === m.id ? 'active' : ''}`}
            onClick={() => setTrenchMode(m.id)}
          >
            {m.label}
          </button>
        ))}

        <span className="muted" style={{ fontSize: '0.8rem', fontWeight: 700, alignSelf: 'center', marginLeft: 8 }}>
          <Camera size={13} style={{ verticalAlign: 'middle', marginRight: 4 }} />
          Bakış:
        </span>
        {[
          { id: 'overview', label: 'Genel Bakış (1)' },
          { id: 'trench', label: 'Yakın Kesit (2)' },
          { id: 'side', label: 'Yan Profil (3)' },
        ].map((cam) => (
          <button
            key={cam.id}
            type="button"
            className={`filter-pill ${cameraPreset === cam.id ? 'active' : ''}`}
            onClick={() => {
              setCameraPreset(cam.id);
              applyCameraPreset(cam.id);
            }}
          >
            {cam.label}
          </button>
        ))}
      </div>

      {/* Full pipeline vs single section selector */}
      {mode === 'sections' && sections.length > 0 && (
        <div className="section-filter-bar">
          <button
            type="button"
            className={`filter-pill ${focusSectionNo === 'all' ? 'active' : ''}`}
            onClick={() => setFocusSection('all')}
          >
            Hattın Tamamı ({sections.length} Bölüm)
          </button>
          {sections.map((sec, idx) => {
            const c = sec.feasible ? SECTION_COLORS[idx % SECTION_COLORS.length] : '#dc2626';
            const isSel = Number(focusSectionNo) === sec.section_no;
            return (
              <button
                key={sec.section_no}
                type="button"
                className={`filter-pill ${isSel ? 'active' : ''}`}
                style={isSel ? { background: c, borderColor: c, color: '#fff' } : { borderColor: c }}
                onClick={() => setFocusSection(String(sec.section_no))}
              >
                {sec.label}: {sec.start_kp_formatted}–{sec.end_kp_formatted}
              </button>
            );
          })}
        </div>
      )}

      {activeSection && (
        <div className="focus-banner">
          <strong>{activeSection.label}</strong>
          <span>KP {activeSection.start_kp_formatted} → {activeSection.end_kp_formatted}</span>
          <span>Uzunluk: {fmtNum(activeSection.length_m, 1)} m</span>
          <span>Hacim: {fmtNum(activeSection.volume_m3, 1)} m³</span>
          <span>Kot: {fmtNum(activeSection.min_elevation_m, 1)} / {fmtNum(activeSection.max_elevation_m, 1)} m</span>
          <span>Pmin / Pmax: {fmtNum(activeSection.p_min_bar, 2)} / {fmtNum(activeSection.p_max_bar, 2)} bar</span>
          <span>%SMYS: {fmtNum(activeSection.smys_utilization_pct, 1)}%</span>
          <span>Başlık (1.33×): {fmtNum(activeSection.header_rating_bar, 1)} bar</span>
        </div>
      )}

      {captureNotice && (
        <div className="alert-card ok" style={{ marginBottom: 8, padding: '8px 12px' }}>
          <span>{captureNotice}</span>
        </div>
      )}

      {webglError ? (
        <div className="alert-card warning">{webglError}</div>
      ) : (
        <div className="viewport-3d-wrap">
          <div ref={mountRef} className="viewport-3d" />
          {mode === 'sections' && sections.length > 0 && pipeColorMode === 'smys' && (
            <div className="smys-colorbar" aria-label="Hoop Stres SMYS Renk Skalası">
              <strong>Hoop Stres / SMYS</strong>
              <div className="smys-colorbar-bar" />
              <div className="smys-colorbar-ticks">
                <span>&lt;70%</span>
                <span>85%</span>
                <span>95%</span>
                <span>100%</span>
                <span>&gt;100%</span>
              </div>
            </div>
          )}
          {inspectedPoint && (
            <div className="inspect-badge-3d">
              <div>
                <strong>{inspectedPoint.title}</strong>
                <div style={{ opacity: 0.9 }}>{inspectedPoint.detail}</div>
              </div>
              {inspectedPoint.sectionNo && onSelectSectionNo && (
                <button
                  type="button"
                  className="filter-pill active"
                  onClick={() => onSelectSectionNo(String(inspectedPoint.sectionNo))}
                >
                  Odakla
                </button>
              )}
              <button
                type="button"
                aria-label="İnceleme kutusunu kapat"
                className="icon-btn"
                style={{ color: '#fff' }}
                onClick={() => setInspectedPoint(null)}
              >
                <X size={14} />
              </button>
            </div>
          )}
        </div>
      )}

      <div className="legend-row">
        <span><i className="dot" style={{ background: '#557343' }} /> Doğal Yeryüzü</span>
        <span><i className="dot" style={{ background: '#d8bc84' }} /> Kum Yastıklama</span>
        <span><i className="dot" style={{ background: '#facc15' }} /> İkaz Bandı</span>
        <span><i className="dot" style={{ background: '#059669' }} /> Sıcaklık Probu</span>
        <span><i className="dot" style={{ background: '#2563eb' }} /> Test Başlığı</span>
        <span><i className="dot" style={{ background: '#06b6d4' }} /> Tepe (Pmin)</span>
        <span><i className="dot" style={{ background: '#ef4444' }} /> Dip (Max %SMYS)</span>
        <span><i className="dot" style={{ background: '#f97316' }} /> SOME / Geçişler</span>
      </div>
    </div>
  );
}
