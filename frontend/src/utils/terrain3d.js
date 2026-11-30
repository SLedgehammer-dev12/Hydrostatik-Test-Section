import * as THREE from 'three';

function hash2D(ix, iy) {
  const n = Math.sin(ix * 127.1 + iy * 311.7) * 43758.5453123;
  return n - Math.floor(n);
}

function smoothNoise(x, y) {
  const ix = Math.floor(x);
  const iy = Math.floor(y);
  const fx = x - ix;
  const fy = y - iy;
  const ux = fx * fx * (3 - 2 * fx);
  const uy = fy * fy * (3 - 2 * fy);
  const a = hash2D(ix, iy);
  const b = hash2D(ix + 1, iy);
  const c = hash2D(ix, iy + 1);
  const d = hash2D(ix + 1, iy + 1);
  return a + (b - a) * ux + (c - a) * uy + (a - b - c + d) * ux * uy;
}

function fbm(x, y, octaves = 4) {
  let val = 0;
  let amp = 0.5;
  let freq = 1.0;
  for (let i = 0; i < octaves; i++) {
    val += amp * smoothNoise(x * freq, y * freq);
    freq *= 2.02;
    amp *= 0.5;
  }
  return val;
}

/**
 * Compute consistent visual trench floor, bedding top, and seated pipe centerline Y
 * so the pipe genuinely rests on the sand bedding inside an excavated trench.
 */
export function computeTrenchLevels(groundY, rawPipeY, pipeRadius = 0.62, isTrueScale = false) {
  if (isTrueScale) {
    // rawPipeY represents pipe centerline elevation; avoid subtracting pipeRadius twice
    const centerlineOffset = Math.max(groundY - rawPipeY, pipeRadius + 0.55);
    const bedding = 0.15;
    const seatedPipeY = groundY - centerlineOffset;
    const bedTopY = seatedPipeY - pipeRadius;
    const floorY = bedTopY - bedding;
    const trenchDepth = groundY - floorY;
    return { floorY, bedTopY, seatedPipeY, trenchDepth };
  }
  const naturalCover = Math.max(groundY - rawPipeY, 0);
  const trenchDepth = Math.max(naturalCover + pipeRadius * 1.6, pipeRadius * 3.4);
  const floorY = groundY - trenchDepth;
  const bedTopY = floorY + 0.18;
  const seatedPipeY = bedTopY + pipeRadius;
  return { floorY, bedTopY, seatedPipeY, trenchDepth };
}

