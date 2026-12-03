import * as THREE from 'three';
import { FEATURE_LABELS, formatKp } from './formatters.js';
import {
  classifyWaterCrossingVisual,
  createMeanderParams,
  resolveCrossingProtection,
  sampleMeanderPoint,
} from './waterCrossingGeometry.js';

export function createLabelSprite(title, subtitle, accentHex, track) {
  const canvas = document.createElement('canvas');
  canvas.width = 512;
  canvas.height = 128;
  const ctx = canvas.getContext('2d');

  ctx.fillStyle = 'rgba(15, 23, 42, 0.88)';
  ctx.beginPath();
  ctx.roundRect(12, 14, 488, 96, 22);
  ctx.fill();

  ctx.strokeStyle = accentHex;
  ctx.lineWidth = 6;
  ctx.stroke();

  ctx.fillStyle = accentHex;
  ctx.beginPath();
  ctx.arc(46, 62, 13, 0, Math.PI * 2);
  ctx.fill();

  ctx.fillStyle = '#f8fafc';
  ctx.font = 'bold 28px -apple-system, BlinkMacSystemFont, sans-serif';
  ctx.textBaseline = 'middle';
  ctx.fillText(title.slice(0, 26), 74, 46);

  ctx.fillStyle = '#cbd5e1';
  ctx.font = '600 21px -apple-system, BlinkMacSystemFont, sans-serif';
  ctx.fillText(subtitle.slice(0, 34), 74, 82);

  const tex = track(new THREE.CanvasTexture(canvas));
  tex.colorSpace = THREE.SRGBColorSpace;
  const mat = track(new THREE.SpriteMaterial({ map: tex, transparent: true, depthTest: false }));
  const sprite = new THREE.Sprite(mat);
  sprite.scale.set(9.2, 2.3, 1);
  return sprite;
}

function createWaterTexture(track) {
  const canvas = document.createElement('canvas');
  canvas.width = 256;
  canvas.height = 256;
  const ctx = canvas.getContext('2d');

  const grad = ctx.createLinearGradient(0, 0, 256, 0);
  grad.addColorStop(0, '#075985');
  grad.addColorStop(0.5, '#0284c7');
  grad.addColorStop(1, '#075985');
  ctx.fillStyle = grad;
  ctx.fillRect(0, 0, 256, 256);

  for (let i = 0; i < 65; i++) {
    const x = ((i * 53) % 236) + 10;
    const y = (i * 89) % 256;
    const h = 24 + ((i * 31) % 52);
    ctx.fillStyle = i % 3 === 0 ? 'rgba(224, 242, 254, 0.36)' : 'rgba(56, 189, 248, 0.28)';
    ctx.fillRect(x, y, 3, h);
    if (y + h > 256) {
      ctx.fillRect(x, 0, 3, (y + h) - 256);
    }
  }

  const tex = track(new THREE.CanvasTexture(canvas));
  tex.wrapS = THREE.ClampToEdgeWrapping;
  tex.wrapT = THREE.RepeatWrapping;
  tex.repeat.set(1, 5);
  tex.colorSpace = THREE.SRGBColorSpace;
  return tex;
}

function addCasingSleeve(group, spanW, pipePos, pipeRadius, colorHex, pipePitchRad, track) {
  const sleeveGeo = track(
    new THREE.CylinderGeometry(pipeRadius * 1.42, pipeRadius * 1.42, Math.max(spanW, 2.4), 16, 1, true)
  );
  const sleeveMat = track(
    new THREE.MeshStandardMaterial({
      color: colorHex,
      metalness: 0.45,
      roughness: 0.42,
      transparent: true,
      opacity: 0.72,
      side: THREE.DoubleSide,
    })
  );
  const sleeve = new THREE.Mesh(sleeveGeo, sleeveMat);
  sleeve.rotation.z = Math.PI / 2 - pipePitchRad;
  sleeve.position.copy(pipePos);
  group.add(sleeve);
}

/**
 * Return Z spans for surface crossing strips according to trenchMode:
 * - open_trench: two wings outside the trench banks (leaving trench top 100% open & unobstructed)
 * - cutaway: sliced at pipe axis z = +0.03 .. +24
 * - xray: full span -24 .. +24
 */
function getSurfaceSpans(trenchMode, pipeRadius = 0.62, isTrueScale = false, isCurved = false) {
  const outer = isTrueScale ? 18.0 : isCurved ? 13.5 : 24.0;
  const topBank = isTrueScale ? Math.max(pipeRadius + 1.15, 1.35) + 0.08 : 2.65;
  const cutEdge = isTrueScale ? 0.02 : 0.03;
  if (trenchMode === 'open_trench') {
    return [
      { zMin: -outer, zMax: -topBank },
      { zMin: topBank, zMax: outer },
    ];
  }
  if (trenchMode === 'cutaway') {
    return [{ zMin: cutEdge, zMax: outer }];
  }
  return [{ zMin: -outer, zMax: outer }];
}

/**
 * Return continuous Z span for over-pipe water crossings so water/canal never gets
 * split by an open trench while keeping the `cutaway` front plane open.
 */
function getContinuousWaterSpans(trenchMode, isTrueScale = false, isCurved = false) {
  const outer = isTrueScale ? 18.0 : isCurved ? 13.5 : 24.0;
  const cutEdge = isTrueScale ? 0.02 : 0.03;
  if (trenchMode === 'cutaway') {
    return [{ zMin: cutEdge, zMax: outer }];
  }
  return [{ zMin: -outer, zMax: outer }];
}

/**
 * Build a custom BufferGeometry ribbon following the deterministic meandering centerline x(z)
 * with arc-length UV progression along `v` so flowing water textures follow river bends.
 */
