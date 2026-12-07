import React, { useMemo, useRef, useState } from 'react';
import { Lock, Unlock, Plus, Trash2, RefreshCw } from 'lucide-react';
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
  readOnly = false,
}) {
  const svgRef = useRef(null);
  const [draggingIdx, setDraggingIdx] = useState(null);
  const [selectedSplitIdx, setSelectedSplitIdx] = useState(1);
  const [addMode, setAddMode] = useState(false);
  const [kpInput, setKpInput] = useState('');
  const [rangeStart, setRangeStart] = useState('');
  const [rangeEnd, setRangeEnd] = useState('');
  const [manualError, setManualError] = useState('');

  const width = 1040;
  const topH = 260;
  const gapH = 36;
  const botH = 165;
  const totalH = topH + gapH + botH + 38;
  const padL = 70;
  const padR = 30;
  const padT = 26;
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
    const elevs = points.map((p) => p.pipe_elev_m ?? p.ground_elev_m);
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

  const splitKps = plan?.split_kps || [];
  const innerSplits = splitKps.slice(1, -1);
  const activeInnerIdx =
    innerSplits.length > 0
      ? Math.min(Math.max(1, selectedSplitIdx), splitKps.length - 2)
      : null;

  const nudgeActiveSplit = (deltaM) => {
    if (activeInnerIdx === null || busy) return;
    const curKp = splitKps[activeInnerIdx];
    if (typeof curKp !== 'number') return;
    onDragSplit(activeInnerIdx, Math.round(curKp + deltaM), true);
  };

  const handleBoundaryKeyDown = (e, splitIndex) => {
    if (e.key === 'ArrowLeft' || e.key === 'ArrowRight') {
      e.preventDefault();
      const stepM = e.shiftKey ? 100 : 10;
      const dir = e.key === 'ArrowLeft' ? -1 : 1;
      setSelectedSplitIdx(splitIndex);
      onDragSplit(splitIndex, Math.round(splitKps[splitIndex] + dir * stepM), true);
    }
  };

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

  return (
    <div className="card">
      <div className="card-header">
        <div>
          <h2>KP–kot kesiti ve basınç zarfı</h2>
          <p className="muted" style={{ marginBottom: 0 }}>
            {readOnly
              ? 'Mevcut test bölümlerinin kot profili ve NGTL 5007 basınç zarfı görünümü. Detay için bir bölüme tıklayın.'
              : 'Sınırları sürükleyin veya seçili sınırı klavye ok tuşlarıyla (±10 m, Shift+Ok: ±100 m) hassas kaydırın.'}
          </p>
        </div>
        {!readOnly && (
          <div className="toolbar">
            <button
              type="button"
              className={`btn btn-sm ${addMode ? 'btn-accent' : 'btn-outline'}`}
              onClick={() => setAddMode((v) => !v)}
              disabled={busy}
            >
              <Plus size={14} />
              {addMode ? 'Kesit Üzerine Tıklayın...' : 'Grafikten Sınır Ekle'}
            </button>
            <button
              type="button"
              className="btn btn-primary btn-sm"
              onClick={onReoptimizeRemaining}
              disabled={busy}
            >
              <RefreshCw size={13} />
              {busy ? 'Hesaplanıyor...' : 'Serbest Sınırları Yeniden Hesapla'}
            </button>
          </div>
        )}
      </div>

      {/* Manual exact KP split & section range entry */}
      {!readOnly && <div className="manual-split-bar">
        <form className="manual-split-group" onSubmit={handleManualSplitSubmit}>
          <input
            type="text"
            placeholder="KP sınırı (ör. 12+450)"
            value={kpInput}
            onChange={(e) => setKpInput(e.target.value)}
            aria-label="KP Sınırı"
          />
          <button type="submit" className="btn btn-outline btn-sm" disabled={busy}>
            <Plus size={14} />
            Sınır Ekle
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
          <button type="submit" className="btn btn-outline btn-sm" disabled={busy}>
            <Plus size={14} />
            Aralık Ekle
          </button>
        </form>

        {!readOnly && activeInnerIdx !== null && (
          <div className="preset-row" style={{ marginLeft: 'auto' }}>
            <span style={{ fontSize: '0.76rem', color: 'var(--muted)' }}>
              Seçili (<span className="num">{formatKp(splitKps[activeInnerIdx])}</span>):
            </span>
            <button type="button" className="preset-chip" disabled={busy} onClick={() => nudgeActiveSplit(-100)}>
              -100m
            </button>
            <button type="button" className="preset-chip" disabled={busy} onClick={() => nudgeActiveSplit(-10)}>
              -10m
            </button>
            <button type="button" className="preset-chip" disabled={busy} onClick={() => nudgeActiveSplit(10)}>
              +10m
            </button>
            <button type="button" className="preset-chip" disabled={busy} onClick={() => nudgeActiveSplit(100)}>
              +100m
            </button>
          </div>
        )}
      </div>}
      {!readOnly && manualError && <p className="manual-error">{manualError}</p>}

      {/* Lock/Delete chip bar for inner boundaries */}
      {!readOnly && innerSplits.length > 0 && (
        <div className="split-chips">
          <span style={{ fontSize: '0.78rem', fontWeight: 600, color: 'var(--muted)' }}>Bölüm sınırları:</span>
          {innerSplits.map((kp, i) => {
            const realIdx = i + 1;
            const isLocked = lockedSplits.some((lk) => Math.abs(lk - kp) < 2);
            const isSelected = activeInnerIdx === realIdx;
            return (
              <div
                key={`${kp}-${i}`}
                tabIndex={0}
                role="button"
                aria-label={`KP ${formatKp(kp)} sınırı`}
                className={`split-chip ${isLocked ? 'locked' : ''} ${isSelected ? 'selected' : ''}`}
                onClick={() => setSelectedSplitIdx(realIdx)}
                onKeyDown={(e) => handleBoundaryKeyDown(e, realIdx)}
              >
                <span>KP {formatKp(kp)}</span>
                <button
                  type="button"
                  title={isLocked ? 'Kilidi Aç' : 'Sınırı Kilitle'}
                  aria-label={isLocked ? 'Kilidi Aç' : 'Sınırı Kilitle'}
                  onClick={(e) => {
                    e.stopPropagation();
                    onToggleLock(kp);
                  }}
                  className="icon-btn"
                  style={{ width: 20, height: 20 }}
                >
                  {isLocked ? <Lock size={12} /> : <Unlock size={12} />}
                </button>
                <button
                  type="button"
                  title="Sınırı Sil"
                  aria-label="Sınırı Sil"
                  onClick={(e) => {
                    e.stopPropagation();
                    onRemoveSplit(kp);
                  }}
                  className="icon-btn danger"
                  style={{ width: 20, height: 20 }}
                >
                  <Trash2 size={12} />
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
          onPointerCancel={handlePointerUp}
          onPointerLeave={handlePointerLeave}
          onClick={handleChartClick}
        >
          {/* Top elevation grid */}
          {[0, 0.25, 0.5, 0.75, 1].map((frac) => {
            const el = bounds.minEl + frac * (bounds.maxEl - bounds.minEl);
            const y = syElev(el);
            return (
              <g key={`el-${frac}`}>
                <line x1={padL} y1={y} x2={width - padR} y2={y} stroke="#e5e7eb" strokeWidth="1" />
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
                fill="#b91c1c"
                fillOpacity="0.10"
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
                  fill={sec.feasible ? color : '#b91c1c'}
                  fillOpacity={sec.feasible ? (isSel ? 0.18 : 0.07) : (isSel ? 0.24 : 0.13)}
                  stroke={isSel ? '#0f3d68' : 'none'}
                  strokeWidth={isSel ? 1.5 : 0}
                />
                <text
                  x={(x1 + x2) / 2}
                  y={padT + 14}
                  textAnchor="middle"
                  fill={sec.feasible ? '#0f3d68' : '#b91c1c'}
                  className="svg-sec-label"
                >
                  {sec.label} ({fmtNum(sec.length_m / 1000, 2)} km)
                </text>
              </g>
            );
          })}

          {/* Ground & Pipe lines */}
          <path d={groundPath} fill="none" stroke="#94a3b8" strokeWidth="1.4" strokeDasharray="4 3" />
          <path d={pipePath} fill="none" stroke="#111827" strokeWidth="2.1" />

          {/* Water sources */}
          {(profile?.water_sources || []).map((ws, idx) => {
            const x = sx(ws.kp_m);
            return (
              <g key={`ws-${idx}`}>
                <circle cx={x} cy={topH - 10} r="4.5" fill="#0284c7" stroke="#ffffff" strokeWidth="1.5" />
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
                  points={`${x},${padT + 20} ${x - 4.5},${padT + 29} ${x + 4.5},${padT + 29}`}
                  fill={isStation ? '#0f3d68' : '#c2410c'}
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
                <line x1={padL} y1={y} x2={width - padR} y2={y} stroke="#e5e7eb" strokeWidth="1" />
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
                <rect
                  x={x1 + 1}
                  y={Math.min(yPmax, yPmin)}
                  width={Math.max(2, x2 - x1 - 2)}
                  height={Math.max(2, Math.abs(yPmin - yPmax))}
                  fill={sec.within_pressure_limit ? color : '#b91c1c'}
                  fillOpacity="0.20"
                />
                <line x1={x1} y1={yPmin} x2={x2} y2={yPmin} stroke="#0f3d68" strokeWidth="1.8" />
                <line x1={x1} y1={yPmax} x2={x2} y2={yPmax} stroke={sec.within_pressure_limit ? '#0f766e' : '#b91c1c'} strokeWidth="2.1" />
                <line x1={x1} y1={yAllow} x2={x2} y2={yAllow} stroke="#b45309" strokeWidth="1.5" strokeDasharray="5 3" />
                <line x1={x1} y1={y100} x2={x2} y2={y100} stroke="#b91c1c" strokeWidth="1.3" strokeDasharray="2 2" />
              </g>
            );
          })}

          {hoveredKp !== null && hoveredKp >= bounds.minKp && hoveredKp <= bounds.maxKp && (
            <line
              x1={sx(hoveredKp)}
              y1={padT}
              x2={sx(hoveredKp)}
              y2={botY0 + botH}
              stroke="#0284c7"
              strokeWidth="1.4"
              strokeDasharray="4 2"
              pointerEvents="none"
            />
          )}

          {splitKps.map((kp, idx) => {
            const x = sx(kp);
            const isEdge = idx === 0 || idx === splitKps.length - 1;
            const isLocked = lockedSplits.some((lk) => Math.abs(lk - kp) < 2);
            const isSelected = activeInnerIdx === idx;
            const strokeColor = isEdge ? '#64748b' : isLocked ? '#b45309' : '#0f3d68';
            return (
              <g key={`bound-${idx}`}>
                <line
                  x1={x}
                  y1={padT}
                  x2={x}
                  y2={botY0 + botH}
                  stroke={strokeColor}
                  strokeWidth={isEdge ? 1.4 : isSelected ? 2.6 : 2.0}
                  strokeDasharray={isEdge ? '3 3' : isLocked ? undefined : '5 2'}
                />
                {!readOnly && !isEdge && (
                  <g
                    tabIndex={0}
                    role="slider"
                    aria-label={`Bölüm sınırı KP ${formatKp(kp)}`}
                    aria-valuemin={Math.round(bounds.minKp)}
                    aria-valuemax={Math.round(bounds.maxKp)}
                    aria-valuenow={Math.round(kp)}
                    style={{ cursor: 'ew-resize', touchAction: 'none' }}
                    onKeyDown={(e) => handleBoundaryKeyDown(e, idx)}
                    onPointerDown={(e) => {
                      e.stopPropagation();
                      setSelectedSplitIdx(idx);
                      e.currentTarget.setPointerCapture?.(e.pointerId);
                      setDraggingIdx(idx);
                    }}
                  >
                    <rect x={x - 11} y={padT} width={22} height={topH - padT + gapH + botH} fill="transparent" />
                    <rect
                      x={x - 8}
                      y={topH + gapH / 2 - 7}
                      width={16}
                      height={14}
                      rx={2}
                      fill={strokeColor}
                      stroke="#ffffff"
                      strokeWidth="1.5"
                    />
                    <line x1={x - 2.5} y1={topH + gapH / 2 - 3.5} x2={x - 2.5} y2={topH + gapH / 2 + 3.5} stroke="#ffffff" strokeWidth="1.2" />
                    <line x1={x + 2.5} y1={topH + gapH / 2 - 3.5} x2={x + 2.5} y2={topH + gapH / 2 + 3.5} stroke="#ffffff" strokeWidth="1.2" />
                  </g>
                )}
                <text
                  x={x}
                  y={botY0 + botH + 17}
                  textAnchor="middle"
                  className="svg-axis-label"
                  style={isLocked ? { fill: '#b45309', fontWeight: 700 } : undefined}
                >
                  {formatKp(kp)}
                </text>
              </g>
            );
          })}
        </svg>
      </div>

      <div className="legend-row">
        <span><i className="dot" style={{ background: '#111827' }} /> Boru Kotu</span>
        <span><i className="dot" style={{ background: '#94a3b8' }} /> Zemin Kotu</span>
        <span><i className="dot" style={{ background: '#0f3d68' }} /> Otomatik Sınır / İstasyon</span>
        <span><i className="dot" style={{ background: '#b45309' }} /> Kilitli Sınır / Üst Basınç Limiti</span>
        <span><i className="dot" style={{ background: '#0284c7' }} /> Su Kaynağı</span>
        <span><i className="dot" style={{ background: '#c2410c' }} /> Dere / Yol Geçişi</span>
        <span><i className="dot" style={{ background: '#b91c1c' }} /> %100 SMYS / Yasak Bölge</span>
      </div>
    </div>
  );
}
