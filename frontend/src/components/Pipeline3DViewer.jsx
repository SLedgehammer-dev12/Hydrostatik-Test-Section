import React, { useEffect, useMemo, useRef, useState } from 'react';
import * as THREE from 'three';
import { OrbitControls } from 'three/examples/jsm/controls/OrbitControls.js';
import { Box, RotateCcw, Eye, Thermometer, Camera, Tag, Compass, Ruler, Maximize2, Minimize2 } from 'lucide-react';
import { fmtNum, formatKp, parseKpInput, SECTION_COLORS } from '../utils/formatters.js';
import { buildTerrainAndTrench, computeTrenchLevels, createEarthTextures } from '../utils/terrain3d.js';
import { buildFeature3D } from '../utils/features3d.js';

const WT_COLORS = ['#0284c7', '#0d9488', '#d97706', '#7c3aed', '#db2777'];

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

export default function Pipeline3DViewer({
  profile,
  plan = null,
  lockedSplits = [],
  mode = 'profile', // 'profile' | 'sections'
}) {
  const mountRef = useRef(null);
  const controlsRef = useRef(null);
  const cameraRef = useRef(null);
  const sunRef = useRef(null);
  const prevTrueKpRef = useRef(null);

  const [focusSectionNo, setFocusSectionNo] = useState('all');
  const [isFullscreen, setIsFullscreen] = useState(false);
  const [scaleMode, setScaleMode] = useState('schematic'); // 'schematic' | 'true_1_1'
  const [axisMode, setAxisMode] = useState('3d_curved'); // '3d_curved' | 'straight'
  const [trueScaleKp, setTrueScaleKp] = useState(0);
  const [manualKpText, setManualKpText] = useState('0+000');
  const [horizontalScale, setHorizontalScale] = useState(2.5);
  const [verticalExag, setVerticalExag] = useState(6);
  const [trenchMode, setTrenchMode] = useState('open_trench'); // 'open_trench' | 'cutaway' | 'xray'
  const [cameraPreset, setCameraPreset] = useState('overview'); // 'overview' | 'trench' | 'side'
  const [showTerrain, setShowTerrain] = useState(true);
  const [showProbes, setShowProbes] = useState(true);
  const [showFeatureLabels, setShowFeatureLabels] = useState(true);
  const [webglError, setWebglError] = useState('');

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
      setFocusSectionNo('all');
    }
  }, [sections, focusSectionNo]);

  // When a specific test section is selected, slice points/features/water sources to isolate ONLY that section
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
      if (prev >= sceneTransform.minKp && prev <= sceneTransform.maxKp && prev !== 0) return prev;
      return Math.round(sceneTransform.midKp);
    });
  }, [sceneTransform.minKp, sceneTransform.maxKp, sceneTransform.midKp]);

  const pipeRadius = useMemo(() => {
    const odM = (profile?.od_mm || 406.4) / 1000.0;
    if (isTrueScale) return odM * 0.5;
    return Math.min(0.58, Math.max(0.30, odM * 0.92));
  }, [profile?.od_mm, isTrueScale]);

  const toWorld = (kp, elev) => {
    const { midKp, midEl, midPlanX, midPlanZ, worldScale, vertScale, effVerticalExag } = sceneTransform;
    const y = (elev - midEl) * vertScale * effVerticalExag;
    if (isCurved) {
      const { planX, planZ } = interpolatePlanAt(viewPoints, kp);
      return new THREE.Vector3((planX - midPlanX) * worldScale, y, -(planZ - midPlanZ) * worldScale);
    }
    return new THREE.Vector3((kp - midKp) * worldScale, y, 0);
  };

  const toPipeWorld = (kp, pipeElevOverride = null) => {
    const groundEl = interpolateElevAt(viewPoints, kp, false);
    const rawPipeEl = pipeElevOverride !== null ? pipeElevOverride : interpolateElevAt(viewPoints, kp, true);
    const gW = toWorld(kp, groundEl);
    const pW = toWorld(kp, rawPipeEl);
    if (!showTerrain) return pW;
    const { seatedPipeY } = computeTrenchLevels(gW.y, pW.y, pipeRadius, isTrueScale);
    return new THREE.Vector3(pW.x, seatedPipeY, pW.z);
  };

  const getTangentAt = (kp) => {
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
  };

  const applyCameraPreset = (preset = cameraPreset, kpOverride = null) => {
    const cam = cameraRef.current;
    const ctrl = controlsRef.current;
    if (!cam || !ctrl) return;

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
  };

  // Pan camera smoothly when user drags the 1:1 KP Gezinti slider
  useEffect(() => {
    if (!isTrueScale) {
      prevTrueKpRef.current = trueScaleKp;
      return;
    }
    const cam = cameraRef.current;
    const ctrl = controlsRef.current;
    if (!cam || !ctrl || prevTrueKpRef.current === null) {
      prevTrueKpRef.current = trueScaleKp;
      return;
    }
    if (Math.abs(prevTrueKpRef.current - trueScaleKp) < 1) return;
    const pOld = toPipeWorld(prevTrueKpRef.current);
    const pNew = toPipeWorld(trueScaleKp);
    const delta = new THREE.Vector3().subVectors(pNew, pOld);
    ctrl.target.add(delta);
    cam.position.add(delta);
    if (sunRef.current) {
      sunRef.current.position.add(delta);
      sunRef.current.target.position.copy(pNew);
      sunRef.current.target.updateMatrixWorld();
    }
    ctrl.update();
    prevTrueKpRef.current = trueScaleKp;
  }, [trueScaleKp, isTrueScale]);

  useEffect(() => {
    const container = mountRef.current;
    if (!container || points.length < 2) return;

    let renderer;
    try {
      renderer = new THREE.WebGLRenderer({
        antialias: true,
        alpha: false,
        logarithmicDepthBuffer: isTrueScale,
      });
    } catch {
      setWebglError('Tarayıcıda WebGL başlatılamadı.');
      return;
    }
    setWebglError('');

    const w = container.clientWidth || 900;
    const h = container.clientHeight || 440;
    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    renderer.setSize(w, h);
    renderer.shadowMap.enabled = true;
    renderer.shadowMap.type = THREE.PCFSoftShadowMap;
    renderer.setClearColor(0xdbeafe, 1);
    container.innerHTML = '';
    container.appendChild(renderer.domElement);

    const scene = new THREE.Scene();
    const fogNear = isTrueScale
      ? Math.max(1200, sceneTransform.spanKp * 0.35)
      : 260 * Math.max(1, horizontalScale * 0.55);
    const fogFar = isTrueScale
      ? Math.max(4500, sceneTransform.spanKp * 1.1)
      : 860 * Math.max(1, horizontalScale * 0.65);
    scene.fog = new THREE.Fog(0xdbeafe, fogNear, fogFar);

    const cameraFar = isTrueScale ? Math.max(6000, sceneTransform.spanKp * 1.5) : 1400;
    const camera = new THREE.PerspectiveCamera(44, w / h, isTrueScale ? 0.25 : 0.1, cameraFar);
    cameraRef.current = camera;

    const controls = new OrbitControls(camera, renderer.domElement);
    controls.enableDamping = true;
    controls.dampingFactor = 0.08;
    controls.maxDistance = isTrueScale ? Math.max(1800, sceneTransform.spanKp * 1.2) : 540;
    controls.minDistance = isTrueScale ? 0.8 : 4;
    controls.maxPolarAngle = Math.PI * 0.49;
    controlsRef.current = controls;

    // Daylight studio + outdoor hemisphere lighting
    const hemi = new THREE.HemisphereLight(0xf0f9ff, 0x8a6e4b, 0.85);
    scene.add(hemi);

    const sunFocus = isTrueScale
      ? toWorld(
          Math.min(sceneTransform.maxKp, Math.max(sceneTransform.minKp, trueScaleKp)),
          sceneTransform.midEl
        )
      : new THREE.Vector3(0, sceneTransform.midEl, 0);
    const sun = new THREE.DirectionalLight(0xfff7ed, 1.35);
    sun.position.set(sunFocus.x + 45, sunFocus.y + 75, sunFocus.z + 55);
    sun.target.position.copy(sunFocus);
    scene.add(sun.target);
    sun.castShadow = true;
    sun.shadow.mapSize.set(1024, 1024);
    const shadowHalf = isTrueScale ? 45 : 65 * horizontalScale;
    sun.shadow.camera.near = 10;
    sun.shadow.camera.far = 360;
    sun.shadow.camera.left = -shadowHalf;
    sun.shadow.camera.right = shadowHalf;
    sun.shadow.camera.top = shadowHalf;
    sun.shadow.camera.bottom = -shadowHalf;
    scene.add(sun);
    sunRef.current = sun;

    const fill = new THREE.DirectionalLight(0xbae6fd, 0.45);
    fill.position.set(sunFocus.x - 45, sunFocus.y + 25, sunFocus.z - 55);
    scene.add(fill);

    const disposables = [];
    const track = (obj) => {
      disposables.push(obj);
      return obj;
    };

    const targetSampleCount = isCurved || isTrueScale ? 360 : 260;
    const step = Math.max(1, Math.floor(viewPoints.length / targetSampleCount));
    const sampled = viewPoints.filter((_, idx) => idx % step === 0 || idx === viewPoints.length - 1);
    const crossingKps = viewFeatures.map((f) => 0.5 * (f.kp_start_m + f.kp_end_m));

    // 1. Procedural realistic earth terrain + excavated trench + sand bedding + strata block
    if (showTerrain && sampled.length >= 2) {
      const texScale = isTrueScale ? Math.max(4, sceneTransform.spanKp / 160) : horizontalScale;
      const textures = createEarthTextures(texScale);
      track(textures.earthMap);
      track(textures.earthBump);
      track(textures.strataMap);
      track(textures.sandMap);

      const { group: terrainGroup, disposables: tDisposables } = buildTerrainAndTrench({
        sampledPoints: sampled,
        toWorld,
        pipeRadius,
        minElev: sceneTransform.minEl,
        maxElev: sceneTransform.maxEl,
        spanKp: sceneTransform.spanKp,
        trenchMode,
        textures,
        crossingKps,
        isTrueScale,
        isCurved,
      });
      disposables.push(...tDisposables);
      scene.add(terrainGroup);
    }

    // 2. Render pipeline tubes seated flush on trench floor (piecewise linear matches terrain stations exactly)
    const addPipeTube = (segPts, colorHex, opacity = 1.0, radius = pipeRadius) => {
      if (segPts.length < 2) return;
      const maxPts = isCurved || isTrueScale ? 360 : 220;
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
      const geo = track(new THREE.TubeGeometry(curvePath, tubularSegments, radius, 14, false));
      const mat = track(
        new THREE.MeshStandardMaterial({
          color: colorHex,
          metalness: 0.32,
          roughness: 0.46,
          transparent: opacity < 1.0,
          opacity,
        })
      );
      const mesh = new THREE.Mesh(geo, mat);
      mesh.castShadow = opacity >= 0.9;
      scene.add(mesh);
    };

    if (mode === 'sections' && sections.length > 0) {
      const visibleSections = activeSection ? [activeSection] : sections;
      visibleSections.forEach((sec) => {
        const secIdx = Math.max(0, sections.findIndex((s) => s.section_no === sec.section_no));
        const baseHex = sec.feasible ? SECTION_COLORS[secIdx % SECTION_COLORS.length] : '#dc2626';
        const segPts = sliceSegmentPoints(sampled, sec.start_kp_m, sec.end_kp_m);
        addPipeTube(segPts, new THREE.Color(baseHex), 1.0, pipeRadius);

        if (showProbes && sec.probes?.length) {
          const prR = isTrueScale ? 0.045 : 0.11;
          const prH = isTrueScale ? 1.8 : 2.8;
          const probeGeo = track(new THREE.CylinderGeometry(prR, prR, prH, 8));
          const probeTipGeo = track(new THREE.SphereGeometry(prR * 2.2, 10, 10));
          const probeMat = track(new THREE.MeshStandardMaterial({ color: 0x059669, roughness: 0.4 }));
          sec.probes.forEach((pr) => {
            const pos = toPipeWorld(pr.kp_m);
            const pin = new THREE.Mesh(probeGeo, probeMat);
            pin.position.set(pos.x, pos.y + prH * 0.52, pos.z);
            scene.add(pin);
            const tip = new THREE.Mesh(probeTipGeo, probeMat);
            tip.position.set(pos.x, pos.y + prH * 1.04, pos.z);
            scene.add(tip);
          });
        }
      });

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
        scene.add(ring);

        const postH = isTrueScale ? 2.6 : 4.6;
        const postGeo = track(new THREE.CylinderGeometry(tubeR * 0.85, tubeR * 0.85, postH, 8));
        const post = new THREE.Mesh(postGeo, ringMat);
        post.position.set(pos.x, pos.y + postH * 0.5, pos.z);
        scene.add(post);
      });
    } else if (profile?.wt_segments?.length) {
      const distinctWts = [...new Set(profile.wt_segments.map((s) => Number(s.wall_thickness_mm.toFixed(2))))];
      profile.wt_segments.forEach((seg) => {
        const wtIdx = Math.max(0, distinctWts.indexOf(Number(seg.wall_thickness_mm.toFixed(2))));
        const segPts = sliceSegmentPoints(sampled, seg.start_kp_m, seg.end_kp_m);
        addPipeTube(segPts, new THREE.Color(WT_COLORS[wtIdx % WT_COLORS.length]), 1.0, pipeRadius);
      });
    } else {
      const fullPts = sampled.map((p) => [p.kp_m, p.pipe_elev_m ?? p.ground_elev_m]);
      addPipeTube(fullPts, 0x0284c7, 1.0, pipeRadius);
    }

    // 3. Type-specific 3D Crossings & Stations (only those inside active section when isolated)
    const labelSprites = [];
    viewFeatures.forEach((feat) => {
      const { group: featGroup, disposables: fDisposables, labelSprite } = buildFeature3D(feat, {
        interpolateElevAt,
        points: viewPoints,
        toWorld,
        toPipeWorld,
        getTangentAt,
        worldScale: sceneTransform.worldScale,
        pipeRadius,
        showLabels: showFeatureLabels,
        trenchMode,
        isTrueScale,
        isCurved,
      });
      disposables.push(...fDisposables);
      if (labelSprite) labelSprites.push(labelSprite);
      scene.add(featGroup);
    });

    // 4. Water Sources (oriented along pipeline normal)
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
      scene.add(cone);
    });

    // 5. Horizontal Curve (SOME / Kurp) markers when 3-axis curved alignment is active
    if (isCurved && viewCurves.length > 0) {
      const someMat = track(new THREE.MeshStandardMaterial({ color: 0xf97316, roughness: 0.45 }));
      const markerGeo = track(new THREE.CylinderGeometry(isTrueScale ? 0.14 : 0.32, isTrueScale ? 0.14 : 0.32, isTrueScale ? 2.2 : 3.2, 10));
      const capGeo = track(new THREE.OctahedronGeometry(isTrueScale ? 0.32 : 0.62, 0));
      viewCurves.forEach((c) => {
        if ((c.radius_m || 0) <= 0) return;
        const gEl = interpolateElevAt(viewPoints, c.kp_m, false);
        const pos = toWorld(c.kp_m, gEl);
        const tan = getTangentAt(c.kp_m);
        const rightN = { x: -tan.z, z: tan.x };
        const lat = trenchMode === 'cutaway' ? 2.8 : -2.8;
        const post = new THREE.Mesh(markerGeo, someMat);
        post.position.set(pos.x + rightN.x * lat, pos.y + (isTrueScale ? 1.1 : 1.6), pos.z + rightN.z * lat);
        scene.add(post);
        const cap = new THREE.Mesh(capGeo, someMat);
        cap.position.set(pos.x + rightN.x * lat, pos.y + (isTrueScale ? 2.3 : 3.3), pos.z + rightN.z * lat);
        scene.add(cap);
      });
    }

    prevTrueKpRef.current = Math.min(sceneTransform.maxKp, Math.max(sceneTransform.minKp, trueScaleKp));
    applyCameraPreset(cameraPreset);

    const tmpProj = new THREE.Vector3();
    const updateLabelsDeclutter = () => {
      if (labelSprites.length === 0) return;
      const vw = renderer.domElement.clientWidth || w;
      const vh = renderer.domElement.clientHeight || h;

      const candidates = [];
      for (let i = 0; i < labelSprites.length; i++) {
        const sp = labelSprites[i];
        const dist = camera.position.distanceTo(sp.position);
        // Keep height & world scale proportional to camera distance so labels stay compact when zooming in
        const hoverY = Math.min(sp.userData.baseOffsetY, Math.max(0.9, dist * 0.065));
        sp.position.y = sp.userData.groundY + hoverY;
        const worldH = Math.min(2.2, Math.max(0.14, dist * 0.052));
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

      // Highest priority & closest labels win; hide overlapping ones until zoomed closer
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

    let animId = 0;
    const animate = () => {
      animId = requestAnimationFrame(animate);
      controls.update();
      updateLabelsDeclutter();
      renderer.render(scene, camera);
    };
    animate();

    const ro = new ResizeObserver((entries) => {
      for (const entry of entries) {
        const cw = entry.contentRect.width;
        const ch = entry.contentRect.height;
        if (cw > 10 && ch > 10) {
          camera.aspect = cw / ch;
          camera.updateProjectionMatrix();
          renderer.setSize(cw, ch);
        }
      }
    });
    ro.observe(container);

    return () => {
      cancelAnimationFrame(animId);
      ro.disconnect();
      controls.dispose();
      sunRef.current = null;
      disposables.forEach((d) => {
        if (typeof d.dispose === 'function') d.dispose();
      });
      renderer.dispose();
    };
  }, [
    viewPoints,
    viewFeatures,
    viewWaterSources,
    viewCurves,
    activeSection,
    sections,
    plan,
    lockedSplits,
    mode,
    focusSectionNo,
    scaleMode,
    axisMode,
    isTrueScale,
    isCurved,
    horizontalScale,
    verticalExag,
    trenchMode,
    cameraPreset,
    showTerrain,
    showProbes,
    showFeatureLabels,
    profile,
    sceneTransform,
  ]);

  useEffect(() => {
    if (!isFullscreen) return undefined;
    const prevOverflow = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    const handleKey = (e) => {
      if (e.key === 'Escape') setIsFullscreen(false);
    };
    window.addEventListener('keydown', handleKey);
    return () => {
      document.body.style.overflow = prevOverflow;
      window.removeEventListener('keydown', handleKey);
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

  if (points.length < 2) return null;

  return (
    <div className={`card${isFullscreen ? ' card-3d-fullscreen' : ''}`}>
      <div className="card-header">
        <div>
          <h3 className="title-with-icon">
            <Box size={18} />
            <span>3D Boru Hattı, Kanal Yapısı ve Arazi Görünümü</span>
          </h3>
          <p className="muted">
            Trapez kazı kanalı, kum yastıklama, jeolojik zemin katmanları ve gömülü/açık boru hattı 3D görünümü.
          </p>
        </div>

        <div className="toolbar">
          <label className="slider-control" style={isTrueScale ? { opacity: 0.45 } : undefined}>
            <span>Yatay Ölçek: {isTrueScale ? '1:1' : `${horizontalScale.toFixed(1)}x`}</span>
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
          <label className="slider-control" style={isTrueScale ? { opacity: 0.45 } : undefined}>
            <span>Düşey Ölçek: {isTrueScale ? '1:1' : `${verticalExag}x`}</span>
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
            Geçiş Etiketleri
          </button>
          <button type="button" className="btn btn-outline" onClick={() => applyCameraPreset(cameraPreset)}>
            <RotateCcw size={15} />
            Kamerayı Sıfırla
          </button>
          <button
            type="button"
            className={`btn ${isFullscreen ? 'btn-accent' : 'btn-outline'}`}
            onClick={() => setIsFullscreen((v) => !v)}
            title={isFullscreen ? 'Tam ekrandan çık (ESC)' : '3D Görünümü Tam Sayfa Yap'}
          >
            {isFullscreen ? <Minimize2 size={15} /> : <Maximize2 size={15} />}
            {isFullscreen ? 'Küçült (ESC)' : 'Tam Sayfa'}
          </button>
        </div>
      </div>

      {/* Scale Mode (Schematic vs True 1:1) & Axis Mode (3-Axis Curved vs Straight) */}
      <div className="section-filter-bar">
        <span className="muted" style={{ fontSize: '0.8rem', fontWeight: 700, alignSelf: 'center' }}>
          <Ruler size={13} style={{ verticalAlign: 'middle', marginRight: 4 }} />
          Ölçek Modu:
        </span>
        {[
          { id: 'schematic', label: 'Şematik' },
          { id: 'true_1_1', label: '1:1 Gerçek Ölçek (1 birim = 1 m)' },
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

        <span className="muted" style={{ fontSize: '0.8rem', fontWeight: 700, alignSelf: 'center', marginLeft: 10 }}>
          <Compass size={13} style={{ verticalAlign: 'middle', marginRight: 4 }} />
          Güzergâh Ekseni:
        </span>
        <button
          type="button"
          className={`filter-pill ${isCurved ? 'active' : ''}`}
          disabled={!hasPlanCoords}
          style={!hasPlanCoords ? { opacity: 0.5, cursor: 'not-allowed' } : undefined}
          title={hasPlanCoords ? 'Pafta kurp/SOME verisiyle 3 eksende göster' : 'Yüklenen dosyada yatay kurp / koordinat bulunamadı'}
          onClick={() => setAxisMode('3d_curved')}
        >
          3 Eksen (Kurplu{curveCount > 0 ? ` • ${curveCount} kurp` : ''})
        </button>
        <button
          type="button"
          className={`filter-pill ${!isCurved ? 'active' : ''}`}
          onClick={() => setAxisMode('straight')}
        >
          Düz Eksen
        </button>
      </div>

      {isTrueScale && (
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
                step={Math.max(5, Math.round(sceneTransform.spanKp / 400))}
                value={Math.min(sceneTransform.maxKp, Math.max(sceneTransform.minKp, trueScaleKp))}
                onChange={(e) => setTrueScaleKp(Number(e.target.value))}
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

        <span className="muted" style={{ fontSize: '0.8rem', fontWeight: 700, alignSelf: 'center', marginLeft: 10 }}>
          <Camera size={13} style={{ verticalAlign: 'middle', marginRight: 4 }} />
          Bakış:
        </span>
        {[
          { id: 'overview', label: 'Genel Bakış' },
          { id: 'trench', label: 'Kanal Yakın Kesit' },
          { id: 'side', label: 'Yan Profil' },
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
            onClick={() => setFocusSectionNo('all')}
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
                onClick={() => setFocusSectionNo(String(sec.section_no))}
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
          <span>%SMYS: %{fmtNum(activeSection.smys_utilization_pct, 1)}</span>
        </div>
      )}

      {webglError ? (
        <div className="alert-card warning">{webglError}</div>
      ) : (
        <div ref={mountRef} className="viewport-3d" />
      )}

      <div className="legend-row">
        <span><i className="dot" style={{ background: '#557343' }} /> Doğal Yeryüzü</span>
        <span><i className="dot" style={{ background: '#d8bc84' }} /> Kum Yastıklama</span>
        <span><i className="dot" style={{ background: '#facc15' }} /> İkaz Bandı</span>
        <span><i className="dot" style={{ background: '#0284c7' }} /> Sulu Dere / Su Kaynağı</span>
        <span><i className="dot" style={{ background: '#1e293b' }} /> Karayolu (Asfalt + Korkuluk)</span>
        <span><i className="dot" style={{ background: '#78716c' }} /> Kuru Dere / Demiryolu</span>
        <span><i className="dot" style={{ background: '#f59e0b' }} /> HDD Sondaj</span>
        <span><i className="dot" style={{ background: '#7c3aed' }} /> Pig / Vana İstasyonu</span>
      </div>
    </div>
  );
}
