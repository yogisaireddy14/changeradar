"use client";
import { useRef, useState, type PointerEvent, type ReactNode } from "react";

const MIN_ZOOM = 0.05;
const MAX_ZOOM = 2.5;
const clamp = (value: number) => Math.min(MAX_ZOOM, Math.max(MIN_ZOOM, value));

export function GraphViewport({ width, height, label, children }: { width: number; height: number; label: string; children: (zoom: number) => ReactNode }) {
  const [zoom, setZoom] = useState(1);
  const [offset, setOffset] = useState({ x: 0, y: 0 });
  const [panning, setPanning] = useState(false);
  const viewport = useRef<HTMLDivElement>(null);
  const drag = useRef<{ id: number; x: number; y: number; startX: number; startY: number; moved: boolean } | null>(null);
  const suppressClick = useRef(false);
  const startPan = (event: PointerEvent<HTMLDivElement>) => {
    if (!event.isPrimary || (event.pointerType === "mouse" && event.button !== 0)) return;
    suppressClick.current = false;
    drag.current = { id: event.pointerId, x: event.clientX, y: event.clientY, startX: offset.x, startY: offset.y, moved: false };
  };
  const movePan = (event: PointerEvent<HTMLDivElement>) => {
    const current = drag.current;
    if (!current || current.id !== event.pointerId) return;
    const dx = event.clientX - current.x, dy = event.clientY - current.y;
    if (!current.moved && Math.hypot(dx, dy) < 5) return;
    if (!current.moved) {
      current.moved = true;
      suppressClick.current = true;
      event.currentTarget.setPointerCapture(event.pointerId);
      setPanning(true);
    }
    event.preventDefault();
    setOffset({ x: current.startX + dx, y: current.startY + dy });
  };
  const endPan = (event: PointerEvent<HTMLDivElement>) => {
    if (drag.current?.id !== event.pointerId) return;
    drag.current = null;
    setPanning(false);
    if (event.currentTarget.hasPointerCapture(event.pointerId)) event.currentTarget.releasePointerCapture(event.pointerId);
  };
  const fit = () => {
    const element = viewport.current;
    if (!element || width <= 0 || height <= 0) return;
    setZoom(clamp(Math.min((element.clientWidth - 16) / width, (element.clientHeight - 16) / height, 1)));
    setOffset({ x: 0, y: 0 });
    element.scrollTo({ left: 0, top: 0 });
  };
  return <div className="graph-viewport-wrap">
    <div className="graph-toolbar" role="group" aria-label={`${label} zoom controls`}>
      <button type="button" className="btn sm" aria-label="Zoom out" disabled={zoom <= MIN_ZOOM} onClick={() => setZoom((value) => clamp(Math.round((value - 0.25) * 100) / 100))}>-</button>
      <span className="graph-zoom-value" aria-live="polite">{Math.round(zoom * 100)}%</span>
      <button type="button" className="btn sm" aria-label="Zoom in" disabled={zoom >= MAX_ZOOM} onClick={() => setZoom((value) => clamp(Math.round((value + 0.25) * 100) / 100))}>+</button>
      <button type="button" className="btn sm" onClick={fit}>Fit</button>
      <button type="button" className="btn sm" onClick={() => { setZoom(1); setOffset({ x: 0, y: 0 }); }}>100%</button>
    </div>
    <div className="graph-viewport" ref={viewport} role="region" aria-label={`${label}. Drag to move the graph.`} tabIndex={0} data-panning={panning || undefined}
      onPointerDown={startPan} onPointerMove={movePan} onPointerUp={endPan} onPointerCancel={endPan}
      onLostPointerCapture={() => { drag.current = null; setPanning(false); }}
      onPointerLeave={(event) => { if (drag.current && !event.currentTarget.hasPointerCapture(event.pointerId)) drag.current = null; }}
      onClickCapture={(event) => { if (suppressClick.current) { event.preventDefault(); event.stopPropagation(); suppressClick.current = false; } }}>
      <div style={{ transform: `translate(${offset.x}px, ${offset.y}px)` }}>{children(zoom)}</div>
    </div>
  </div>;
}