export function createEarthTextures(horizontalScale = 1.0) {
  // 1. Neutral high-detail earth albedo + bump (multiplied with vertex colors)
  const size = 256;
  const albedoCanvas = document.createElement('canvas');
  albedoCanvas.width = size;
  albedoCanvas.height = size;
  const aCtx = albedoCanvas.getContext('2d');
  const aImg = aCtx.createImageData(size, size);

  const bumpCanvas = document.createElement('canvas');
  bumpCanvas.width = size;
  bumpCanvas.height = size;
  const bCtx = bumpCanvas.getContext('2d');
  const bImg = bCtx.createImageData(size, size);

  for (let y = 0; y < size; y++) {
    for (let x = 0; x < size; x++) {
      const n = fbm((x / size) * 14, (y / size) * 14, 4);
      const grain = hash2D(x * 1.7, y * 1.3);
      const shade = Math.round(188 + (n - 0.5) * 68 + (grain - 0.5) * 30);
      const cVal = Math.max(130, Math.min(250, shade));
      const idx = (y * size + x) * 4;
      aImg.data[idx] = cVal;
      aImg.data[idx + 1] = cVal;
      aImg.data[idx + 2] = Math.max(120, cVal - 6);
      aImg.data[idx + 3] = 255;

      const bVal = Math.max(0, Math.min(255, Math.round(n * 200 + grain * 55)));
      bImg.data[idx] = bVal;
      bImg.data[idx + 1] = bVal;
      bImg.data[idx + 2] = bVal;
      bImg.data[idx + 3] = 255;
    }
  }
  aCtx.putImageData(aImg, 0, 0);
  bCtx.putImageData(bImg, 0, 0);

  const earthMap = new THREE.CanvasTexture(albedoCanvas);
  earthMap.wrapS = THREE.RepeatWrapping;
  earthMap.wrapT = THREE.RepeatWrapping;
  earthMap.repeat.set(Math.round(16 * horizontalScale), 6);
  earthMap.colorSpace = THREE.SRGBColorSpace;

  const earthBump = new THREE.CanvasTexture(bumpCanvas);
  earthBump.wrapS = THREE.RepeatWrapping;
  earthBump.wrapT = THREE.RepeatWrapping;
  earthBump.repeat.set(Math.round(16 * horizontalScale), 6);

  // 2. High-contrast Geological Strata texture (humus, terracotta clay, sandy gravel, dark bedrock)
  const strataCanvas = document.createElement('canvas');
  strataCanvas.width = 256;
  strataCanvas.height = 256;
  const sCtx = strataCanvas.getContext('2d');
  const sImg = sCtx.createImageData(256, 256);

  for (let y = 0; y < 256; y++) {
    const v = y / 255;
    for (let x = 0; x < 256; x++) {
      const wave = fbm((x / 256) * 7, (y / 256) * 9, 3);
      const grain = (hash2D(x * 2.3, y * 1.9) - 0.5) * 26;
      const pebble = hash2D(Math.floor(x / 3), Math.floor(y / 3)) > 0.9 ? -28 : 0;
      const depth = v + (wave - 0.5) * 0.055;

      let r, g, b;
      if (depth < 0.16) {
        // Dark humus topsoil
        r = 74; g = 56; b = 36;
      } else if (depth < 0.185) {
        // Crisp horizon seam
        r = 46; g = 34; b = 22;
      } else if (depth < 0.44) {
        // Warm terracotta / clay layer
        r = 172; g = 104; b = 62;
      } else if (depth < 0.465) {
        // Horizon seam
        r = 108; g = 66; b = 40;
      } else if (depth < 0.70) {
        // Pale sandy-gravel subsoil
        r = 202; g = 176; b = 128;
      } else if (depth < 0.725) {
        // Horizon seam
        r = 120; g = 108; b = 84;
      } else {
        // Dark slate bedrock
        r = 76; g = 82; b = 90;
      }
      const idx = (y * 256 + x) * 4;
      sImg.data[idx] = Math.max(0, Math.min(255, Math.round(r + grain + pebble)));
      sImg.data[idx + 1] = Math.max(0, Math.min(255, Math.round(g + grain + pebble)));
      sImg.data[idx + 2] = Math.max(0, Math.min(255, Math.round(b + grain + pebble)));
      sImg.data[idx + 3] = 255;
    }
  }
  sCtx.putImageData(sImg, 0, 0);
  const strataMap = new THREE.CanvasTexture(strataCanvas);
  strataMap.wrapS = THREE.RepeatWrapping;
  strataMap.wrapT = THREE.ClampToEdgeWrapping;
  strataMap.repeat.set(Math.round(10 * horizontalScale), 1);
  strataMap.colorSpace = THREE.SRGBColorSpace;

  // 3. Sand bedding texture
  const sandCanvas = document.createElement('canvas');
  sandCanvas.width = 128;
  sandCanvas.height = 128;
  const sdCtx = sandCanvas.getContext('2d');
  const sdImg = sdCtx.createImageData(128, 128);
  for (let y = 0; y < 128; y++) {
    for (let x = 0; x < 128; x++) {
      const g = (hash2D(x * 3.1, y * 2.7) - 0.5) * 28;
      const idx = (y * 128 + x) * 4;
      sdImg.data[idx] = Math.min(255, Math.round(224 + g));
      sdImg.data[idx + 1] = Math.min(255, Math.round(196 + g));
      sdImg.data[idx + 2] = Math.min(255, Math.round(138 + g));
      sdImg.data[idx + 3] = 255;
    }
  }
  sdCtx.putImageData(sdImg, 0, 0);
  const sandMap = new THREE.CanvasTexture(sandCanvas);
  sandMap.wrapS = THREE.RepeatWrapping;
  sandMap.wrapT = THREE.RepeatWrapping;
  sandMap.repeat.set(Math.round(24 * horizontalScale), 2);
  sandMap.colorSpace = THREE.SRGBColorSpace;

  return { earthMap, earthBump, strataMap, sandMap };
}

export function updateEarthTexturesRepeat(textures, horizontalScale = 1.0) {
  if (!textures) return;
  if (textures.earthMap) textures.earthMap.repeat.set(Math.max(1, Math.round(16 * horizontalScale)), 6);
  if (textures.earthBump) textures.earthBump.repeat.set(Math.max(1, Math.round(16 * horizontalScale)), 6);
  if (textures.strataMap) textures.strataMap.repeat.set(Math.max(1, Math.round(10 * horizontalScale)), 1);
  if (textures.sandMap) textures.sandMap.repeat.set(Math.max(1, Math.round(24 * horizontalScale)), 2);
}

