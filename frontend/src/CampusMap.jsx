import { useEffect, useMemo, useRef, useState } from 'react';

const collect = (geometry, points = []) => {
  if (!geometry) return points;
  const visit = (value) => {
    if (Array.isArray(value) && value.length >= 2 && value.every(Number.isFinite)) points.push(value);
    else if (Array.isArray(value)) value.forEach(visit);
  };
  visit(geometry.coordinates);
  return points;
};

export const CampusMap = ({ geojson }) => {
  const svgRef = useRef(null);
  const drag = useRef(null);
  const features = geojson?.features || [];
  const points = useMemo(() => features.flatMap((f) => collect(f.geometry)), [features]);
  const bounds = useMemo(() => {
    if (!points.length) return { x: 0, y: 0, width: 100, height: 100 };
    const xs = points.map(([x]) => x); const ys = points.map(([, y]) => y);
    const minX = Math.min(...xs); const minY = Math.min(...ys);
    return { x: minX, y: minY, width: Math.max(1, Math.max(...xs) - minX), height: Math.max(1, Math.max(...ys) - minY) };
  }, [points]);
  const [view, setView] = useState(null);
  const currentView = view || bounds;
  useEffect(() => setView(null), [geojson]);

  const zoomAtPointer = (event) => {
    event.preventDefault();
    const scale = event.deltaY < 0 ? 0.8 : 1.25;
    const pointer = svgRef.current.createSVGPoint();
    pointer.x = event.clientX; pointer.y = event.clientY;
    const anchor = pointer.matrixTransform(svgRef.current.getScreenCTM().inverse());
    const w = currentView.width * scale; const h = currentView.height * scale;
    setView({ x: anchor.x - (anchor.x - currentView.x) * scale,
      y: anchor.y - (anchor.y - currentView.y) * scale, width: w, height: h });
  };

  const startPan = (event) => { drag.current = { x: event.clientX, y: event.clientY, view: currentView }; event.currentTarget.setPointerCapture(event.pointerId); };
  const pan = (event) => {
    if (!drag.current) return;
    const rect = svgRef.current.getBoundingClientRect();
    setView({ ...drag.current.view,
      x: drag.current.view.x - (event.clientX - drag.current.x) * drag.current.view.width / rect.width,
      y: drag.current.view.y - (event.clientY - drag.current.y) * drag.current.view.height / rect.height,
    });
  };

  const renderGeometry = (feature, index) => {
    const geometry = feature.geometry;
    if (!geometry) return null;
    const row = feature.properties || feature;
    const label = row.name || row.space_type || '';
    if (geometry.type === 'Polygon') return <g key={row.id || index}><polygon points={geometry.coordinates[0].map(([x,y]) => `${x},${y}`).join(' ')} fill="#dbeafe" stroke="#263238" strokeWidth={Math.max(currentView.width / 700, 0.2)} /><text x={geometry.coordinates[0][0][0]} y={geometry.coordinates[0][0][1]} fontSize={Math.max(currentView.width / 90, 1)}>{label}</text></g>;
    if (geometry.type === 'MultiPolygon') return geometry.coordinates.map((poly, i) => <polygon key={`${row.id || index}-${i}`} points={poly[0].map(([x,y]) => `${x},${y}`).join(' ')} fill="#dbeafe" stroke="#263238" strokeWidth={Math.max(currentView.width / 700, 0.2)} />);
    if (geometry.type === 'LineString') return <polyline key={row.id || index} points={geometry.coordinates.map(([x,y]) => `${x},${y}`).join(' ')} fill="none" stroke="#1565c0" strokeWidth={Math.max(currentView.width / 500, 0.3)} />;
    if (geometry.type === 'Point') {
      const color = row.type === 'DOOR' ? '#7b1fa2' : row.type === 'LIFT' ? '#ef6c00' : '#d32f2f';
      return <circle key={row.id || index} cx={geometry.coordinates[0]} cy={geometry.coordinates[1]} r={Math.max(currentView.width / 200, 0.5)} fill={color} />;
    }
    return null;
  };

  return <div style={{ position: 'relative', width: '100%', height: 'calc(100vh - 90px)', background: '#f5f5f2', border: '1px solid #bbb', overflow: 'hidden' }}>
    <div style={{ position: 'absolute', zIndex: 1, top: 12, left: 12, background: 'white', padding: '8px 12px', borderRadius: 6, boxShadow: '0 1px 5px #999', fontSize: 13 }}>
      <strong>Plano en píxeles</strong><br />Salas · puntos morados: puertas · puntos naranjas: ascensor
    </div>
    <svg ref={svgRef} viewBox={`${currentView.x} ${currentView.y} ${currentView.width} ${currentView.height}`} preserveAspectRatio="xMidYMid meet" onWheel={zoomAtPointer} onPointerDown={startPan} onPointerMove={pan} onPointerUp={() => { drag.current = null; }} style={{ width: '100%', height: '100%', touchAction: 'none', cursor: 'grab' }}>
      {features.map(renderGeometry)}
    </svg>
  </div>;
};