function buildMeanderRibbon(
  group,
  zMin,
  zMax,
  params,
  { leftOffsetFn, rightOffsetFn, yLeft, yRight, uvScaleV = 4.5, doubleSided = false },
  material,
  track,
  receiveShadow = false
) {
  const lenZ = zMax - zMin;
  if (lenZ <= 0.1) return;
  const steps = Math.max(16, Math.round(lenZ * 1.4));
  const positions = [];
  const uvs = [];
  const indices = [];

  let arcLen = 0;
  let prevX = null;
  let prevZ = null;

  for (let i = 0; i <= steps; i++) {
    const t = i / steps;
    const z = zMin + lenZ * t;
    const s = sampleMeanderPoint(z, params);
    if (prevX !== null) {
      arcLen += Math.hypot(s.x - prevX, s.z - prevZ);
    }
    prevX = s.x;
    prevZ = s.z;

    const lOff = leftOffsetFn(s);
    const rOff = rightOffsetFn(s);
    const vCoord = arcLen / uvScaleV;

    positions.push(
      s.x + s.nx * lOff, yLeft, s.z + s.nz * lOff,
      s.x + s.nx * rOff, yRight, s.z + s.nz * rOff
    );
    uvs.push(0, vCoord, 1, vCoord);

    if (i < steps) {
      const a = i * 2;
      indices.push(a, a + 1, a + 2, a + 1, a + 3, a + 2);
    }
  }

  const geo = track(new THREE.BufferGeometry());
  geo.setAttribute('position', new THREE.Float32BufferAttribute(positions, 3));
  geo.setAttribute('uv', new THREE.Float32BufferAttribute(uvs, 2));
  geo.setIndex(indices);
  geo.computeVertexNormals();
  if (doubleSided && material) {
    material.side = THREE.DoubleSide;
  }
  const mesh = new THREE.Mesh(geo, material);
  mesh.receiveShadow = receiveShadow;
  group.add(mesh);
}

/**
 * Add continuous cast-in-place concrete encasement ("beton zarf") around the buried
 * pipeline strictly underneath the stream or canal floor.
 */
function addConcreteEncasement(group, lengthX, pipePos, pipeRadius, groundY, pipePitchRad, track, showCoverCushion = true) {
  const encH = pipeRadius * 2.75;
  const encZ = pipeRadius * 2.95;
  const encW = Math.max(lengthX, 3.6);
  const concreteMat = track(new THREE.MeshStandardMaterial({ color: 0xb8c2cc, roughness: 0.85 }));
  const jointMat = track(new THREE.MeshStandardMaterial({ color: 0x64748b, roughness: 0.78 }));

  const blockGeo = track(new THREE.BoxGeometry(encW, encH, encZ));
  const block = new THREE.Mesh(blockGeo, concreteMat);
  block.position.copy(pipePos);
  block.rotation.z = pipePitchRad;
  block.receiveShadow = true;
  group.add(block);

  // Subtle joint collars along the concrete jacket
  const collarCount = Math.max(2, Math.floor(encW / 2.6));
  const collarGeo = track(new THREE.BoxGeometry(0.18, encH * 1.04, encZ * 1.04));
  for (let i = 0; i <= collarCount; i++) {
    const dx = -encW * 0.45 + (encW * 0.9 * i) / collarCount;
    const collar = new THREE.Mesh(collarGeo, jointMat);
    collar.position.set(
      pipePos.x + dx,
      pipePos.y + Math.sin(pipePitchRad) * dx,
      pipePos.z
    );
    collar.rotation.z = pipePitchRad;
    group.add(collar);
  }

  // Protective compacted gravel/riprap cushion separating concrete jacket top from streambed underside
  if (showCoverCushion) {
    const encTopY = pipePos.y + encH * 0.5;
    const bedBottomY = groundY - 0.05;
    const cushionH = bedBottomY - encTopY;
    if (cushionH > 0.12) {
      const cushionMat = track(new THREE.MeshStandardMaterial({ color: 0x8d8272, roughness: 0.96 }));
      const cushionGeo = track(new THREE.BoxGeometry(encW * 0.92, cushionH, encZ * 1.15));
      const cushion = new THREE.Mesh(cushionGeo, cushionMat);
      cushion.position.set(pipePos.x, encTopY + cushionH * 0.5, 0);
      cushion.receiveShadow = true;
      group.add(cushion);
    }
  }
}

/**
 * Add spaced precast concrete saddle ballast weights ("LCW" - Local Concrete Weight)
 * seated on the buried pipe beneath dry or shallow stream crossings.
 */
function addConcreteSaddleWeights(group, lengthX, pipePos, pipeRadius, pipePitchRad, track) {
  const spanX = Math.max(lengthX, 3.2);
  const count = Math.min(7, Math.max(3, Math.round(spanX / 2.2)));
  const saddleMat = track(new THREE.MeshStandardMaterial({ color: 0x94a3b8, roughness: 0.84 }));
  const sGeo = track(new THREE.BoxGeometry(0.65, pipeRadius * 2.15, pipeRadius * 2.95));

  for (let i = 0; i < count; i++) {
    const t = count === 1 ? 0 : (i / (count - 1)) * 2 - 1;
    const dx = t * (spanX * 0.42);
    const saddle = new THREE.Mesh(sGeo, saddleMat);
    saddle.position.set(
      pipePos.x + dx,
      pipePos.y + 0.08 + Math.sin(pipePitchRad) * dx,
      pipePos.z
    );
    saddle.rotation.z = pipePitchRad;
    saddle.receiveShadow = true;
    group.add(saddle);
  }
}

/**
 * Add reinforced concrete protection slab ("CS" - Concrete Slab) buried above
 * the pipe crown underneath road and highway crossings.
 */
function addRoadConcreteSlab(group, lengthX, pipePos, pipeRadius, groundY, pipePitchRad, track) {
  const slabW = Math.max(lengthX, 3.6);
  const slabThickness = Math.max(0.24, pipeRadius * 0.45);
  const slabDepthZ = Math.max(pipeRadius * 3.8, 2.4);
  const crownClearanceY = pipePos.y + pipeRadius * 1.45 + slabThickness * 0.5;
  const maxSafeY = groundY - 0.14 - slabThickness * 0.5;
  const slabY = Math.min(maxSafeY, crownClearanceY);

  const slabMat = track(new THREE.MeshStandardMaterial({ color: 0xcbd5e1, roughness: 0.78 }));
  const rimMat = track(new THREE.MeshStandardMaterial({ color: 0x64748b, roughness: 0.72 }));

  const slabGeo = track(new THREE.BoxGeometry(slabW, slabThickness, slabDepthZ));
  const slab = new THREE.Mesh(slabGeo, slabMat);
  slab.position.set(pipePos.x, slabY, 0);
  slab.rotation.z = pipePitchRad * 0.4;
  slab.receiveShadow = true;
  group.add(slab);

  const stripGeo = track(new THREE.BoxGeometry(slabW * 0.96, slabThickness * 1.08, 0.16));
  const strip = new THREE.Mesh(stripGeo, rimMat);
  strip.position.set(pipePos.x, slabY, 0);
  strip.rotation.z = pipePitchRad * 0.4;
  group.add(strip);
}

/**
 * Populate natural boulder clusters along meandering stream/river banks,
 * placing larger stones on outer meander bends.
 */