function lateralOffset(kp, z, spanKp, crossingKps = [], rowEdge = 6.2, outerWing = 24.0, isTrueScale = false) {
  const absZ = Math.abs(z);
  const safeEdge = rowEdge + 0.6;
  if (absZ <= safeEdge) return 0;
  const wingFactor = Math.min(1.0, (absZ - safeEdge) / Math.max(outerWing - safeEdge, 1.0));
  // Flatten outer terrain relief near crossing KPs so surface streams/roads never get buried
  let flatten = 1.0;
  const safeHalf = Math.max(spanKp * 0.015, 60.0);
  for (let i = 0; i < crossingKps.length; i++) {
    const d = Math.abs(kp - crossingKps[i]);
    if (d < safeHalf) {
      flatten = Math.min(flatten, d / safeHalf);
    }
  }
  const n = fbm((kp / Math.max(spanKp, 1)) * 9.0 + 3.1, z * 0.14 + 7.4, 3);
  return (n - 0.45) * (isTrueScale ? 2.2 : 3.6) * wingFactor * flatten;
}

function computeStationColor(elevNorm, slopeVal, role) {
  const c = new THREE.Color();
  if (role === 'trench_floor') {
    c.setRGB(0.56, 0.47, 0.36);
    return c;
  }
  if (role === 'backfill') {
    c.setRGB(0.66, 0.54, 0.39);
    return c;
  }
  if (role === 'row') {
    c.setRGB(0.68, 0.59, 0.45);
    return c;
  }
  const valley = new THREE.Color(0x52753f);
  const midEarth = new THREE.Color(0x8e7951);
  const rock = new THREE.Color(0x7c7e7b);
  if (slopeVal > 0.45) {
    c.copy(midEarth).lerp(rock, Math.min(1, (slopeVal - 0.45) * 1.8));
  } else if (elevNorm < 0.55) {
    c.copy(valley).lerp(midEarth, elevNorm / 0.55);
  } else {
    c.copy(midEarth).lerp(rock, (elevNorm - 0.55) / 0.45);
  }
  return c;
}

function buildStripMesh(stationCount, getCoords, material, track, receiveShadow = false) {
  const pos = [];
  const uv = [];
  const idx = [];
  for (let i = 0; i < stationCount; i++) {
    const u = i / Math.max(stationCount - 1, 1);
    const [p0, p1] = getCoords(i);
    pos.push(p0[0], p0[1], p0[2], p1[0], p1[1], p1[2]);
    uv.push(u, 0, u, 1);
    if (i < stationCount - 1) {
      const a = i * 2;
      idx.push(a, a + 1, a + 2, a + 1, a + 3, a + 2);
    }
  }
  const geo = track(new THREE.BufferGeometry());
  geo.setAttribute('position', new THREE.Float32BufferAttribute(pos, 3));
  geo.setAttribute('uv', new THREE.Float32BufferAttribute(uv, 2));
  geo.setIndex(idx);
  geo.computeVertexNormals();
  const mesh = new THREE.Mesh(geo, material);
  mesh.receiveShadow = receiveShadow;
  return mesh;
}

/**
 * Build realistic terrain corridor with deep trapezoidal excavated pipeline trench,
 * visible stratified soil walls, sand bedding under the pipe, and diagonal warning tape.
 */
