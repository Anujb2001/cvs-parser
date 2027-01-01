import React, { useEffect, useMemo, useState } from 'react';
import { Crosshair, Download, Loader2, Search } from 'lucide-react';
import { findAreaCentre, getAreaEvents, searchAreaNumbers, searchAreaTowers } from '../services/api';
import {
  AgentQueryResult,
  AreaNumbers,
  AreaQuery,
  AreaRing,
  AreaTower,
  SearchFilter,
} from '../types/forensic';
import { downloadCsv, fmtTs, km, messageOf, n } from '../utils/format';
import { useLoad } from '../utils/useLoad';
import { DataGrid } from './DataGrid';
import { LocationMap, MapPoint } from './LocationMap';
import { EMPTY_FILTER, SearchFilters } from './SearchFilters';
import { Busy, BUTTON, BUTTON_QUIET, ErrorNote, Field, INPUT, SimpleTable, Td, Warning } from './ui';

interface Props {
  caseId: string;
  refreshKey: number;
  onOpenNumber: (number: string) => void;
}

interface Result {
  query: AreaQuery;
  towers: AreaTower[];
  towersTruncated: boolean;
  found: AreaNumbers;
}

const COLORS = { used: '#10b981', unused: '#3b82f6', dead: '#64748b' };
/** More markers than this make the browser slow; the nearest are shown. */
const MAX_MARKERS = 1500;
const SHOWN_ROWS = 300;

const Ring: React.FC<{ ring: AreaRing }> = ({ ring }) => (
  <span className={ring === 'INSIDE' ? 'text-sky-400' : 'text-amber-400'}>{ring === 'INSIDE' ? 'Inside' : 'Buffer'}</span>
);

/** '28.6139, 77.2090' -> [lat, lon] */
function parsePlace(text: string): [number, number] | null {
  const m = /^\s*(-?\d{1,2}(?:\.\d+)?)\s*[,;\s]\s*(-?\d{1,3}(?:\.\d+)?)\s*$/.exec(text);
  if (!m) return null;
  const [lat, lon] = [Number(m[1]), Number(m[2])];
  return Math.abs(lat) <= 90 && Math.abs(lon) <= 180 ? [lat, lon] : null;
}