function addMeanderBoulders(group, zMin, zMax, params, groundY, rockGeo, rockMat, outerDensity = 1.0) {
  const transforms = [];
  const dummy = new THREE.Object3D();
  const stepZ = Math.max(2.1, 2.8 / outerDensity);

  for (let rz = zMin + 1.0; rz <= zMax - 1.0; rz += stepZ) {
    const s = sampleMeanderPoint(rz, params);
    const outerSide = s.d2xDz2 >= 0 ? 1 : -1;
    for (const side of [-1, 1]) {
      const isOuter = side === outerSide;
      const countHere = isOuter ? 2 : 1;
      for (let k = 0; k < countHere; k++) {
        const dz = (k - 0.5) * 0.65;
        const sk = sampleMeanderPoint(rz + dz, params);
        const lat = side * (sk.halfW + 0.38 + (k * 0.22));
        const px = sk.x + sk.nx * lat;
        const pz = sk.z + sk.nz * lat;
        const scaleMult = (isOuter ? 1.15 : 0.82) * (0.85 + (((Math.abs(rz * 19 + k * 7) % 5) / 5) * 0.45));
        dummy.position.set(px, groundY + 0.22, pz);
        dummy.scale.set(1.15 * scaleMult, 0.68 * scaleMult, 0.95 * scaleMult);
        dummy.rotation.set(rz * 0.25 + k, rz * 0.6 + side, k * 0.4);
        dummy.updateMatrix();
        transforms.push(dummy.matrix.clone());
      }
    }
  }

  if (transforms.length > 0) {
    const inst = new THREE.InstancedMesh(rockGeo, rockMat, transforms.length);
    transforms.forEach((m, i) => inst.setMatrixAt(i, m));
    inst.instanceMatrix.needsUpdate = true;
    group.add(inst);
  }
}

/**
 * Add meandering gravel bed, sloped riprap banks, turquoise water ribbon, and boulders.
 */
function buildNaturalMeanderChannel(
  group,
  params,
  spans,
  groundY,
  { waterColor, waterOpacity, bedColor, rockGeo, rockMat, postMat, track }
) {
  const waterTex = createWaterTexture(track);
  const pebbleMat = track(new THREE.MeshStandardMaterial({ color: bedColor, roughness: 0.94 }));
  const riprapMat = track(new THREE.MeshStandardMaterial({ color: 0x64748b, roughness: 0.88 }));
  const waterMat = track(
    new THREE.MeshStandardMaterial({
      map: waterTex,
      color: waterColor,
      emissive: 0x0369a1,
      emissiveIntensity: 0.16,
      roughness: 0.12,
      metalness: 0.22,
      transparent: true,
      opacity: waterOpacity,
      side: THREE.DoubleSide,
    })
  );

  spans.forEach((span) => {
    // 1. Gravel/pebble riverbed ribbon
    buildMeanderRibbon(
      group,
      span.zMin,
      span.zMax,
      params,
      {
        leftOffsetFn: (s) => -(s.halfW + 0.95),
        rightOffsetFn: (s) => s.halfW + 0.95,
        yLeft: groundY + 0.03,
        yRight: groundY + 0.03,
      },
      pebbleMat,
      track,
      true
    );

    // 2. Left & right sloped riprap earth-stone banks
    buildMeanderRibbon(
      group,
      span.zMin,
      span.zMax,
      params,
      {
        leftOffsetFn: (s) => -(s.halfW + 1.25),
        rightOffsetFn: (s) => -s.halfW,
        yLeft: groundY + 0.28,
        yRight: groundY + 0.04,
      },
      riprapMat,
      track,
      true
    );
    buildMeanderRibbon(
      group,
      span.zMin,
      span.zMax,
      params,
      {
        leftOffsetFn: (s) => s.halfW,
        rightOffsetFn: (s) => s.halfW + 1.25,
        yLeft: groundY + 0.04,
        yRight: groundY + 0.28,
      },
      riprapMat,
      track,
      true
    );

    // 3. Curved flowing water ribbon (arc-length mapped UV)
    buildMeanderRibbon(
      group,
      span.zMin,
      span.zMax,
      params,
      {
        leftOffsetFn: (s) => -s.halfW,
        rightOffsetFn: (s) => s.halfW,
        yLeft: groundY + 0.17,
        yRight: groundY + 0.17,
        uvScaleV: 4.5,
      },
      waterMat,
      track,
      false
    );

    // 4. Outer-bend river boulders
    addMeanderBoulders(group, span.zMin, span.zMax, params, groundY, rockGeo, rockMat, 1.0);

    // 5. Yellow crossing marker posts anchored along the curved banks
    if (postMat) {
      for (const zPost of [-4.4, 4.4]) {
        if (zPost >= span.zMin && zPost <= span.zMax) {
          const s = sampleMeanderPoint(zPost, params);
          for (const side of [-1, 1]) {
            const lat = side * (s.halfW + 0.85);
            const pGeo = track(new THREE.CylinderGeometry(0.08, 0.08, 1.5, 8));
            const post = new THREE.Mesh(pGeo, postMat);
            post.position.set(s.x + s.nx * lat, groundY + 0.75, s.z + s.nz * lat);
            group.add(post);
          }
        }
      }
    }
  });
}

function addSurfaceBox(group, widthX, heightY, yCenter, xCenter, zSpan, material, track, receiveShadow = false) {
  const lenZ = zSpan.zMax - zSpan.zMin;
  if (lenZ <= 0.05) return;
  const zCenter = 0.5 * (zSpan.zMin + zSpan.zMax);
  const geo = track(new THREE.BoxGeometry(widthX, heightY, lenZ));
  const mesh = new THREE.Mesh(geo, material);
  mesh.position.set(xCenter, yCenter, zCenter);
  mesh.receiveShadow = receiveShadow;
  group.add(mesh);
}

/**
 * Build recognizable 3D engineering models for each pipeline crossing & station type.
 */