export function buildTerrainAndTrench({
  sampledPoints,
  toWorld,
  pipeRadius,
  minElev,
  maxElev,
  spanKp,
  trenchMode, // 'open_trench' | 'cutaway' | 'xray'
  textures,
  crossingKps = [],
  isTrueScale = false,
  isCurved = false,
}) {
  const group = new THREE.Group();
  const disposables = [];
  const track = (item) => {
    disposables.push(item);
    return item;
  };

  const nStations = sampledPoints.length;
  if (nStations < 2) return { group, disposables };

  const elevSpan = Math.max(maxElev - minElev, 1.0);
  const isTransparent = trenchMode === 'xray';
  const isCutaway = trenchMode === 'cutaway';

  const floorHalf = isTrueScale ? Math.max(pipeRadius + 0.35, 0.55) : 1.15;
  const avgDepth =
    sampledPoints.reduce((acc, p) => acc + Math.max(p.ground_elev_m - (p.pipe_elev_m ?? p.ground_elev_m - 1.5), 1.5), 0) /
    Math.max(nStations, 1);
  const topHalf = isTrueScale
    ? Math.max(pipeRadius + 1.15, floorHalf + Math.min(avgDepth, 8.0) * 0.45)
    : 2.55;
  const rowEdge = isTrueScale ? Math.max(topHalf + 2.8, 5.5) : 6.2;
  const midWing = isTrueScale ? Math.max(rowEdge + 5.0, 11.0) : isCurved ? 9.5 : 14.0;
  const outerWing = isTrueScale ? Math.max(midWing + 6.5, 18.0) : isCurved ? 13.5 : 24.0;
  const sandHalfW = isTrueScale ? Math.max(pipeRadius + 0.30, 0.50) : 1.02;
  const cutEdge = isTrueScale ? 0.02 : 0.03;

  const worldRaw = sampledPoints.map((pt, idx) => {
    const gW = toWorld(pt.kp_m, pt.ground_elev_m);
    const rawPipeElev = pt.pipe_elev_m ?? pt.ground_elev_m;
    const pW = toWorld(pt.kp_m, rawPipeElev);
    const levels = computeTrenchLevels(gW.y, pW.y, pipeRadius, isTrueScale);

    const prevPt = sampledPoints[Math.max(0, idx - 1)];
    const nextPt = sampledPoints[Math.min(nStations - 1, idx + 1)];
    const dKp = Math.max(Math.abs(nextPt.kp_m - prevPt.kp_m), 1.0);
    const slopeVal = Math.abs(nextPt.ground_elev_m - prevPt.ground_elev_m) / dKp;

    return {
      kp: pt.kp_m,
      x: gW.x,
      z: gW.z,
      groundY: gW.y,
      floorY: levels.floorY,
      bedTopY: levels.bedTopY,
      seatedPipeY: levels.seatedPipeY,
      elevNorm: (pt.ground_elev_m - minElev) / elevSpan,
      slopeVal,
    };
  });

  // Compute local horizontal tangent, right normal, and curvature radius limit to avoid inner-wing folding
  const stationWorld = worldRaw.map((st, idx) => {
    const prev = worldRaw[Math.max(0, idx - 1)];
    const next = worldRaw[Math.min(nStations - 1, idx + 1)];
    const dx = next.x - prev.x;
    const dz = next.z - prev.z;
    const len = Math.hypot(dx, dz);
    const tx = len > 1e-6 ? dx / len : 1.0;
    const tz = len > 1e-6 ? dz / len : 0.0;

    let maxInnerLeft = outerWing;
    let maxInnerRight = outerWing;
    if (isCurved && idx > 0 && idx < nStations - 1) {
      const d1x = st.x - prev.x;
      const d1z = st.z - prev.z;
      const d2x = next.x - st.x;
      const d2z = next.z - st.z;
      const l1 = Math.hypot(d1x, d1z);
      const l2 = Math.hypot(d2x, d2z);
      if (l1 > 1e-4 && l2 > 1e-4) {
        const cross = (d1x / l1) * (d2z / l2) - (d1z / l1) * (d2x / l2);
        const absAngle = Math.asin(Math.min(1.0, Math.abs(cross)));
        if (absAngle > 0.005) {
          const approxR = (0.5 * (l1 + l2)) / absAngle;
          const safeLim = Math.max(topHalf + 0.5, approxR * 0.82);
          // cross > 0 curves toward +right normal; clamp that side
          if (cross > 0) maxInnerRight = Math.min(outerWing, safeLim);
          else maxInnerLeft = Math.min(outerWing, safeLim);
        }
      }
    }

    return {
      ...st,
      tx,
      tz,
      nx: -tz,
      nz: tx,
      maxInnerLeft,
      maxInnerRight,
    };
  });

  const clampZOff = (st, zOff) => {
    if (zOff < 0) return Math.max(zOff, -st.maxInnerLeft);
    return Math.min(zOff, st.maxInnerRight);
  };
  const ptAt = (st, zOff, y) => {
    const cz = clampZOff(st, zOff);
    return [st.x + st.nx * cz, y, st.z + st.nz * cz];
  };

  const baseSkirtY = Math.min(...stationWorld.map((s) => s.floorY)) - (isTrueScale ? 2.5 : 5.5);

  const terrainMat = track(
    new THREE.MeshStandardMaterial({
      map: textures.earthMap,
      bumpMap: textures.earthBump,
      bumpScale: isTrueScale ? 0.12 : 0.25,
      vertexColors: true,
      roughness: 0.88,
      metalness: 0.04,
      transparent: isTransparent,
      opacity: isTransparent ? 0.36 : 1.0,
      side: THREE.DoubleSide,
    })
  );

  const strataMat = track(
    new THREE.MeshStandardMaterial({
      map: textures.strataMap,
      roughness: 0.9,
      metalness: 0.02,
      transparent: isTransparent,
      opacity: isTransparent ? 0.45 : 1.0,
      side: THREE.DoubleSide,
    })
  );

  const buildWing = (zCols, roleFn) => {
    const nC = zCols.length;
    const pos = [];
    const col = [];
    const uv = [];
    const idx = [];
    stationWorld.forEach((st, i) => {
      const u = i / Math.max(nStations - 1, 1);
      zCols.forEach((zOff, j) => {
        const role = roleFn(zOff);
        const y =
          role === 'trench_floor'
            ? st.floorY
            : st.groundY +
              lateralOffset(st.kp, zOff, spanKp, crossingKps, rowEdge, outerWing, isTrueScale) +
              (Math.abs(zOff) <= rowEdge + 0.3 ? 0.01 : 0);
        const [wx, wy, wz] = ptAt(st, zOff, y);
        pos.push(wx, wy, wz);
        const c = computeStationColor(st.elevNorm, st.slopeVal, role);
        col.push(c.r, c.g, c.b);
        uv.push(u, j / Math.max(nC - 1, 1));
      });
    });
    for (let i = 0; i < nStations - 1; i++) {
      for (let j = 0; j < nC - 1; j++) {
        const a = i * nC + j;
        const b = a + 1;
        const c = (i + 1) * nC + j;
        const d = c + 1;
        idx.push(a, b, c, b, d, c);
      }
    }
    const geo = track(new THREE.BufferGeometry());
    geo.setAttribute('position', new THREE.Float32BufferAttribute(pos, 3));
    geo.setAttribute('color', new THREE.Float32BufferAttribute(col, 3));
    geo.setAttribute('uv', new THREE.Float32BufferAttribute(uv, 2));
    geo.setIndex(idx);
    geo.computeVertexNormals();
    const m = new THREE.Mesh(geo, terrainMat);
    m.receiveShadow = !isTransparent;
    return m;
  };

  if (isCutaway) {
    // Full longitudinal cutaway sliced along the pipe centerline (zOff >= cutEdge only)
    group.add(
      buildStripMesh(
        nStations,
        (i) => {
          const st = stationWorld[i];
          return [ptAt(st, cutEdge, st.groundY), ptAt(st, cutEdge, baseSkirtY)];
        },
        strataMat,
        track,
        !isTransparent
      )
    );

    // Backfilled surface over the trench + ROW + back natural terrain wing
    group.add(
      buildWing([cutEdge, floorHalf, topHalf, rowEdge, midWing, outerWing], (zOff) =>
        zOff <= topHalf + 0.05 ? 'backfill' : zOff <= rowEdge + 0.3 ? 'row' : 'natural'
      )
    );
  } else {
    // Open trench / X-ray: left wing -> open sloped wall -> floor -> open sloped wall -> right wing
    group.add(
      buildWing([-outerWing, -midWing, -rowEdge, -topHalf], (zOff) =>
        Math.abs(zOff) <= rowEdge + 0.3 ? 'row' : 'natural'
      )
    );
    group.add(
      buildStripMesh(
        nStations,
        (i) => {
          const st = stationWorld[i];
          return [ptAt(st, -topHalf, st.groundY), ptAt(st, -floorHalf, st.floorY)];
        },
        strataMat,
        track,
        !isTransparent
      )
    );
    group.add(buildWing([-floorHalf, 0.0, floorHalf], () => 'trench_floor'));
    group.add(
      buildStripMesh(
        nStations,
        (i) => {
          const st = stationWorld[i];
          return [ptAt(st, topHalf, st.groundY), ptAt(st, floorHalf, st.floorY)];
        },
        strataMat,
        track,
        !isTransparent
      )
    );
    group.add(
      buildWing([topHalf, rowEdge, midWing, outerWing], (zOff) =>
        Math.abs(zOff) <= rowEdge + 0.3 ? 'row' : 'natural'
      )
    );
  }

  // Sand bedding ribbon directly under the pipe (clipped at z >= cutEdge in cutaway mode)
  const sandMat = track(
    new THREE.MeshStandardMaterial({
      map: textures.sandMap,
      roughness: 0.95,
      metalness: 0.0,
      transparent: isTransparent,
      opacity: isTransparent ? 0.55 : 1.0,
      side: THREE.DoubleSide,
    })
  );
  const cutSandNeg = cutEdge;
  group.add(
    buildStripMesh(
      nStations,
      (i) => {
        const st = stationWorld[i];
        return [
          ptAt(st, isCutaway ? cutSandNeg : -sandHalfW, st.bedTopY),
          ptAt(st, sandHalfW, st.bedTopY),
        ];
      },
      sandMat,
      track,
      !isTransparent
    )
  );

  // Yellow warning tape clipped cleanly inside backfilled cutaway face (z >= cutEdge)
  if (isCutaway) {
    const tapeMat = track(
      new THREE.MeshStandardMaterial({
        color: 0xfacc15,
        roughness: 0.48,
        side: THREE.DoubleSide,
      })
    );
    group.add(
      buildStripMesh(
        nStations,
        (i) => {
          const st = stationWorld[i];
          const yInner = isTrueScale
            ? Math.min(st.groundY - 0.28, st.seatedPipeY + pipeRadius + 0.32)
            : Math.min(st.groundY - 0.38, st.seatedPipeY + pipeRadius + 0.45);
          const yOuter = isTrueScale
            ? Math.min(st.groundY - 0.12, yInner + 0.18)
            : Math.min(st.groundY - 0.16, yInner + 0.25);
          const t0 = cutEdge + 0.02;
          const t1 = isTrueScale ? Math.max(t0 + 0.28, 0.34) : Math.max(t0 + 0.35, 0.45);
          return [ptAt(st, t0, yInner), ptAt(st, t1, yOuter)];
        },
        tapeMat,
        track,
        false
      )
    );
  }

  // Geological block outer skirts & end caps
  if (!isTransparent) {
    const skirtZList = isCutaway ? [outerWing] : [-outerWing, outerWing];
    for (const zEdge of skirtZList) {
      group.add(
        buildStripMesh(
          nStations,
          (i) => {
            const st = stationWorld[i];
            const topY =
              st.groundY +
              lateralOffset(st.kp, zEdge, spanKp, crossingKps, rowEdge, outerWing, isTrueScale);
            return [ptAt(st, zEdge, topY), ptAt(st, zEdge, baseSkirtY)];
          },
          strataMat,
          track,
          false
        )
      );
    }

    const endProfileZ = isCutaway
      ? [cutEdge, floorHalf, topHalf, rowEdge, midWing, outerWing]
      : [-outerWing, -midWing, -rowEdge, -topHalf, -floorHalf, floorHalf, topHalf, rowEdge, midWing, outerWing];

    for (const stIdx of [0, nStations - 1]) {
      const st = stationWorld[stIdx];
      const ePos = [];
      const eUv = [];
      const eIdx = [];
      endProfileZ.forEach((zOff, j) => {
        let topY =
          st.groundY +
          lateralOffset(st.kp, zOff, spanKp, crossingKps, rowEdge, outerWing, isTrueScale);
        if (!isCutaway && Math.abs(zOff) <= floorHalf + 0.05) topY = st.floorY;
        const u = j / (endProfileZ.length - 1);
        const [wx1, wy1, wz1] = ptAt(st, zOff, topY);
        const [wx2, wy2, wz2] = ptAt(st, zOff, baseSkirtY);
        ePos.push(wx1, wy1, wz1, wx2, wy2, wz2);
        eUv.push(u, 0, u, 1);
        if (j < endProfileZ.length - 1) {
          const a = j * 2;
          eIdx.push(a, a + 1, a + 2, a + 1, a + 3, a + 2);
        }
      });
      const g = track(new THREE.BufferGeometry());
      g.setAttribute('position', new THREE.Float32BufferAttribute(ePos, 3));
      g.setAttribute('uv', new THREE.Float32BufferAttribute(eUv, 2));
      g.setIndex(eIdx);
      g.computeVertexNormals();
      group.add(new THREE.Mesh(g, strataMat));
    }
  }

  return { group, disposables };
}