/** Which towers and phone numbers were within a radius of a place, and with which apps. */
export const AreaSearchPanel: React.FC<Props> = ({ caseId, refreshKey, onOpenNumber }) => {
  const [placeText, setPlaceText] = useState('');
  const [placeLabel, setPlaceLabel] = useState('');
  const [lookup, setLookup] = useState('');
  const [lookupAt, setLookupAt] = useState('');
  const [radius, setRadius] = useState('1000');
  const [buffer, setBuffer] = useState('500');
  const [filter, setFilter] = useState<SearchFilter>(EMPTY_FILTER);
  const [inputError, setInputError] = useState<string | null>(null);
  const [view, setView] = useState<'numbers' | 'towers' | 'records'>('numbers');
  const [onlyInside, setOnlyInside] = useState(false);
  const [eventsOf, setEventsOf] = useState<string | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const search = useLoad<Result>(caseId);
  const events = useLoad<AgentQueryResult>(caseId);
  const result = search.data;

  useEffect(() => setEventsOf(null), [caseId]);

  const centre = useMemo(() => parsePlace(placeText), [placeText]);
  const radiusM = Number(radius);
  const bufferM = Number(buffer);
  const sizesOk = radiusM > 0 && radiusM <= 50000 && buffer !== '' && bufferM >= 0 && bufferM <= 20000;

  const findPlace = async () => {
    const text = lookup.trim();
    if (!text) return;
    setInputError(null);
    try {
      // A phone number has digits only; a cell ID is longer or has separators
      const isNumber = /^\+?\d{10,13}$/.test(text);
      const place = await findAreaCentre({
        case_id: caseId,
        ...(isNumber ? { number: text, at: lookupAt || undefined } : { cell_id: text }),
      });
      setPlaceText(`${place.lat.toFixed(6)}, ${place.lon.toFixed(6)}`);
      setPlaceLabel(place.label);
    } catch (err) {
      setInputError(messageOf(err));
    }
  };

  const runSearch = (e: React.FormEvent) => {
    e.preventDefault();
    setInputError(null);
    if (!centre) return setInputError('Enter the place as latitude, longitude, or click it on the map.');
    if (!sizesOk) return setInputError('Radius: 1 to 50,000 m. Buffer: 0 to 20,000 m.');
    if (filter.time_from && filter.time_to && filter.time_from > filter.time_to) {
      return setInputError('The start time is after the end time.');
    }
    const query: AreaQuery = { ...filter, case_id: caseId, lat: centre[0], lon: centre[1], radius_m: radiusM, buffer_m: bufferM };
    setEventsOf(null);
    setSelected(null);
    setView('numbers');
    search.run(async () => {
      const [towers, found] = await Promise.all([searchAreaTowers(query), searchAreaNumbers(query)]);
      return { query, towers: towers.towers, towersTruncated: towers.truncated, found };
    });
  };

  const showRecords = (number: string | null) => {
    if (!result) return;
    setEventsOf(number);
    setView('records');
    events.run(() => getAreaEvents(result.query, number ?? undefined));
  };

  const inRing = <T extends { ring: AreaRing }>(rows: T[]) => (onlyInside ? rows.filter((r) => r.ring === 'INSIDE') : rows);
  const towers = inRing(result?.towers ?? []);
  const numbers = inRing(result?.found.numbers ?? []);

  const points = useMemo<MapPoint[]>(
    () =>
      towers.slice(0, MAX_MARKERS).map((t) => ({
        key: t.cell,
        lat: t.lat,
        lon: t.lon,
        color: t.records ? COLORS.used : t.out_of_service ? COLORS.dead : COLORS.unused,
        radius: t.records ? 8 : 5,
        title: t.site_name || t.cell,
        details: [
          ['Cell ID', t.cell],
          ['Operator', t.operator],
          ['Address', t.address || '—'],
          ['Distance', km(t.distance)],
          ['Direction', t.azimuth === null ? '—' : `${t.azimuth}°`],
          ['Case records', n(t.records)],
          ['Numbers', n(t.numbers)],
          ['Status', t.status || '—'],
        ],
        emphasis: t.records > 0,
      })),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [result, onlyInside]
  );

  // The circle follows the input, so the area is seen before searching
  const lat = centre?.[0];
  const lon = centre?.[1];
  const area = useMemo(
    () => (lat !== undefined && lon !== undefined && sizesOk ? { lat, lon, radius: radiusM, buffer: bufferM } : null),
    [lat, lon, radiusM, bufferM, sizesOk]
  );
  const changed =
    result &&
    (result.query.lat !== lat || result.query.lon !== lon || result.query.radius_m !== radiusM || result.query.buffer_m !== bufferM);

  const exportNumbers = () => {
    if (!result) return;
    const rows: unknown[][] = [];
    for (const x of numbers) {
      const base = [x.phone, x.ring, x.nearest_m, x.records, x.cells, x.first_seen, x.last_seen, x.imeis.join(' '), x.operators.join(' '), x.sources.join(' ')];
      const uses = x.apps.flatMap((a) =>
        a.connections.length
          ? a.connections.map((c) => [a.app, a.category, a.confidence, c.time, c.public_ip, c.public_port || '', c.dest_ip, c.dest_port])
          : [[a.app, a.category, a.confidence, '', '', '', '', '']]
      );
      for (const use of uses.length ? uses : [Array(8).fill('')]) rows.push([...base, ...use]);
    }
    downloadCsv(
      `area_${caseId}_${result.query.lat}_${result.query.lon}.csv`,
      ['number', 'ring', 'nearest_tower_m', 'records', 'cells', 'first_seen', 'last_seen', 'imeis', 'operators', 'sources',
        'app', 'activity', 'confidence', 'connection_time', 'public_ip', 'public_port', 'destination_ip', 'destination_port'],
      rows
    );
  };

  const exportTowers = () =>
    downloadCsv(
      `towers_${caseId}.csv`,
      ['cell_id', 'operator', 'ring', 'distance_m', 'latitude', 'longitude', 'azimuth', 'site', 'address', 'status', 'records', 'numbers'],
      towers.map((t) => [t.cell, t.operator, t.ring, t.distance, t.lat, t.lon, t.azimuth, t.site_name, t.address, t.status, t.records, t.numbers])
    );

  return (
    <div className="space-y-4">
      <form onSubmit={runSearch} className="space-y-3">
        <div className="flex flex-wrap items-end gap-3">
          <Field label="Place (latitude, longitude)">
            <input
              className={`${INPUT} w-56`}
              placeholder="click the map, or 28.6139, 77.2090"
              value={placeText}
              onChange={(e) => {
                setPlaceText(e.target.value);
                setPlaceLabel('');
              }}
            />
          </Field>
          <Field label="Radius (m)">
            <input type="number" min={1} max={50000} className={`${INPUT} w-24`} value={radius} onChange={(e) => setRadius(e.target.value)} />
          </Field>
          <Field label="Buffer around it (m)">
            <input type="number" min={0} max={20000} className={`${INPUT} w-24`} value={buffer} onChange={(e) => setBuffer(e.target.value)} />
          </Field>
          <button type="submit" disabled={!caseId || search.loading} className={BUTTON}>
            {search.loading ? <Loader2 className="w-4 h-4 animate-spin" /> : <Search className="w-4 h-4" />} Search area
          </button>
        </div>
        <div className="flex flex-wrap items-end gap-3">
          <Field label="Or take the place of a cell ID or number">
            <input
              className={`${INPUT} w-56`}
              placeholder="cell ID or mobile number"
              value={lookup}
              onChange={(e) => setLookup(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter') {
                  e.preventDefault();
                  findPlace();
                }
              }}
            />
          </Field>
          <Field label="Number: at time (empty = latest)">
            <input type="datetime-local" className={INPUT} value={lookupAt} onChange={(e) => setLookupAt(e.target.value)} />
          </Field>
          <button type="button" onClick={findPlace} className={BUTTON_QUIET}>
            <Crosshair className="w-3.5 h-3.5" /> Use this place
          </button>
          {placeLabel && <span className="text-xs text-slate-400 pb-2">{placeLabel}</span>}
        </div>
        <SearchFilters caseId={caseId} refreshKey={refreshKey} value={filter} onChange={setFilter} />
      </form>

      <ErrorNote text={inputError ?? search.error} />

      <div className="h-[420px]">
        <LocationMap
          points={points}
          area={area}
          fitKey={`${lat}|${lon}|${radiusM}|${bufferM}|${result?.towers.length ?? 0}`}
          selectedKey={selected}
          onSelect={setSelected}
          onPick={(la, lo) => {
            setPlaceText(`${la.toFixed(6)}, ${lo.toFixed(6)}`);
            setPlaceLabel('Chosen on the map');
          }}
        />
      </div>
      <p className="text-[11px] text-slate-500">
        Blue circle: radius. Amber: buffer. Green towers have records of this case, blue ones do not, grey ones are out of
        service. A phone is somewhere in a tower's coverage, not at the tower itself.
      </p>

      {search.loading && <Busy />}

      {result && (
        <>
          {changed && <Warning>The place or size changed after this search. Search again to update the lists.</Warning>}
          {result.found.analysis.ipdr_records > 0 && !result.found.analysis.analysed && (
            <Warning>The IPDR records are not analysed yet, so no apps are shown. Run Analyse IPDR on the IPDR Apps tab.</Warning>
          )}
          {result.found.analysis.stale && (
            <Warning>New IPDR files were imported after the last app analysis. Re-analyse to include their apps.</Warning>
          )}
          <div className="flex flex-wrap items-center gap-2">
            {(
              [
                ['numbers', `Numbers (${n(result.found.total_numbers)})`],
                ['towers', `Towers (${n(result.towers.length)}${result.towersTruncated ? '+' : ''})`],
                ['records', eventsOf ? `Records of ${eventsOf}` : 'All records'],
              ] as const
            ).map(([id, label]) => (
              <button
                key={id}
                type="button"
                onClick={() => (id === 'records' && !events.data ? showRecords(null) : setView(id))}
                className={`px-3 py-1.5 rounded-lg text-xs font-semibold ${
                  view === id ? 'bg-blue-600 text-white' : 'bg-slate-950 border border-slate-800 text-slate-400 hover:bg-slate-800'
                }`}
              >
                {label}
              </button>
            ))}
            {view !== 'records' && (
              <>
                <label className="flex items-center gap-1.5 text-xs text-slate-300 ml-2">
                  <input type="checkbox" checked={onlyInside} onChange={(e) => setOnlyInside(e.target.checked)} /> Without the buffer
                </label>
                <button type="button" className={`${BUTTON_QUIET} ml-auto`} onClick={view === 'numbers' ? exportNumbers : exportTowers}>
                  <Download className="w-3.5 h-3.5" /> CSV
                </button>
              </>
            )}
            {view === 'records' && eventsOf && (
              <button type="button" className={BUTTON_QUIET} onClick={() => showRecords(null)}>
                Show all numbers
              </button>
            )}
          </div>

          {(result.found.unlocated_records > 0 || result.found.hidden_service_numbers > 0) && (
            <p className="text-xs text-slate-400">
              Not in this list:{' '}
              {[
                result.found.unlocated_records > 0 &&
                  `${n(result.found.unlocated_records)} records of ${n(result.found.unlocated_numbers)} numbers whose cell has no known location`,
                result.found.hidden_service_numbers > 0 && `${n(result.found.hidden_service_numbers)} service or company numbers in the area`,
              ]
                .filter(Boolean)
                .join('; ')}
              .
            </p>
          )}

          {view === 'numbers' && (
            <>
              <SimpleTable
                maxHeight="max-h-[32rem]"
                head={['Number', 'Where', 'Records', 'First – last seen', 'IMEI', 'Operator / source', 'Apps and public IP', '']}
                empty="No number of this case was seen in this area with these filters."
              >
                {numbers.slice(0, SHOWN_ROWS).map((x) => (
                  <tr key={x.phone} className="hover:bg-slate-800/40">
                    <Td className="font-mono font-semibold">
                      <button type="button" onClick={() => onOpenNumber(x.phone)} className="text-sky-400 hover:underline">
                        {x.phone}
                      </button>
                    </Td>
                    <Td className="whitespace-nowrap">
                      <Ring ring={x.ring} /> <span className="text-slate-500">{km(x.nearest_m)}</span>
                    </Td>
                    <Td className="font-mono">{n(x.records)}</Td>
                    <Td className="text-slate-400">
                      {fmtTs(x.first_seen)} – {fmtTs(x.last_seen)}
                    </Td>
                    <Td className="font-mono text-slate-400">{x.imeis.join(', ') || '—'}</Td>
                    <Td className="text-slate-400">
                      {x.operators.join(', ')}
                      <span className="block text-slate-500">{x.sources.join(', ')}</span>
                    </Td>
                    <Td>
                      {x.apps.map((a) => (
                        <details key={`${a.app}${a.category}`}>
                          <summary className="cursor-pointer whitespace-nowrap">
                            {a.app} <span className="text-slate-500">{a.category === 'CALL' ? 'call' : 'message'} · {n(a.records)} · {a.confidence}</span>
                          </summary>
                          {a.connections.map((c, i) => (
                            <p key={i} className="font-mono text-slate-400 pl-3">
                              {fmtTs(c.time)} {c.public_ip}
                              {c.public_port > 0 && ` port ${c.public_port}`}
                            </p>
                          ))}
                          {a.connections.length === 0 && <p className="pl-3 text-slate-500">No public IP in the file</p>}
                        </details>
                      ))}
                    </Td>
                    <Td>
                      <button type="button" onClick={() => showRecords(x.phone)} className="text-sky-400 hover:underline">
                        Records
                      </button>
                    </Td>
                  </tr>
                ))}
              </SimpleTable>
              {numbers.length > SHOWN_ROWS && (
                <p className="text-xs text-slate-500">Showing the first {SHOWN_ROWS}; the CSV has {n(numbers.length)}.</p>
              )}
              {result.found.total_numbers > result.found.numbers.length && (
                <p className="text-xs text-amber-400">
                  Only {n(result.found.numbers.length)} of {n(result.found.total_numbers)} numbers are loaded. Use a smaller area or a shorter time.
                </p>
              )}
            </>
          )}

          {view === 'towers' && (
            <>
              <SimpleTable
                maxHeight="max-h-[32rem]"
                head={['Cell ID', 'Operator', 'Where', 'Site / address', 'Direction', 'Status', 'Records', 'Numbers']}
                empty="No tower in this area. Check that the cell tower master of this state is uploaded."
              >
                {towers.slice(0, SHOWN_ROWS).map((t) => (
                  <tr key={t.cell} onClick={() => setSelected(t.cell)} className="hover:bg-slate-800/40 cursor-pointer">
                    <Td className="font-mono">{t.cell}</Td>
                    <Td>{t.operator}</Td>
                    <Td className="whitespace-nowrap">
                      <Ring ring={t.ring} /> <span className="text-slate-500">{km(t.distance)}</span>
                    </Td>
                    <Td className="text-slate-400">
                      {[t.site_name, t.address].filter(Boolean).join(': ') || (t.in_master ? '—' : 'Only known from the operator file')}
                    </Td>
                    <Td>{t.azimuth === null ? '—' : `${t.azimuth}°`}</Td>
                    <Td className={t.out_of_service ? 'text-amber-400' : 'text-slate-400'}>{t.status || '—'}</Td>
                    <Td className="font-mono">{n(t.records)}</Td>
                    <Td className="font-mono">{n(t.numbers)}</Td>
                  </tr>
                ))}
              </SimpleTable>
              {towers.length > SHOWN_ROWS && (
                <p className="text-xs text-slate-500">
                  Showing the nearest {SHOWN_ROWS}; the CSV has {n(towers.length)}.
                  {towers.length > MAX_MARKERS && ` The map shows the nearest ${n(MAX_MARKERS)}.`}
                </p>
              )}
            </>
          )}

          {view === 'records' && (
            <>
              {events.loading && <Busy text="Loading records…" />}
              <ErrorNote text={events.error} />
              {!events.loading && <DataGrid result={events.data} />}
            </>
          )}
        </>
      )}
    </div>
  );
};
