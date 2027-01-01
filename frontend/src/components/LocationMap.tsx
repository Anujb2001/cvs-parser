import React, { useEffect, useRef, useState } from 'react';
import L from 'leaflet';
import 'leaflet/dist/leaflet.css';
import { PMTiles } from 'pmtiles';
import { leafletLayer } from 'protomaps-leaflet';

// protomaps-leaflet extends the global Leaflet object
(window as unknown as { L: typeof L }).L = L;

/**
 * Offline base map, served by the frontend's nginx from the local map_tiles/ folder
 * (see map_tiles/README.md); nothing is fetched from the internet. The vector street
 * map base.pmtiles is used when installed, otherwise PNG tiles (VITE_TILE_URL).
 */
const VECTOR_MAP_URL = '/tiles/base.pmtiles';
const ATTRIBUTION = '© OpenStreetMap contributors (offline copy)';
const TILE_URL: string = import.meta.env.VITE_TILE_URL || '/tiles/{z}/{x}/{y}.png';
const TILE_MAX_ZOOM = Number(import.meta.env.VITE_TILE_MAX_ZOOM || 18);
// Centre of India, used before there is anything to show
const DEFAULT_VIEW: [number, number] = [22.5, 79];

export interface MapPoint {
  key: string;
  lat: number;
  lon: number;
  color: string;
  /** Circle radius in pixels. */
  radius: number;
  /** Text inside a numbered pin (movement trail). Without it the point is a plain circle. */
  label?: string;
  title: string;
  details: [string, string][];
  /** Drawn on top, with a white ring. */
  emphasis?: boolean;
}

interface LocationMapProps {
  points: MapPoint[];
  /** Line through the points in order (movement trail). */
  path?: [number, number][];
  /** Point to pan to and open. */
  selectedKey?: string | null;
  /** The map re-fits to the points whenever this changes. */
  fitKey: string;
  onSelect?: (key: string) => void;
  /** Search area: the place itself and the ring around it, in metres. */
  area?: { lat: number; lon: number; radius: number; buffer: number } | null;
  /** Called with the clicked place. The pointer becomes a cross. */
  onPick?: (lat: number, lon: number) => void;
}

/** Popup content as DOM nodes: values come from operator files, so never as HTML. */
function popupContent(point: MapPoint): HTMLElement {
  const root = document.createElement('div');
  root.style.minWidth = '200px';
  const title = document.createElement('div');
  title.textContent = point.title;
  title.style.fontWeight = '700';
  title.style.marginBottom = '4px';
  root.appendChild(title);
  for (const [label, value] of point.details) {
    const row = document.createElement('div');
    row.style.fontSize = '12px';
    const b = document.createElement('span');
    b.textContent = `${label}: `;
    b.style.color = '#64748b';
    row.appendChild(b);
    row.appendChild(document.createTextNode(value));
    root.appendChild(row);
  }
  return root;
}

function numberedIcon(point: MapPoint): L.DivIcon {
  const size = point.emphasis ? 30 : 24;
  const el = document.createElement('div');
  el.textContent = point.label ?? '';
  Object.assign(el.style, {
    width: `${size}px`,
    height: `${size}px`,
    lineHeight: `${size}px`,
    borderRadius: '50%',
    background: point.color,
    color: '#fff',
    fontSize: point.label && point.label.length > 2 ? '9px' : '11px',
    fontWeight: '700',
    textAlign: 'center',
    border: `2px solid ${point.emphasis ? '#fff' : 'rgba(15,23,42,0.9)'}`,
    boxShadow: '0 1px 4px rgba(0,0,0,0.6)',
  });
  return L.divIcon({ html: el, className: '', iconSize: [size, size], iconAnchor: [size / 2, size / 2] });
}