export function buildFeature3D(
  feat,
  {
    interpolateElevAt,
    points,
    toWorld,
    toPipeWorld,
    getTangentAt,
    worldScale,
    pipeRadius,
    showLabels,
    trenchMode = 'open_trench',
    isTrueScale = false,
    isCurved = false,
  }
) {
  const outerGroup = new THREE.Group();
  const group = new THREE.Group();
  outerGroup.add(group);
  const disposables = [];
  const track = (item) => {
    disposables.push(item);
    return item;
  };

  const midKp = 0.5 * (feat.kp_start_m + feat.kp_end_m);
  const groundEl = interpolateElevAt(points, midKp, false);
  const gWorld = toWorld(midKp, groundEl);
  const pWorld = toPipeWorld(midKp);
  const pWorldAhead = toPipeWorld(midKp + 5.0);
  const pWorldBehind = toPipeWorld(midKp - 5.0);
  const gWorldAhead = toWorld(midKp + 5.0, interpolateElevAt(points, midKp + 5.0, false));
  const gWorldBehind = toWorld(midKp - 5.0, interpolateElevAt(points, midKp - 5.0, false));

  const pipeHoriz = Math.max(Math.hypot(pWorldAhead.x - pWorldBehind.x, pWorldAhead.z - pWorldBehind.z), 1e-4);
  const pipePitchRad = Math.atan2(pWorldAhead.y - pWorldBehind.y, pipeHoriz);
  const groundHoriz = Math.max(Math.hypot(gWorldAhead.x - gWorldBehind.x, gWorldAhead.z - gWorldBehind.z), 1e-4);
  const groundPitchRad = Math.atan2(gWorldAhead.y - gWorldBehind.y, groundHoriz);

  const tangent = getTangentAt ? getTangentAt(midKp) : { x: 1, z: 0 };

  group.position.set(gWorld.x, 0, gWorld.z);
  group.rotation.y = Math.atan2(-tangent.z, tangent.x);

  // Local origin sits at gWorld.x, gWorld.z; use local Y = world Y
  const gPos = { x: 0, y: gWorld.y, z: 0 };
  const pPos = new THREE.Vector3(0, pWorld.y, 0);

  const rawSpan = Math.abs(feat.kp_end_m - feat.kp_start_m) * worldScale;
  const crossingW = isTrueScale ? Math.min(Math.max(rawSpan, 4.0), 120.0) : Math.max(rawSpan, 2.6);
  const surfaceSpans = getSurfaceSpans(trenchMode, pipeRadius, isTrueScale, isCurved);

  const ftype = feat.feature_type || 'special_crossing';
  const waterVisualKind = classifyWaterCrossingVisual(feat);
  const protCode = resolveCrossingProtection(feat, waterVisualKind);
  const outerExtent = isTrueScale ? 18.0 : isCurved ? 13.5 : 24.0;
  let labelAccent = '#f97316';
  let labelHeight = isTrueScale ? 4.2 : 5.2;

  if (waterVisualKind === 'canal' || waterVisualKind === 'dry_canal') {
    const isWetCanal = waterVisualKind === 'canal';
    labelAccent = isWetCanal ? '#0284c7' : '#d97706';
    const canalW = Math.max(crossingW, isTrueScale ? 4.8 : 3.8);
    const overSpans = getContinuousWaterSpans(trenchMode, isTrueScale, isCurved);
    const slabMat = track(new THREE.MeshStandardMaterial({ color: 0xcbd5e1, roughness: 0.78 }));
    const wallMat = track(new THREE.MeshStandardMaterial({ color: 0xe2e8f0, roughness: 0.72 }));
    const postMat = track(new THREE.MeshStandardMaterial({ color: 0xfacc15, roughness: 0.45 }));
    const waterTex = isWetCanal ? createWaterTexture(track) : null;
    const waterMat = isWetCanal
      ? track(
          new THREE.MeshStandardMaterial({
            map: waterTex,
            color: 0x38bdf8,
            emissive: 0x0369a1,
            emissiveIntensity: 0.16,
            roughness: 0.14,
            metalness: 0.2,
            transparent: true,
            opacity: 0.82,
          })
        )
      : null;

    overSpans.forEach((span) => {
      // Straight concrete-lined canal floor slab & raised concrete walls
      addSurfaceBox(group, canalW + 0.64, 0.22, gPos.y - 0.02, gPos.x, span, slabMat, track, true);
      for (const xSign of [-1, 1]) {
        addSurfaceBox(
          group,
          0.32,
          0.56,
          gPos.y + 0.26,
          gPos.x + xSign * (canalW * 0.5 + 0.16),
          span,
          wallMat,
          track,
          true
        );
      }
      if (isWetCanal && waterMat) {
        addSurfaceBox(group, canalW, 0.2, gPos.y + 0.16, gPos.x, span, waterMat, track);
      }
      for (const zPost of [-4.2, 4.2]) {
        if (zPost >= span.zMin && zPost <= span.zMax) {
          for (const xSign of [-1, 1]) {
            const pGeo = track(new THREE.CylinderGeometry(0.08, 0.08, 1.45, 8));
            const post = new THREE.Mesh(pGeo, postMat);
            post.position.set(gPos.x + xSign * (canalW * 0.5 + 0.62), gPos.y + 0.72, zPost);
            group.add(post);
          }
        }
      }
    });

    // Concrete encasement ("beton zarf") strictly underneath the canal floor slab
    addConcreteEncasement(group, canalW + 2.8, pPos, pipeRadius, gPos.y, pipePitchRad, track, true);
  } else if (waterVisualKind === 'meander_stream') {
    labelAccent = '#0ea5e9';
    const streamW = Math.max(crossingW, isTrueScale ? 5.6 : 4.4);
    const params = createMeanderParams(feat.kp_start_m, streamW, outerExtent);
    const overSpans = getContinuousWaterSpans(trenchMode, isTrueScale, isCurved);
    const rockGeo = track(new THREE.DodecahedronGeometry(0.32, 0));
    const rockMat = track(new THREE.MeshStandardMaterial({ color: 0x94a3b8, roughness: 0.9, flatShading: true }));
    const postMat = track(new THREE.MeshStandardMaterial({ color: 0xfacc15, roughness: 0.45 }));

    buildNaturalMeanderChannel(group, params, overSpans, gPos.y, {
      waterColor: 0x38bdf8,
      waterOpacity: 0.80,
      bedColor: 0x78716c,
      rockGeo,
      rockMat,
      postMat,
      track,
    });

    // Deepened concrete protection below streambed (CCW -> continuous encasement, LCW -> saddle ballast)
    if (protCode === 'LCW') {
      addConcreteSaddleWeights(group, streamW + 2.4, pPos, pipeRadius, pipePitchRad, track);
    } else {
      addConcreteEncasement(group, streamW + 3.2, pPos, pipeRadius, gPos.y, pipePitchRad, track, true);
    }
  } else if (waterVisualKind === 'meander_dry_stream') {
    labelAccent = '#d97706';
    const chanW = Math.max(crossingW, 2.8);
    const params = createMeanderParams(feat.kp_start_m, chanW, outerExtent);
    const overSpans = getContinuousWaterSpans(trenchMode, isTrueScale, isCurved);
    const bedMat = track(new THREE.MeshStandardMaterial({ color: 0xa8a29e, roughness: 0.95 }));
    const bankMat = track(new THREE.MeshStandardMaterial({ color: 0x8d8272, roughness: 0.92 }));
    const wallMat = track(new THREE.MeshStandardMaterial({ color: 0xcbd5e1, roughness: 0.75 }));
    const rockGeo = track(new THREE.DodecahedronGeometry(0.28, 0));
    const rockMat = track(new THREE.MeshStandardMaterial({ color: 0x9ca3af, roughness: 0.92, flatShading: true }));

    overSpans.forEach((span) => {
      buildMeanderRibbon(
        group,
        span.zMin,
        span.zMax,
        params,
        {
          leftOffsetFn: (s) => -(s.halfW + 0.35),
          rightOffsetFn: (s) => s.halfW + 0.35,
          yLeft: gPos.y + 0.04,
          yRight: gPos.y + 0.04,
        },
        bedMat,
        track,
        true
      );
      buildMeanderRibbon(
        group,
        span.zMin,
        span.zMax,
        params,
        {
          leftOffsetFn: (s) => -(s.halfW + 0.95),
          rightOffsetFn: (s) => -(s.halfW + 0.2),
          yLeft: gPos.y + 0.24,
          yRight: gPos.y + 0.05,
        },
        bankMat,
        track,
        true
      );
      buildMeanderRibbon(
        group,
        span.zMin,
        span.zMax,
        params,
        {
          leftOffsetFn: (s) => s.halfW + 0.2,
          rightOffsetFn: (s) => s.halfW + 0.95,
          yLeft: gPos.y + 0.05,
          yRight: gPos.y + 0.24,
        },
        bankMat,
        track,
        true
      );
      addMeanderBoulders(group, span.zMin, span.zMax, params, gPos.y, rockGeo, rockMat, 0.75);

      for (const zWall of [-3.4, 3.4]) {
        if (zWall >= span.zMin && zWall <= span.zMax) {
          const s = sampleMeanderPoint(zWall, params);
          const wGeo = track(new THREE.BoxGeometry(s.halfW * 2 + 0.8, 0.85, 0.35));
          const wall = new THREE.Mesh(wGeo, wallMat);
          wall.position.set(s.x, gPos.y + 0.42, s.z);
          // Align stone/concrete headwall perpendicular to curved dry-wash tangent
          wall.rotation.y = Math.atan2(-s.dxDz, 1);
          wall.receiveShadow = true;
          group.add(wall);
        }
      }
    });

    if (protCode === 'CCW') {
      addConcreteEncasement(group, chanW + 2.4, pPos, pipeRadius, gPos.y, pipePitchRad, track, true);
    } else {
      addConcreteSaddleWeights(group, chanW + 2.2, pPos, pipeRadius, pipePitchRad, track);
    }
  } else if (waterVisualKind === 'river_hdd') {
    const hasSurfaceRiver =
      ftype === 'wet_stream' ||
      /\b(?:nehir|ırmak|irmak|river|akarsu|çay|cay|dere)\b/i.test(feat.name || '');
    labelAccent = hasSurfaceRiver ? '#0284c7' : '#f59e0b';
    const riverW = Math.max(crossingW, isTrueScale ? 11.0 : 8.2);
    const overSpans = getContinuousWaterSpans(trenchMode, isTrueScale, isCurved);

    if (hasSurfaceRiver) {
      const params = createMeanderParams(feat.kp_start_m, riverW, outerExtent);
      const rockGeo = track(new THREE.DodecahedronGeometry(0.36, 0));
      const rockMat = track(new THREE.MeshStandardMaterial({ color: 0x94a3b8, roughness: 0.9, flatShading: true }));
      const postMat = track(new THREE.MeshStandardMaterial({ color: 0xfacc15, roughness: 0.45 }));
      buildNaturalMeanderChannel(group, params, overSpans, gPos.y, {
        waterColor: 0x0284c7,
        waterOpacity: 0.84,
        bedColor: 0x78716c,
        rockGeo,
        rockMat,
        postMat,
        track,
      });
    }

    // Deep curved HDD bore tunnel & carrier pipe diving well beneath riverbed
    const hddSpanX = hasSurfaceRiver
      ? Math.max(riverW + 6.0, isTrueScale ? 18.0 : 12.0)
      : Math.max(crossingW + 3.0, 7.5);
    const dipDepth = isTrueScale ? Math.max(pipeRadius * 4.8, 2.6) : Math.max(pipeRadius * 3.4, 2.1);
    const halfX = hddSpanX * 0.5;
    const hddCurve = new THREE.CatmullRomCurve3([
      new THREE.Vector3(-halfX, pPos.y - Math.sin(pipePitchRad) * halfX, 0),
      new THREE.Vector3(-halfX * 0.48, pPos.y - dipDepth * 0.72, 0),
      new THREE.Vector3(0, pPos.y - dipDepth, 0),
      new THREE.Vector3(halfX * 0.48, pPos.y - dipDepth * 0.72, 0),
      new THREE.Vector3(halfX, pPos.y + Math.sin(pipePitchRad) * halfX, 0),
    ]);

    const tunnelGeo = track(new THREE.TubeGeometry(hddCurve, 32, pipeRadius * 1.92, 14, false));
    const tunnelMat = track(
      new THREE.MeshStandardMaterial({
        color: 0xf59e0b,
        metalness: 0.35,
        roughness: 0.45,
        transparent: true,
        opacity: 0.44,
        side: THREE.DoubleSide,
      })
    );
    group.add(new THREE.Mesh(tunnelGeo, tunnelMat));

    const borePipeGeo = track(new THREE.TubeGeometry(hddCurve, 32, pipeRadius * 1.02, 12, false));
    const borePipeMat = track(new THREE.MeshStandardMaterial({ color: 0x0284c7, metalness: 0.55, roughness: 0.35 }));
    group.add(new THREE.Mesh(borePipeGeo, borePipeMat));

    // Bore collar rings along HDD path
    const collarGeo = track(new THREE.TorusGeometry(pipeRadius * 1.96, Math.max(pipeRadius * 0.14, 0.08), 8, 20));
    const collarMat = track(new THREE.MeshStandardMaterial({ color: 0x334155, roughness: 0.6 }));
    for (const tCollar of [0.06, 0.5, 0.94]) {
      const pt = hddCurve.getPoint(tCollar);
      const tanC = hddCurve.getTangent(tCollar);
      const ring = new THREE.Mesh(collarGeo, collarMat);
      ring.position.copy(pt);
      ring.quaternion.setFromUnitVectors(new THREE.Vector3(0, 0, 1), tanC);
      group.add(ring);
    }

    // Entry & Exit HDD drilling pads safely outside both riverbanks
    const padMat = track(new THREE.MeshStandardMaterial({ color: 0xf59e0b, roughness: 0.5 }));
    const padOffsetX = halfX + 1.25;
    const padZ = trenchMode === 'cutaway' ? 1.25 : 0;
    for (const xSign of [-1, 1]) {
      const padGeo = track(new THREE.BoxGeometry(1.7, 0.32, 1.9));
      const pad = new THREE.Mesh(padGeo, padMat);
      pad.position.set(gPos.x + xSign * padOffsetX, gPos.y + 0.18, padZ);
      pad.receiveShadow = true;
      group.add(pad);

      const capGeo = track(new THREE.CylinderGeometry(0.42, 0.58, 0.36, 12));
      const cap = new THREE.Mesh(capGeo, padMat);
      cap.position.set(gPos.x + xSign * padOffsetX, gPos.y + 0.45, padZ);
      group.add(cap);
    }
  } else if (ftype === 'highway' || ftype === 'road') {
    const isHighway = ftype === 'highway';
    labelAccent = isHighway ? '#ef4444' : '#b45309';
    const roadW = isHighway
      ? Math.max(crossingW, isTrueScale ? 7.0 : 4.2)
      : Math.max(crossingW, isTrueScale ? 4.0 : 2.6);

    const roadMat = track(
      new THREE.MeshStandardMaterial({
        color: isHighway ? 0x1e293b : 0x927656,
        roughness: isHighway ? 0.72 : 0.94,
      })
    );
    const lineMat = track(new THREE.MeshStandardMaterial({ color: 0xf8fafc, roughness: 0.6 }));
    const railMat = track(new THREE.MeshStandardMaterial({ color: 0xcbd5e1, metalness: 0.65, roughness: 0.35 }));
    const postMat = track(new THREE.MeshStandardMaterial({ color: 0xf59e0b, roughness: 0.5 }));

    surfaceSpans.forEach((span) => {
      addSurfaceBox(group, roadW, 0.24, gPos.y + 0.14, gPos.x, span, roadMat, track, true);
      if (isHighway) {
        // Dashed white centerline inside this span
        for (const zOff of [-20, -12, -4, 4, 12, 20]) {
          const dMin = Math.max(span.zMin + 0.2, zOff - 1.7);
          const dMax = Math.min(span.zMax - 0.2, zOff + 1.7);
          if (dMax > dMin + 0.3) {
            addSurfaceBox(group, 0.18, 0.26, gPos.y + 0.15, gPos.x, { zMin: dMin, zMax: dMax }, lineMat, track);
          }
        }
        // Edge stripes + steel guardrails
        for (const xSign of [-1, 1]) {
          addSurfaceBox(group, 0.16, 0.26, gPos.y + 0.15, gPos.x + xSign * (roadW * 0.44), span, lineMat, track);
          addSurfaceBox(group, 0.14, 0.22, gPos.y + 0.65, gPos.x + xSign * (roadW * 0.52), span, railMat, track);
        }
      } else {
        for (const zSign of [-1, 1]) {
          const zPost = zSign * 4.2;
          if (zPost >= span.zMin && zPost <= span.zMax) {
            const pGeo = track(new THREE.CylinderGeometry(0.1, 0.1, 1.4, 8));
            const post = new THREE.Mesh(pGeo, postMat);
            post.position.set(gPos.x, gPos.y + 0.7, zPost);
            group.add(post);
          }
        }
      }
    });

    if (protCode === 'CS') {
      addRoadConcreteSlab(group, Math.max(roadW + 1.8, crossingW), pPos, pipeRadius, gPos.y, pipePitchRad, track);
    } else if (isHighway) {
      addCasingSleeve(group, roadW + 1.2, pPos, pipeRadius, 0xf97316, pipePitchRad, track);
    }
  } else if (ftype === 'railway') {
    labelAccent = '#dc2626';
    const bedW = Math.max(crossingW, 3.2);
    const balMat = track(new THREE.MeshStandardMaterial({ color: 0x57534e, roughness: 0.95 }));
    const tieMat = track(new THREE.MeshStandardMaterial({ color: 0x451a03, roughness: 0.88 }));
    const tieGeo = track(new THREE.BoxGeometry(2.1, 0.18, 0.36));
    const railMat = track(new THREE.MeshStandardMaterial({ color: 0xe2e8f0, metalness: 0.78, roughness: 0.28 }));

    const tieTransforms = [];
    const dummyTie = new THREE.Object3D();

    surfaceSpans.forEach((span) => {
      addSurfaceBox(group, bedW, 0.32, gPos.y + 0.16, gPos.x, span, balMat, track);
      for (let z = -22; z <= 22; z += 1.8) {
        if (z >= span.zMin + 0.2 && z <= span.zMax - 0.2) {
          dummyTie.position.set(gPos.x, gPos.y + 0.36, z);
          dummyTie.rotation.set(0, 0, groundPitchRad * 0.35);
          dummyTie.updateMatrix();
          tieTransforms.push(dummyTie.matrix.clone());
        }
      }
      for (const xOff of [-0.62, 0.62]) {
        addSurfaceBox(group, 0.14, 0.22, gPos.y + 0.52, gPos.x + xOff, span, railMat, track);
      }
    });

    if (tieTransforms.length > 0) {
      const tieInst = new THREE.InstancedMesh(tieGeo, tieMat, tieTransforms.length);
      tieTransforms.forEach((m, i) => tieInst.setMatrixAt(i, m));
      tieInst.instanceMatrix.needsUpdate = true;
      group.add(tieInst);
    }

    addCasingSleeve(group, bedW + 1.0, pPos, pipeRadius, 0xef4444, pipePitchRad, track);
  } else if (ftype === 'pig_station' || ftype === 'valve_station') {
    const isPig = ftype === 'pig_station';
    labelAccent = '#8b5cf6';
    labelHeight = 6.2;

    // Place station pad off to the trench bank in open_trench mode (or sliced at z >= 0 in cutaway)
    const padW = isPig ? 4.4 : 3.2;
    const topBank = isTrueScale ? Math.max(pipeRadius + 1.15, 1.35) + 0.08 : 2.65;
    const cutEdge = isTrueScale ? 0.03 : 0.05;
    const zPadMin = trenchMode === 'cutaway' ? cutEdge : trenchMode === 'open_trench' ? topBank : -2.6;
    const zPadMax = trenchMode === 'open_trench' ? (isTrueScale ? 5.5 : 6.2) : 2.6;
    const zCenter = 0.5 * (zPadMin + zPadMax);
    const padMat = track(new THREE.MeshStandardMaterial({ color: 0x94a3b8, roughness: 0.82 }));
    const padGeo = track(new THREE.BoxGeometry(padW, 0.35, zPadMax - zPadMin));
    const pad = new THREE.Mesh(padGeo, padMat);
    pad.position.set(gPos.x, gPos.y + 0.18, zCenter);
    pad.receiveShadow = true;
    group.add(pad);

    const bodyMat = track(new THREE.MeshStandardMaterial({ color: 0x7c3aed, metalness: 0.35, roughness: 0.42 }));
    const accentMat = track(new THREE.MeshStandardMaterial({ color: 0xe2e8f0, metalness: 0.6, roughness: 0.35 }));
    const equipZ = trenchMode === 'open_trench' ? zCenter : trenchMode === 'cutaway' ? 1.15 : 0;

    if (isPig) {
      const barrelGeo = track(new THREE.CylinderGeometry(0.68, 0.68, 3.0, 16));
      const barrel = new THREE.Mesh(barrelGeo, bodyMat);
      barrel.rotation.z = Math.PI / 2;
      barrel.position.set(gPos.x, gPos.y + 1.55, equipZ);
      barrel.castShadow = true;
      group.add(barrel);
    } else {
      const boxGeo = track(new THREE.BoxGeometry(1.5, 1.6, 1.6));
      const valveBox = new THREE.Mesh(boxGeo, bodyMat);
      valveBox.position.set(gPos.x, gPos.y + 1.05, equipZ);
      valveBox.castShadow = true;
      group.add(valveBox);

      const stemGeo = track(new THREE.CylinderGeometry(0.16, 0.16, 1.4, 10));
      const stem = new THREE.Mesh(stemGeo, accentMat);
      stem.position.set(gPos.x, gPos.y + 2.35, equipZ);
      group.add(stem);

      const wheelGeo = track(new THREE.TorusGeometry(0.55, 0.09, 10, 20));
      const wheel = new THREE.Mesh(wheelGeo, bodyMat);
      wheel.rotation.x = Math.PI / 2;
      wheel.position.set(gPos.x, gPos.y + 3.05, equipZ);
      group.add(wheel);
    }

    const bollardGeo = track(new THREE.CylinderGeometry(0.08, 0.08, 0.9, 8));
    const bollardMat = track(new THREE.MeshStandardMaterial({ color: 0xfacc15, roughness: 0.45 }));
    for (const bx of [-padW * 0.44, padW * 0.44]) {
      for (const bz of [zPadMin + 0.25, zPadMax - 0.25]) {
        const b = new THREE.Mesh(bollardGeo, bollardMat);
        b.position.set(gPos.x + bx, gPos.y + 0.6, bz);
        group.add(b);
      }
    }
  } else if (ftype === 'power_line') {
    labelAccent = '#eab308';
    const towerH = isTrueScale ? 9.5 : 11.2;
    labelHeight = isTrueScale ? 7.8 : 8.8;
    const zTower = Math.min(outerExtent * 0.56, 9.5);
    const towerZPositions = trenchMode === 'cutaway' ? [2.2, zTower] : [-zTower, zTower];
    const steelMat = track(new THREE.MeshStandardMaterial({ color: 0x94a3b8, metalness: 0.55, roughness: 0.42 }));
    const plinthMat = track(new THREE.MeshStandardMaterial({ color: 0x64748b, roughness: 0.85 }));
    const insMat = track(new THREE.MeshStandardMaterial({ color: 0x38bdf8, roughness: 0.25 }));
    const warnMat = track(new THREE.MeshStandardMaterial({ color: 0xfacc15, roughness: 0.45 }));
    const wireMat = track(new THREE.MeshStandardMaterial({ color: 0x1e293b, metalness: 0.4, roughness: 0.5 }));

    towerZPositions.forEach((tz) => {
      const plinth = new THREE.Mesh(track(new THREE.BoxGeometry(1.1, 0.45, 1.1)), plinthMat);
      plinth.position.set(gPos.x, gPos.y + 0.22, tz);
      plinth.receiveShadow = true;
      group.add(plinth);

      const mast = new THREE.Mesh(track(new THREE.CylinderGeometry(0.18, 0.36, towerH, 6)), steelMat);
      mast.position.set(gPos.x, gPos.y + 0.4 + towerH * 0.5, tz);
      mast.castShadow = true;
      group.add(mast);

      const plate = new THREE.Mesh(track(new THREE.BoxGeometry(0.45, 0.65, 0.45)), warnMat);
      plate.position.set(gPos.x, gPos.y + 2.4, tz);
      group.add(plate);

      for (const armY of [towerH - 1.8, towerH - 0.5]) {
        const arm = new THREE.Mesh(track(new THREE.BoxGeometry(2.6, 0.14, 0.18)), steelMat);
        arm.position.set(gPos.x, gPos.y + 0.4 + armY, tz);
        group.add(arm);
        for (const ax of [-1.1, 0, 1.1]) {
          const ins = new THREE.Mesh(track(new THREE.CylinderGeometry(0.08, 0.11, 0.42, 8)), insMat);
          ins.position.set(gPos.x + ax, gPos.y + 0.4 + armY - 0.26, tz);
          group.add(ins);
        }
      }
    });

    const zMinW = towerZPositions[0];
    const zMaxW = towerZPositions[1];
    const zMidW = 0.5 * (zMinW + zMaxW);
    const topWireY = gPos.y + 0.4 + towerH - 0.5 - 0.45;
    for (const wx of [-1.1, 0, 1.1]) {
      const curve = new THREE.CatmullRomCurve3([
        new THREE.Vector3(gPos.x + wx, topWireY, zMinW),
        new THREE.Vector3(gPos.x + wx, topWireY - 1.15, zMidW),
        new THREE.Vector3(gPos.x + wx, topWireY, zMaxW),
      ]);
      const wire = new THREE.Mesh(track(new THREE.TubeGeometry(curve, 20, 0.045, 6, false)), wireMat);
      group.add(wire);
    }
  } else if (ftype === 'telecom') {
    labelAccent = '#f97316';
    const overSpans = getContinuousWaterSpans(trenchMode, isTrueScale, isCurved);
    const ductR = Math.max(pipeRadius * 0.34, 0.16);
    const ductY = Math.min(gPos.y - 0.32, Math.max(pPos.y + pipeRadius * 1.95, gPos.y - 0.85));
    const ductMat = track(new THREE.MeshStandardMaterial({ color: 0xf97316, roughness: 0.45 }));
    const tapeMat = track(new THREE.MeshStandardMaterial({ color: 0xfb923c, roughness: 0.65 }));
    const postMat = track(new THREE.MeshStandardMaterial({ color: 0xf8fafc, roughness: 0.5 }));

    overSpans.forEach((span) => {
      const lenZ = span.zMax - span.zMin;
      if (lenZ <= 0.2) return;
      const zMid = 0.5 * (span.zMin + span.zMax);
      const duct = new THREE.Mesh(track(new THREE.CylinderGeometry(ductR, ductR, lenZ, 12)), ductMat);
      duct.rotation.x = Math.PI / 2;
      duct.position.set(gPos.x, ductY, zMid);
      group.add(duct);

      addSurfaceBox(group, 0.72, 0.08, ductY + ductR + 0.14, gPos.x, span, tapeMat, track);

      for (const zPost of [-4.2, 4.2]) {
        if (zPost >= span.zMin && zPost <= span.zMax) {
          const post = new THREE.Mesh(track(new THREE.CylinderGeometry(0.08, 0.08, 1.35, 8)), postMat);
          post.position.set(gPos.x, gPos.y + 0.68, zPost);
          group.add(post);

          const cap = new THREE.Mesh(track(new THREE.CylinderGeometry(0.09, 0.09, 0.32, 8)), ductMat);
          cap.position.set(gPos.x, gPos.y + 1.24, zPost);
          group.add(cap);
        }
      }
    });
  } else if (ftype === 'foreign_pipe') {
    labelAccent = '#0d9488';
    const overSpans = getContinuousWaterSpans(trenchMode, isTrueScale, isCurved);
    const fRadius = Math.max(pipeRadius * 0.62, 0.26);
    const crossY = Math.min(gPos.y - 0.42, Math.max(pPos.y + pipeRadius * 2.15, gPos.y - 0.95));
    const fPipeMat = track(new THREE.MeshStandardMaterial({ color: 0x0f766e, metalness: 0.45, roughness: 0.38 }));
    const collarMat = track(new THREE.MeshStandardMaterial({ color: 0x1e293b, roughness: 0.6 }));
    const padMat = track(new THREE.MeshStandardMaterial({ color: 0xfacc15, roughness: 0.5 }));
    const manMat = track(new THREE.MeshStandardMaterial({ color: 0x94a3b8, roughness: 0.8 }));

    overSpans.forEach((span) => {
      const lenZ = span.zMax - span.zMin;
      if (lenZ <= 0.2) return;
      const zMid = 0.5 * (span.zMin + span.zMax);
      const fPipe = new THREE.Mesh(track(new THREE.CylinderGeometry(fRadius, fRadius, lenZ, 16)), fPipeMat);
      fPipe.rotation.x = Math.PI / 2;
      fPipe.position.set(gPos.x, crossY, zMid);
      group.add(fPipe);

      for (const dz of [-1.4, 1.4]) {
        if (dz >= span.zMin && dz <= span.zMax) {
          const collar = new THREE.Mesh(track(new THREE.CylinderGeometry(fRadius * 1.18, fRadius * 1.18, 0.22, 16)), collarMat);
          collar.rotation.x = Math.PI / 2;
          collar.position.set(gPos.x, crossY, dz);
          group.add(collar);
        }
      }
      if (4.0 >= span.zMin && 4.0 <= span.zMax) {
        const chamber = new THREE.Mesh(track(new THREE.BoxGeometry(1.15, 0.35, 1.15)), manMat);
        chamber.position.set(gPos.x, gPos.y + 0.16, 4.0);
        chamber.receiveShadow = true;
        group.add(chamber);

        const lid = new THREE.Mesh(track(new THREE.CylinderGeometry(0.36, 0.36, 0.08, 12)), collarMat);
        lid.position.set(gPos.x, gPos.y + 0.36, 4.0);
        group.add(lid);
      }
    });

    const gap = (crossY - fRadius) - (pPos.y + pipeRadius);
    if (gap > 0.08) {
      const iso = new THREE.Mesh(track(new THREE.BoxGeometry(pipeRadius * 1.8, Math.min(gap, 0.36), fRadius * 2.2)), padMat);
      iso.position.set(gPos.x, pPos.y + pipeRadius + gap * 0.5, 0);
      group.add(iso);
    }
  } else {
    labelAccent = '#ea580c';
    const slabMat = track(new THREE.MeshStandardMaterial({ color: 0xea580c, roughness: 0.6 }));
    surfaceSpans.forEach((span) => {
      const clamped = {
        zMin: Math.max(span.zMin, -6.0),
        zMax: Math.min(span.zMax, 6.0),
      };
      if (clamped.zMax > clamped.zMin + 0.2) {
        addSurfaceBox(group, crossingW, 0.3, gPos.y + 0.18, gPos.x, clamped, slabMat, track);
      }
    });
  }

  let labelSprite = null;
  if (showLabels) {
    const typeLabel =
      waterVisualKind === 'canal'
        ? 'DSİ / Sulama Kanalı'
        : waterVisualKind === 'dry_canal'
          ? 'Drenaj Kanalı'
          : waterVisualKind === 'river_hdd' && ftype === 'wet_stream'
            ? 'Büyük Nehir (HDD)'
            : waterVisualKind === 'meander_stream'
              ? 'Akarsu / Dere'
              : FEATURE_LABELS[ftype] || 'Özel Geçiş';
    const title = feat.name || typeLabel;
    const lenTxt = feat.crossing_length_m ? ` (${Math.round(feat.crossing_length_m)}m)` : '';
    const protTag = protCode ? ` • ${protCode}${lenTxt}` : '';
    const sub = `${typeLabel}${protTag} • KP ${formatKp(feat.kp_start_m)}`;
    labelSprite = createLabelSprite(title, sub, labelAccent, track);
    const priority =
      ftype === 'pig_station' || ftype === 'valve_station'
        ? 3
        : ftype === 'highway' || ftype === 'railway' || ftype === 'hdd' || ftype === 'wet_stream'
          ? 2
          : 1;
    labelSprite.userData = {
      isFeatureLabel: true,
      priority,
      groundY: gWorld.y,
      baseOffsetY: labelHeight,
    };
    const rightN = { x: -tangent.z, z: tangent.x };
    const zOff = trenchMode === 'open_trench' ? (isTrueScale ? 2.2 : 3.5) : 1.0;
    labelSprite.position.set(
      gWorld.x + rightN.x * zOff,
      gWorld.y + labelHeight,
      gWorld.z + rightN.z * zOff
    );
    outerGroup.add(labelSprite);
  }

  return { group: outerGroup, disposables, labelSprite };
}
