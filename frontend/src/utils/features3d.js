import * as THREE from 'three';
import { FEATURE_LABELS, formatKp } from './formatters.js';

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

let _cachedWaterTex = null;
function getSharedWaterTexture() {
  if (_cachedWaterTex) return _cachedWaterTex;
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

  const tex = new THREE.CanvasTexture(canvas);
  tex.wrapS = THREE.ClampToEdgeWrapping;
  tex.wrapT = THREE.RepeatWrapping;
  tex.repeat.set(1, 5);
  tex.colorSpace = THREE.SRGBColorSpace;
  _cachedWaterTex = tex;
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
  let labelAccent = '#f97316';
  let labelHeight = isTrueScale ? 4.2 : 5.2;

  if (ftype === 'wet_stream') {
    labelAccent = '#0ea5e9';
    const streamW = Math.max(crossingW, isTrueScale ? 6.0 : 4.8);
    const waterTex = getSharedWaterTexture();
    const pebbleMat = track(new THREE.MeshStandardMaterial({ color: 0x78716c, roughness: 0.94 }));
    const riprapMat = track(new THREE.MeshStandardMaterial({ color: 0x64748b, roughness: 0.88 }));
    const waterMat = track(
      new THREE.MeshStandardMaterial({
        map: waterTex,
        color: 0x38bdf8,
        emissive: 0x0369a1,
        emissiveIntensity: 0.16,
        roughness: 0.12,
        metalness: 0.22,
        transparent: true,
        opacity: 0.86,
      })
    );
    const rockGeo = track(new THREE.DodecahedronGeometry(0.32, 0));
    const rockMat = track(new THREE.MeshStandardMaterial({ color: 0x94a3b8, roughness: 0.9, flatShading: true }));
    const postMat = track(new THREE.MeshStandardMaterial({ color: 0xfacc15, roughness: 0.45 }));

    const boulderTransforms = [];
    const dummy = new THREE.Object3D();

    surfaceSpans.forEach((span) => {
      addSurfaceBox(group, streamW + 1.8, 0.22, gPos.y + 0.02, gPos.x, span, pebbleMat, track, true);
      for (const xSign of [-1, 1]) {
        const bankMeshGeo = track(new THREE.BoxGeometry(1.15, 0.42, span.zMax - span.zMin));
        const bankMesh = new THREE.Mesh(bankMeshGeo, riprapMat);
        bankMesh.position.set(gPos.x + xSign * (streamW * 0.5 + 0.4), gPos.y + 0.18, 0.5 * (span.zMin + span.zMax));
        bankMesh.rotation.z = xSign * 0.28;
        bankMesh.receiveShadow = true;
        group.add(bankMesh);
      }
      addSurfaceBox(group, streamW, 0.22, gPos.y + 0.20, gPos.x, span, waterMat, track);

      for (let rz = Math.ceil(span.zMin + 1.2); rz <= span.zMax - 1.2; rz += 3.2) {
        for (const xSign of [-1, 1]) {
          const jitter = ((Math.abs(rz * 17) % 5) - 2) * 0.12;
          dummy.position.set(
            gPos.x + xSign * (streamW * 0.52 + 0.35 + jitter),
            gPos.y + 0.32,
            rz
          );
          dummy.scale.set(1.1, 0.72, 0.95);
          dummy.rotation.set(rz * 0.3, rz * 0.7, 0);
          dummy.updateMatrix();
          boulderTransforms.push(dummy.matrix.clone());
        }
      }
      for (const zPost of [-4.2, 4.2]) {
        if (zPost >= span.zMin && zPost <= span.zMax) {
          for (const xSign of [-1, 1]) {
            const pGeo = track(new THREE.CylinderGeometry(0.08, 0.08, 1.5, 8));
            const post = new THREE.Mesh(pGeo, postMat);
            post.position.set(gPos.x + xSign * (streamW * 0.56 + 0.5), gPos.y + 0.75, zPost);
            group.add(post);
          }
        }
      }
    });

    if (boulderTransforms.length > 0) {
      const boulderInst = new THREE.InstancedMesh(rockGeo, rockMat, boulderTransforms.length);
      boulderTransforms.forEach((m, i) => boulderInst.setMatrixAt(i, m));
      boulderInst.instanceMatrix.needsUpdate = true;
      group.add(boulderInst);
    }

    // Concrete saddle ballast weights aligned to 3D pipe pitch inside the trench
    const saddleMat = track(new THREE.MeshStandardMaterial({ color: 0x94a3b8, roughness: 0.85 }));
    for (const dx of [-streamW * 0.3, 0, streamW * 0.3]) {
      const sGeo = track(new THREE.BoxGeometry(0.6, pipeRadius * 2.1, pipeRadius * 2.9));
      const saddle = new THREE.Mesh(sGeo, saddleMat);
      saddle.position.set(pPos.x + dx, pPos.y + 0.08 + Math.sin(pipePitchRad) * dx, 0);
      saddle.rotation.z = pipePitchRad;
      group.add(saddle);
    }
  } else if (ftype === 'dry_stream') {
    labelAccent = '#d97706';
    const chanW = Math.max(crossingW, 2.8);
    const bedMat = track(new THREE.MeshStandardMaterial({ color: 0xa8a29e, roughness: 0.95 }));
    const wallMat = track(new THREE.MeshStandardMaterial({ color: 0xcbd5e1, roughness: 0.75 }));

    surfaceSpans.forEach((span) => {
      addSurfaceBox(group, chanW, 0.22, gPos.y + 0.03, gPos.x, span, bedMat, track);
      if (span.zMax >= 3.4 && span.zMin <= 3.4) {
        const wGeo = track(new THREE.BoxGeometry(chanW + 0.6, 0.9, 0.35));
        const wall = new THREE.Mesh(wGeo, wallMat);
        wall.position.set(gPos.x, gPos.y + 0.45, 3.4);
        group.add(wall);
      }
      if (span.zMin <= -3.4 && span.zMax >= -3.4) {
        const wGeo = track(new THREE.BoxGeometry(chanW + 0.6, 0.9, 0.35));
        const wall = new THREE.Mesh(wGeo, wallMat);
        wall.position.set(gPos.x, gPos.y + 0.45, -3.4);
        group.add(wall);
      }
    });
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

    if (isHighway) {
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
  } else if (ftype === 'hdd') {
    labelAccent = '#f59e0b';
    const hddW = Math.max(crossingW, 4.5);
    addCasingSleeve(group, hddW, pPos, pipeRadius, 0xf59e0b, pipePitchRad, track);

    if (trenchMode !== 'open_trench') {
      const padMat = track(new THREE.MeshStandardMaterial({ color: 0xf59e0b, roughness: 0.5 }));
      for (const xSign of [-1, 1]) {
        const padGeo = track(new THREE.CylinderGeometry(0.55, 0.7, 0.4, 12));
        const pad = new THREE.Mesh(padGeo, padMat);
        pad.position.set(gPos.x + xSign * (hddW * 0.5), gPos.y + 0.25, trenchMode === 'cutaway' ? 1.2 : 0);
        group.add(pad);
      }
    }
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
    const typeLabel = FEATURE_LABELS[ftype] || 'Özel Geçiş';
    const title = feat.name || typeLabel;
    const sub = `${typeLabel} • KP ${formatKp(feat.kp_start_m)}`;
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