export const LocationMap: React.FC<LocationMapProps> = ({ points, path, selectedKey, fitKey, onSelect, area, onPick }) => {
  const containerRef = useRef<HTMLDivElement>(null);
  const mapRef = useRef<L.Map | null>(null);
  const layerRef = useRef<L.LayerGroup | null>(null);
  const markersRef = useRef<Map<string, L.Marker | L.CircleMarker>>(new Map());
  const pendingFitRef = useRef<L.LatLngBounds | null>(null);
  const onSelectRef = useRef(onSelect);
  onSelectRef.current = onSelect;
  const onPickRef = useRef(onPick);
  onPickRef.current = onPick;
  const areaLayerRef = useRef<L.LayerGroup | null>(null);
  const [tiles, setTiles] = useState<'unknown' | 'ok' | 'missing'>('unknown');

  // Create the map once
  useEffect(() => {
    if (!containerRef.current) return;
    const map = L.map(containerRef.current, { preferCanvas: false, zoomControl: true }).setView(DEFAULT_VIEW, 5);
    map.setMaxZoom(TILE_MAX_ZOOM);
    let removed = false;
    const addRasterTiles = () => {
      let loaded = 0;
      let failed = 0;
      L.tileLayer(TILE_URL, { maxZoom: TILE_MAX_ZOOM, attribution: ATTRIBUTION })
        .on('tileload', () => {
          loaded += 1;
          setTiles('ok');
        })
        .on('tileerror', () => {
          failed += 1;
          if (!loaded && failed >= 4) setTiles('missing');
        })
        .addTo(map);
    };
    const vectorMap = new PMTiles(new URL(VECTOR_MAP_URL, window.location.origin).href);
    vectorMap.getHeader().then(
      (header) => {
        if (removed) return;
        const layer = leafletLayer({
          url: vectorMap,
          flavor: 'light',
          lang: 'en',
          maxDataZoom: header.maxZoom,
          maxZoom: TILE_MAX_ZOOM,
          attribution: ATTRIBUTION,
        }) as unknown as L.GridLayer;
        layer.addTo(map);
        setTiles('ok');
      },
      () => {
        if (!removed) addRasterTiles();
      },
    );
    // Plain text instead of Leaflet's default link to leafletjs.com (air-gapped)
    map.attributionControl.setPrefix('Leaflet');
    L.control.scale({ imperial: false }).addTo(map);
    areaLayerRef.current = L.layerGroup().addTo(map);
    layerRef.current = L.layerGroup().addTo(map);
    map.on('click', (e) => onPickRef.current?.(e.latlng.lat, e.latlng.wrap().lng));
    mapRef.current = map;
    // The map starts on a hidden tab: re-measure when it becomes visible or resizes
    const observer = new ResizeObserver(() => {
      map.invalidateSize();
      const pending = pendingFitRef.current;
      if (pending && containerRef.current?.offsetWidth) {
        pendingFitRef.current = null;
        map.fitBounds(pending, { maxZoom: 15 });
      }
    });
    observer.observe(containerRef.current);
    return () => {
      removed = true;
      observer.disconnect();
      map.remove();
      mapRef.current = null;
    };
  }, []);

  // Draw points and path
  useEffect(() => {
    const layer = layerRef.current;
    if (!layer) return;
    layer.clearLayers();
    markersRef.current.clear();
    if (path && path.length > 1) {
      L.polyline(path, { color: '#38bdf8', weight: 3, opacity: 0.8, dashArray: '6 6' }).addTo(layer);
    }
    // Emphasised points last so they are drawn on top
    const ordered = [...points.filter((p) => !p.emphasis), ...points.filter((p) => p.emphasis)];
    for (const p of ordered) {
      const marker = p.label
        ? L.marker([p.lat, p.lon], { icon: numberedIcon(p), zIndexOffset: p.emphasis ? 1000 : 0 })
        : L.circleMarker([p.lat, p.lon], {
            radius: p.radius,
            color: p.emphasis ? '#ffffff' : p.color,
            weight: p.emphasis ? 3 : 1.5,
            fillColor: p.color,
            fillOpacity: 0.55,
            bubblingMouseEvents: false, // a click on a tower is not a click on the map
          });
      marker.bindPopup(popupContent(p)).bindTooltip(p.title, { direction: 'top' });
      marker.on('click', () => onSelectRef.current?.(p.key));
      marker.addTo(layer);
      markersRef.current.set(p.key, marker);
    }
  }, [points, path]);

  // Draw the search area, under the points
  useEffect(() => {
    const layer = areaLayerRef.current;
    if (!layer) return;
    layer.clearLayers();
    if (!area) return;
    const centre: [number, number] = [area.lat, area.lon];
    if (area.buffer > 0) {
      L.circle(centre, {
        radius: area.radius + area.buffer,
        color: '#f59e0b',
        weight: 1.5,
        dashArray: '6 6',
        fillOpacity: 0.05,
        interactive: false,
      }).addTo(layer);
    }
    L.circle(centre, { radius: area.radius, color: '#38bdf8', weight: 2, fillOpacity: 0.08, interactive: false }).addTo(layer);
    L.circleMarker(centre, { radius: 4, color: '#fff', fillColor: '#ef4444', fillOpacity: 1, weight: 2, interactive: false }).addTo(layer);
  }, [area]);

  // Fit to the area or the points when the data set changes
  useEffect(() => {
    const map = mapRef.current;
    if (!map || (points.length === 0 && !area)) return;
    const bounds = area
      ? L.latLng(area.lat, area.lon).toBounds(2.2 * (area.radius + area.buffer))
      : L.latLngBounds(points.map((p) => [p.lat, p.lon] as [number, number])).pad(0.2);
    // A hidden map has no size: fit once it is shown
    if (!containerRef.current?.offsetWidth) pendingFitRef.current = bounds;
    else map.fitBounds(bounds, { maxZoom: 15 });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [fitKey]);

  // Pan to and open the selected point
  useEffect(() => {
    const map = mapRef.current;
    const marker = selectedKey ? markersRef.current.get(selectedKey) : undefined;
    if (!map || !marker) return;
    map.setView(marker.getLatLng(), Math.max(map.getZoom(), 14));
    marker.openPopup();
  }, [selectedKey]);

  return (
    <div className="relative h-full w-full">
      <div ref={containerRef} className={`h-full w-full rounded-lg ${onPick ? 'pick-place' : ''}`} style={{ background: '#0f172a' }} />
      {tiles === 'missing' && (
        <div className="absolute top-2 right-2 z-[500] max-w-sm bg-slate-950/90 border border-amber-500/40 text-amber-300 text-[11px] rounded-md px-3 py-2">
          No offline base map installed: towers are shown on a blank background. Put map tiles in{' '}
          <code className="text-amber-200">map_tiles/</code> (see map_tiles/README.md).
        </div>
      )}
    </div>
  );
};
