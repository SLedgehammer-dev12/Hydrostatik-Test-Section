import React, { useMemo, useRef, useState } from 'react';
import { Lock, Unlock, Plus, Trash2, Sparkles } from 'lucide-react';
import { formatKp, fmtNum, parseKpInput, SECTION_COLORS } from '../utils/formatters.js';

export default function InteractiveProfileChart({
  profile,
  plan,
  lockedSplits,
  onToggleLock,
  onDragSplit,
  onAddSplit,
  onAddSectionRange,
  onRemoveSplit,
  onReoptimizeRemaining,
  selectedSectionNo = 'all',
  onSelectSectionNo = null,
  hoveredKp = null,
  onHoverKp = null,
  busy,
}) {
  const svgRef = useRef(null);
  const [draggingIdx, setDraggingIdx] = useState(null);
  const [addMode, setAddMode] = useState(false);
  const [kpInput, setKpInput] = useState('');
  const [rangeStart, setRangeStart] = useState('');
  const [rangeEnd, setRangeEnd] = useState('');
  const [manualError, setManualError] = useState('');

  const width = 1040;
  const topH = 270;
  const gapH = 38;
  const botH = 170;
  const totalH = topH + gapH + botH + 40;
  const padL = 70;
  const padR = 30;
  const padT = 28;
  const plotW = width - padL - padR;

  const points = useMemo(
    () => [...(profile?.points || [])].sort((a, b) => a.kp_m - b.kp_m),
    [profile]
  );

  const bounds = useMemo(() => {
    if (points.length < 2) {
      return { minKp: 0, maxKp: 1000, minEl: 0, maxEl: 100, minP: 0, maxP: 150 };
    }
    const minKp = points[0].kp_m;
    const maxKp = Math.max(points[points.length - 1].kp_m, minKp + 10);
    const elevs = points.map((p) => (p.pipe_elev_m ?? p.ground_elev_m));
    let minEl = Math.min(...elevs);
    let maxEl = Math.max(...elevs);
    const spanEl = Math.max(maxEl - minEl, 15);
    minEl -= spanEl * 0.12;
    maxEl += spanEl * 0.14;

    const pVals = (plan?.sections || []).flatMap((s) => [
      s.p_min_bar,
      s.p_max_bar,
      s.limiting_p_100_smys_bar,
      s.allowable_p_max_bar,
    ]);
    const maxP = pVals.length ? Math.max(...pVals) * 1.1 : 150;
    const minP = pVals.length ? Math.max(0, Math.min(...pVals) * 0.75) : 0;
    return { minKp, maxKp, minEl, maxEl, minP, maxP };
  }, [points, plan]);

  const sx = (kp) => padL + ((kp - bounds.minKp) / (bounds.maxKp - bounds.minKp)) * plotW;
  const syElev = (el) => padT + (1 - (el - bounds.minEl) / (bounds.maxEl - bounds.minEl)) * (topH - padT);
  const botY0 = topH + gapH;
  const syPress = (p) => botY0 + (1 - (p - bounds.minP) / (bounds.maxP - bounds.minP)) * botH;

  const clientXToKp = (clientX) => {
    const svg = svgRef.current;
    if (!svg) return null;
    const rect = svg.getBoundingClientRect();
    const xSvg = ((clientX - rect.left) / rect.width) * width;
    const frac = Math.min(1, Math.max(0, (xSvg - padL) / plotW));
    return Math.round(bounds.minKp + frac * (bounds.maxKp - bounds.minKp));
  };

  const handlePointerMove = (e) => {
    const kp = clientXToKp(e.clientX);
    if (kp !== null && onHoverKp) {
      onHoverKp(kp);
    }
    if (draggingIdx === null) return;
    if (kp !== null) {
      onDragSplit(draggingIdx, kp, false);
    }
  };

  const handlePointerUp = (e) => {
    if (draggingIdx === null) return;
    const kp = clientXToKp(e.clientX);
    if (kp !== null) {
      onDragSplit(draggingIdx, kp, true);
    }
    setDraggingIdx(null);
  };

  const handlePointerLeave = (e) => {
    if (onHoverKp) onHoverKp(null);
    handlePointerUp(e);
  };

  const handleChartClick = (e) => {
    if (!addMode) return;
    const kp = clientXToKp(e.clientX);
    if (kp !== null) {
      onAddSplit(kp);
      setAddMode(false);
    }
  };

  const handleManualSplitSubmit = (e) => {
    e.preventDefault();
    const kp = parseKpInput(kpInput);
    if (kp === null || kp <= bounds.minKp + 1 || kp >= bounds.maxKp - 1) {
      setManualError(
        `Geçerli bir KP girin (${formatKp(bounds.minKp)} – ${formatKp(bounds.maxKp)} aralığı içinde).`
      );
      return;
    }
    setManualError('');
    onAddSplit(kp);
    setKpInput('');
  };

  const handleManualRangeSubmit = (e) => {
    e.preventDefault();
    const sKp = parseKpInput(rangeStart);
    const eKp = parseKpInput(rangeEnd);
    if (
      sKp === null ||
      eKp === null ||
      sKp < bounds.minKp - 0.1 ||
      eKp > bounds.maxKp + 0.1 ||
      eKp - sKp < 2
    ) {
      setManualError(
        `Başlangıç < Bitiş olacak şekilde ${formatKp(bounds.minKp)} – ${formatKp(bounds.maxKp)} aralığında geçerli KP aralığı girin.`
      );
      return;
    }
    setManualError('');
    onAddSectionRange(sKp, eKp);
    setRangeStart('');
    setRangeEnd('');
  };

  const groundPath = useMemo(() => {
    if (points.length < 2) return '';
    return points
      .map((p, i) => `${i === 0 ? 'M' : 'L'} ${sx(p.kp_m).toFixed(1)} ${syElev(p.ground_elev_m).toFixed(1)}`)
      .join(' ');
  }, [points, bounds]);

  const pipePath = useMemo(() => {
    if (points.length < 2) return '';
    return points
      .map((p, i) => `${i === 0 ? 'M' : 'L'} ${sx(p.kp_m).toFixed(1)} ${syElev(p.pipe_elev_m ?? p.ground_elev_m).toFixed(1)}`)
      .join(' ');
  }, [points, bounds]);

  const splitKps = plan?.split_kps || [];
  const innerSplits = splitKps.slice(1, -1);

  return (
    <div className="card">
      <div className="card-header">
        <div>
          <h3>Etkileşimli KP–Kot Profili ve Basınç Zarfı</h3>
          <p className="muted">
            Bölüm sınır çizgilerini sağa/sola sürükleyebilir, kilitleyebilir veya yeni sınır ekleyip kalan bölümleri yeniden optimize edebilirsiniz.
          </p>
        </div>
        <div className="toolbar">
          <button
            type="button"
            className={`btn ${addMode ? 'btn-accent' : 'btn-outline'}`}
            onClick={() => setAddMode((v) => !v)}
            disabled={busy}
          >
            <Plus size={16} />
            {addMode ? 'Grafik Üzerine Tıklayın...' : 'Yeni Sınır Ekle'}
          </button>
          <button
            type="button"
            className="btn btn-primary"
            onClick={onReoptimizeRemaining}
            disabled={busy}
          >
            <Sparkles size={16} />
            {busy ? 'Hesaplanıyor...' : 'Kalan Bölümleri Yeniden Optimize Et'}
          </button>
        </div>
      </div>

      {/* Manual exact KP split & section range entry */}
      <div className="manual-split-bar">
        <form className="manual-split-group" onSubmit={handleManualSplitSubmit}>
          <input
            type="text"
            placeholder="KP Sınırı (ör. 12+450 veya 12450)"
            value={kpInput}
            onChange={(e) => setKpInput(e.target.value)}
            aria-label="KP Sınırı"
          />
          <button type="submit" className="btn btn-outline" disabled={busy}>
            <Plus size={15} />
            KP Sınırı Ekle
          </button>
        </form>
        <form className="manual-split-group" onSubmit={handleManualRangeSubmit}>
          <input
            type="text"
            placeholder="Başlangıç KP (ör. 4+000)"
            value={rangeStart}
            onChange={(e) => setRangeStart(e.target.value)}
            aria-label="Manuel Bölüm Başlangıç KP"
          />
          <input
            type="text"
            placeholder="Bitiş KP (ör. 11+500)"
            value={rangeEnd}
            onChange={(e) => setRangeEnd(e.target.value)}
            aria-label="Manuel Bölüm Bitiş KP"
          />
          <button type="submit" className="btn btn-outline" disabled={busy}>
            <Plus size={15} />
            Manuel Bölüm Ekle
          </button>
        </form>
      </div>
      {manualError && <p className="manual-error">{manualError}</p>}

      {/* Lock/Delete chip bar for inner boundaries */}
      {innerSplits.length > 0 && (
        <div className="split-chips">
          <span className="muted" style={{ fontSize: '0.82rem', fontWeight: 600 }}>Bölüm Sınırları:</span>
          {innerSplits.map((kp, i) => {
            const isLocked = lockedSplits.some((lk) => Math.abs(lk - kp) < 2);
            return (
              <div key={`${kp}-${i}`} className={`split-chip ${isLocked ? 'locked' : ''}`}>
                <span>KP {formatKp(kp)}</span>
                <button
                  type="button"
                  title={isLocked ? 'Kilidi Aç' : 'Sınırı Kilitle'}
                  onClick={() => onToggleLock(kp)}
                  className="icon-btn"
                >
                  {isLocked ? <Lock size={13} /> : <Unlock size={13} />}
                </button>
                <button
                  type="button"
                  title="Sınırı Sil"
                  onClick={() => onRemoveSplit(kp)}
                  className="icon-btn danger"
                >
                  <Trash2 size={13} />
                </button>
              </div>
            );
          })}
        </div>
      )}

      <div className="chart-wrap">
        <svg
          ref={svgRef}
          viewBox={`0 0 ${width} ${totalH}`}
          className={`profile-svg ${addMode ? 'crosshair' : ''}`}
          onPointerMove={handlePointerMove}
          onPointerUp={handlePointerUp}
          onPointerLeave={handlePointerLeave}
          onClick={handleChartClick}
        >
          {/* Top elevation grid */}
          {[0, 0.25, 0.5, 0.75, 1].map((frac) => {
            const el = bounds.minEl + frac * (bounds.maxEl - bounds.minEl);
            const y = syElev(el);
            return (
              <g key={`el-${frac}`}>
                <line x1={padL} y1={y} x2={width - padR} y2={y} stroke="#e2e8f0" strokeWidth="1" />
                <text x={padL - 8} y={y + 4} textAnchor="end" className="svg-axis-label">
                  {el.toFixed(0)} m
                </text>
              </g>
            );
          })}

          {/* Forbidden crossing bands */}
          {(plan?.forbidden_intervals || []).map(([lo, hi], idx) => {
            const x1 = sx(Math.max(bounds.minKp, lo));
            const x2 = sx(Math.min(bounds.maxKp, hi));
            return (
              <rect
                key={`forb-${idx}`}
                x={x1}
                y={padT}
                width={Math.max(3, x2 - x1)}
                height={topH - padT}
                fill="#ef4444"
                fillOpacity="0.12"
              />
            );
          })}

          {/* Section shaded bands */}
          {(plan?.sections || []).map((sec, idx) => {
            const x1 = sx(sec.start_kp_m);
            const x2 = sx(sec.end_kp_m);
            const color = SECTION_COLORS[idx % SECTION_COLORS.length];
            const isSel = selectedSectionNo !== 'all' && Number(selectedSectionNo) === sec.section_no;
            return (
              <g
                key={`sec-band-${sec.section_no}`}
                style={onSelectSectionNo ? { cursor: 'pointer' } : undefined}
                onClick={() => {
                  if (!addMode && onSelectSectionNo) {
                    onSelectSectionNo(isSel ? 'all' : String(sec.section_no));
                  }
                }}
              >
                <rect
                  x={x1}
                  y={padT}
                  width={Math.max(2, x2 - x1)}
                  height={topH - padT}
                  fill={color}
                  fillOpacity={sec.feasible ? (isSel ? 0.22 : 0.08) : (isSel ? 0.28 : 0.16)}
                  stroke={isSel ? color : 'none'}
                  strokeWidth={isSel ? 1.5 : 0}
                />
                <text
                  x={(x1 + x2) / 2}
                  y={padT + 14}
                  textAnchor="middle"
                  fill={sec.feasible ? color : '#b91c1c'}
                  className="svg-sec-label"
                >
                  {sec.label} ({fmtNum(sec.length_m / 1000, 2)} km)
                </text>
              </g>
            );
          })}

          {/* Ground & Pipe lines */}
          <path d={groundPath} fill="none" stroke="#94a3b8" strokeWidth="1.5" strokeDasharray="4 3" />
          <path d={pipePath} fill="none" stroke="#0f172a" strokeWidth="2.2" />

          {/* Water sources */}
          {(profile?.water_sources || []).map((ws, idx) => {
            const x = sx(ws.kp_m);
            return (
              <g key={`ws-${idx}`}>
                <circle cx={x} cy={topH - 10} r="5" fill="#0284c7" stroke="#fff" strokeWidth="1.5" />
                <title>{`${ws.name} (KP ${formatKp(ws.kp_m)})`}</title>
              </g>
            );
          })}

          {/* Features (stations & crossings) */}
          {(profile?.features || []).map((f, idx) => {
            const x = sx(0.5 * (f.kp_start_m + f.kp_end_m));
            const isStation = f.feature_type === 'pig_station' || f.feature_type === 'valve_station';
            return (
              <g key={`feat-${idx}`}>
                <polygon
                  points={`${x},${padT + 22} ${x - 5},${padT + 31} ${x + 5},${padT + 31}`}
                  fill={isStation ? '#7c3aed' : '#ea580c'}
                />
                <title>{`${f.name} (KP ${formatKp(f.kp_start_m)})`}</title>
              </g>
            );
          })}

          {/* Bottom Pressure Envelope Chart */}
          <rect x={padL} y={botY0} width={plotW} height={botH} fill="#f8fafc" stroke="#cbd5e1" />
          {[0, 0.25, 0.5, 0.75, 1].map((frac) => {
            const pVal = bounds.minP + frac * (bounds.maxP - bounds.minP);
            const y = syPress(pVal);
            return (
              <g key={`p-${frac}`}>
                <line x1={padL} y1={y} x2={width - padR} y2={y} stroke="#e2e8f0" strokeWidth="1" />
                <text x={padL - 8} y={y + 4} textAnchor="end" className="svg-axis-label">
                  {pVal.toFixed(0)} bar
                </text>
              </g>
            );
          })}

          {(plan?.sections || []).map((sec, idx) => {
            const x1 = sx(sec.start_kp_m);
            const x2 = sx(sec.end_kp_m);
            const yPmin = syPress(sec.p_min_bar);
            const yPmax = syPress(sec.p_max_bar);
            const yAllow = syPress(sec.allowable_p_max_bar);
            const y100 = syPress(sec.limiting_p_100_smys_bar);
            const color = SECTION_COLORS[idx % SECTION_COLORS.length];
            return (
              <g key={`p-env-${sec.section_no}`}>
                {/* Pmin..Pmax operating band */}
                <rect
                  x={x1 + 1}
                  y={Math.min(yPmax, yPmin)}
                  width={Math.max(2, x2 - x1 - 2)}
                  height={Math.max(2, Math.abs(yPmin - yPmax))}
                  fill={sec.within_pressure_limit ? color : '#dc2626'}
                  fillOpacity="0.22"
                />
                <line x1={x1} y1={yPmin} x2={x2} y2={yPmin} stroke={color} strokeWidth="2" />
                <line x1={x1} y1={yPmax} x2={x2} y2={yPmax} stroke={sec.within_pressure_limit ? '#0f766e' : '#dc2626'} strokeWidth="2.2" />
                <line x1={x1} y1={yAllow} x2={x2} y2={yAllow} stroke="#d97706" strokeWidth="1.6" strokeDasharray="5 3" />
                <line x1={x1} y1={y100} x2={x2} y2={y100} stroke="#dc2626" strokeWidth="1.4" strokeDasharray="2 2" />
              </g>
            );
          })}

          {/* Draggable inner boundary lines */}
          {hoveredKp !== null && hoveredKp >= bounds.minKp && hoveredKp <= bounds.maxKp && (
            <line
              x1={sx(hoveredKp)}
              y1={padT}
              x2={sx(hoveredKp)}
              y2={botY0 + botH}
              stroke="#0ea5e9"
              strokeWidth="1.5"
              strokeDasharray="4 2"
              pointerEvents="none"
            />
          )}
          {splitKps.map((kp, idx) => {
            const x = sx(kp);
            const isEdge = idx === 0 || idx === splitKps.length - 1;
            const isLocked = lockedSplits.some((lk) => Math.abs(lk - kp) < 2);
            return (
              <g key={`bound-${idx}`}>
                <line
                  x1={x}
                  y1={padT}
                  x2={x}
                  y2={botY0 + botH}
                  stroke={isEdge ? '#475569' : isLocked ? '#7c3aed' : '#2563eb'}
                  strokeWidth={isEdge ? 1.5 : 2.5}
                  strokeDasharray={isEdge ? '3 3' : undefined}
                />
                {!isEdge && (
                  <g
                    style={{ cursor: 'ew-resize' }}
                    onPointerDown={(e) => {
                      e.stopPropagation();
                      setDraggingIdx(idx);
                    }}
                  >
                    <rect x={x - 9} y={padT} width={18} height={topH - padT + gapH + botH} fill="transparent" />
                    <circle
                      cx={x}
                      cy={topH + gapH / 2}
                      r="9"
                      fill={isLocked ? '#7c3aed' : '#2563eb'}
                      stroke="#ffffff"
                      strokeWidth="2"
                    />
                  </g>
                )}
                <text x={x} y={botY0 + botH + 18} textAnchor="middle" className="svg-axis-label">
                  {formatKp(kp)}
                </text>
              </g>
            );
          })}
        </svg>
      </div>

      <div className="legend-row">
        <span><i className="dot" style={{ background: '#0f172a' }} /> Boru Kotu</span>
        <span><i className="dot" style={{ background: '#94a3b8' }} /> Zemin Kotu</span>
        <span><i className="dot" style={{ background: '#0284c7' }} /> Su Kaynağı Adayı</span>
        <span><i className="dot" style={{ background: '#ea580c' }} /> Dere / Yol Geçişi</span>
        <span><i className="dot" style={{ background: '#7c3aed' }} /> Pig / Vana İstasyonu</span>
        <span><i className="dot" style={{ background: '#d97706' }} /> İzin Verilen Üst Basınç Limiti</span>
        <span><i className="dot" style={{ background: '#dc2626' }} /> %100 SMYS / Yasak Bölge</span>
      </div>
    </div>
  );
}
