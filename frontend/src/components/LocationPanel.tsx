import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { AlertCircle, Loader2, MapPin, Moon, Sun, Route, RadioTower, Users, Clock, Search, Info } from 'lucide-react';
import { LocationMap, MapPoint } from './LocationMap';
import { getCompanions, getLocationProfile } from '../services/api';
import {
  AgentQueryResult,
  CompanionsResult,
  LocationAnswer,
  LocationMode,
  LocationProfile,
  LocationTower,
} from '../types/forensic';

/** 'towers' (most used towers) is only offered here; the others can also come from the AI query bar. */
type PanelMode = LocationMode | 'towers';

const MODES: { id: PanelMode; label: string; icon: React.ElementType }[] = [
  { id: 'trail', label: 'Movement trail', icon: Route },
  { id: 'last', label: 'Last location', icon: Clock },
  { id: 'towers', label: 'Most used towers', icon: RadioTower },
  { id: 'night', label: 'Night stay (11 PM–6 AM)', icon: Moon },
  { id: 'day', label: 'Day location (9 AM–6 PM)', icon: Sun },
  { id: 'companions', label: 'Companions', icon: Users },
];

const COLORS = {
  stop: '#0ea5e9',
  first: '#10b981',
  last: '#ef4444',
  tower: '#3b82f6',
  night: '#6366f1',
  day: '#f59e0b',
  shared: '#ec4899',
  faded: '#475569',
  query: '#22d3ee',
};

const MAX_LABELLED_STOPS = 300;

/** '2026-07-07 08:15:00' -> '07-07-2026 08:15' (day first, as officers write dates). */
function fmtTs(ts: string | null | undefined): string {
  if (!ts) return '—';
  const m = /^(\d{4})-(\d{2})-(\d{2})[ T](\d{2}):(\d{2})/.exec(ts);
  return m ? `${m[3]}-${m[2]}-${m[1]} ${m[4]}:${m[5]}` : ts;
}

/** Backend time -> value for <input type="datetime-local">. */
function toInput(ts: string | null): string {
  return ts ? ts.replace(' ', 'T').slice(0, 16) : '';
}

function place(t: { cell: string; address: string | null; town?: string | null } | undefined, cell = ''): string {
  if (!t) return cell || '—';
  return t.address || t.town || t.cell;
}

function towerRadius(count: number, max: number): number {
  return 6 + 16 * Math.sqrt(count / Math.max(max, 1));
}

/** Consecutive records on the same cell, merged into one stop. */
interface Stop {
  key: string;
  index: number;
  cell: string;
  lat: number | null;
  lon: number | null;
  from: string;
  to: string;
  records: number;
  activities: string[];
}

function buildStops(profile: LocationProfile): Stop[] {
  const stops: Stop[] = [];
  for (const e of profile.events) {
    if (!e.cell) continue;
    const last = stops[stops.length - 1];
    if (last && last.cell === e.cell) {
      last.to = e.ts;
      last.records += 1;
      if (!last.activities.includes(e.activity)) last.activities.push(e.activity);
    } else {
      stops.push({
        key: `stop-${stops.length}`,
        index: stops.length + 1,
        cell: e.cell,
        lat: e.lat,
        lon: e.lon,
        from: e.ts,
        to: e.ts,
        records: 1,
        activities: [e.activity],
      });
    }
  }
  return stops;
}

/** Points from an AI query result that has latitude/longitude columns. */
function queryPoints(result: AgentQueryResult | null): MapPoint[] {
  if (!result || result.kind === 'LOCATION') return [];
  const latIdx = result.columns.findIndex((c) => /^(lat|latitude)$/i.test(c));
  const lonIdx = result.columns.findIndex((c) => /^(lon|lng|long|longitude)$/i.test(c));
  if (latIdx < 0 || lonIdx < 0) return [];
  const points: MapPoint[] = [];
  result.rows.forEach((row, i) => {
    const lat = Number(row[latIdx]);
    const lon = Number(row[lonIdx]);
    if (row[latIdx] === null || row[lonIdx] === null || !Number.isFinite(lat) || !Number.isFinite(lon)) return;
    points.push({
      key: `row-${i}`,
      lat,
      lon,
      color: COLORS.query,
      radius: 7,
      title: `Result row ${i + 1}`,
      details: result.columns.map((c, j) => [c, String(row[j])] as [string, string]).filter((_, j) => j !== latIdx && j !== lonIdx),
    });
  });
  return points;
}

const Card: React.FC<{ label: string; value: React.ReactNode; sub?: React.ReactNode; tone?: string }> = ({
  label,
  value,
  sub,
  tone = 'text-slate-100',
}) => (
  <div className="bg-slate-950 border border-slate-800 rounded-lg px-3 py-2 min-w-0">
    <p className="text-[11px] uppercase tracking-wider text-slate-500">{label}</p>
    <p className={`text-sm font-bold truncate ${tone}`}>{value}</p>
    {sub && <p className="text-[11px] text-slate-400 truncate">{sub}</p>}
  </div>
);

interface LocationPanelProps {
  caseId: string;
  /** Location question answered from the AI query bar. */
  answer: LocationAnswer | null;
  /** Latest AI query result; plotted when it has latitude/longitude columns. */
  queryResult: AgentQueryResult | null;
}

export const LocationPanel: React.FC<LocationPanelProps> = ({ caseId, answer, queryResult }) => {
  const [number, setNumber] = useState('');
  const [from, setFrom] = useState('');
  const [to, setTo] = useState('');
  const [mode, setMode] = useState<PanelMode>('trail');
  const [profile, setProfile] = useState<LocationProfile | null>(null);
  const [note, setNote] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const [view, setView] = useState<'profile' | 'query'>('profile');

  const [windowMinutes, setWindowMinutes] = useState(15);
  const [companions, setCompanions] = useState<CompanionsResult | null>(null);
  const [companionsKey, setCompanionsKey] = useState('');
  const [companionsLoading, setCompanionsLoading] = useState(false);
  const [highlightNumbers, setHighlightNumbers] = useState<string[]>([]);
  const [selectedCompanion, setSelectedCompanion] = useState<string | null>(null);

  // A location question from the AI query bar
  useEffect(() => {
    if (!answer) return;
    setNumber(answer.number);
    setFrom(toInput(answer.time_from));
    setTo(toInput(answer.time_to));
    setMode(answer.mode);
    setProfile(answer.profile);
    setNote(answer.note);
    setHighlightNumbers(answer.other_numbers);
    setSelectedCompanion(answer.other_numbers[0] ?? null);
    setSelected(null);
    setError(null);
    setView('profile');
  }, [answer]);

  // A new SQL result with coordinates is shown on the map
  const sqlPoints = useMemo(() => queryPoints(queryResult), [queryResult]);
  useEffect(() => {
    if (sqlPoints.length > 0) setView('query');
  }, [sqlPoints]);

  const locate = useCallback(
    async (num: string, nextMode?: PanelMode) => {
      if (!num.trim()) return;
      setLoading(true);
      setError(null);
      try {
        const res = await getLocationProfile(caseId, num, from || undefined, to || undefined);
        setProfile(res);
        setNumber(res.number);
        setNote(null);
        setSelected(null);
        setHighlightNumbers([]);
        setSelectedCompanion(null);
        setView('profile');
        if (nextMode) setMode(nextMode);
      } catch (err) {
        setError(err instanceof Error ? err.message : String(err));
      } finally {
        setLoading(false);
      }
    },
    [caseId, from, to]
  );

  // Companions are a separate query: run it when that view is opened
  useEffect(() => {
    if (mode !== 'companions' || !profile) return;
    const key = `${profile.case_id}|${profile.number}|${windowMinutes}|${profile.time_from}|${profile.time_to}`;
    if (key === companionsKey) return;
    setCompanionsKey(key);
    setCompanionsLoading(true);
    getCompanions(profile.case_id, profile.number, windowMinutes, profile.time_from ?? undefined, profile.time_to ?? undefined)
      .then(setCompanions)
      .catch((err) => setError(err instanceof Error ? err.message : String(err)))
      .finally(() => setCompanionsLoading(false));
  }, [mode, profile, windowMinutes, companionsKey]);

  const towersByCell = useMemo(() => {
    const m = new Map<string, LocationTower>();
    profile?.towers.forEach((t) => m.set(t.cell, t));
    return m;
  }, [profile]);

  const stops = useMemo(() => (profile ? buildStops(profile) : []), [profile]);
  const located = useMemo(() => profile?.towers.filter((t) => t.lat !== null && t.lon !== null) ?? [], [profile]);

  // ---- What the map draws for each mode ----
  const { points, path } = useMemo((): { points: MapPoint[]; path?: [number, number][] } => {
    if (view === 'query') return { points: sqlPoints };
    if (!profile) return { points: [] };

    const towerPoint = (t: LocationTower, color: string, count: number, max: number, emphasis = false): MapPoint => ({
      key: `tower-${t.cell}`,
      lat: t.lat as number,
      lon: t.lon as number,
      color,
      radius: towerRadius(count, max),
      emphasis,
      title: place(t),
      details: [
        ['Cell ID', t.cell],
        ['Records', String(t.events)],
        ['Nights (11 PM–6 AM)', `${t.nights} (${t.night_events} records)`],
        ['Days (9 AM–6 PM)', `${t.days} (${t.day_events} records)`],
        ['First seen', fmtTs(t.first_seen)],
        ['Last seen', fmtTs(t.last_seen)],
        ['Operator', t.operators.join(', ')],
        ...(t.azimuth !== null ? [['Azimuth', `${t.azimuth}°`] as [string, string]] : []),
      ],
    });

    if (mode === 'trail') {
      const locatedStops = stops.filter((s) => s.lat !== null && s.lon !== null);
      const labelled = locatedStops.length <= MAX_LABELLED_STOPS;
      const pts = locatedStops.map((s, i): MapPoint => {
        const isFirst = i === 0;
        const isLast = i === locatedStops.length - 1;
        return {
          key: s.key,
          lat: s.lat as number,
          lon: s.lon as number,
          color: isLast ? COLORS.last : isFirst ? COLORS.first : COLORS.stop,
          radius: 6,
          label: labelled ? String(s.index) : undefined,
          emphasis: isFirst || isLast,
          title: `#${s.index} ${place(towersByCell.get(s.cell), s.cell)}`,
          details: [
            ['From', fmtTs(s.from)],
            ['To', fmtTs(s.to)],
            ['Records', String(s.records)],
            ['Activity', s.activities.join(', ')],
            ['Cell ID', s.cell],
          ],
        };
      });
      return { points: pts, path: locatedStops.map((s) => [s.lat as number, s.lon as number]) };
    }

    if (mode === 'last') {
      const last = profile.summary.last_location;
      const pts = located
        .filter((t) => t.cell !== last?.cell)
        .map((t) => towerPoint(t, COLORS.faded, 1, 4));
      const lastTower = last ? towersByCell.get(last.cell) : undefined;
      if (lastTower) {
        pts.push({ ...towerPoint(lastTower, COLORS.last, 4, 4, true), title: `Last seen here: ${place(lastTower)}` });
      }
      return { points: pts };
    }

    if (mode === 'towers') {
      const max = Math.max(...located.map((t) => t.events), 1);
      return { points: located.map((t, i) => towerPoint(t, COLORS.tower, t.events, max, i === 0)) };
    }

    if (mode === 'night' || mode === 'day') {
      const key = mode === 'night' ? 'night_events' : 'day_events';
      const best = mode === 'night' ? profile.summary.night_stay : profile.summary.day_location;
      const used = located.filter((t) => t[key] > 0);
      const max = Math.max(...used.map((t) => t[key]), 1);
      const color = mode === 'night' ? COLORS.night : COLORS.day;
      return { points: used.map((t) => towerPoint(t, color, t[key], max, t.cell === best?.cell)) };
    }

    // companions: the target's towers, with the selected companion's shared towers highlighted
    const shared = new Set(companions?.companions.find((c) => c.number === selectedCompanion)?.cells ?? []);
    const max = Math.max(...located.map((t) => t.events), 1);
    return {
      points: located.map((t) =>
        shared.has(t.cell) ? towerPoint(t, COLORS.shared, t.events, max, true) : towerPoint(t, COLORS.faded, t.events, max)
      ),
    };
  }, [view, sqlPoints, profile, mode, stops, located, towersByCell, companions, selectedCompanion]);

  const fitKey = `${view}|${profile?.number}|${profile?.time_from}|${profile?.time_to}|${mode}|${selectedCompanion}|${queryResult?.generated_sql}`;

  const companionList = useMemo(() => {
    const list = companions?.companions ?? [];
    // Numbers named in the question first
    return [...list].sort((a, b) => Number(highlightNumbers.includes(b.number)) - Number(highlightNumbers.includes(a.number)));
  }, [companions, highlightNumbers]);

  // ---- Side list for each mode ----
  const renderList = () => {
    if (view === 'query') {
      return (
        <p className="text-xs text-slate-400 p-2">
          {sqlPoints.length} result rows with latitude/longitude from the last AI query. Click a point for its values.
        </p>
      );
    }
    if (!profile) return null;

    if (mode === 'trail') {
      return (
        <ol className="space-y-1">
          {stops.map((s) => {
            const has = s.lat !== null;
            return (
              <li key={s.key}>
                <button
                  disabled={!has}
                  onClick={() => setSelected(s.key)}
                  className={`w-full text-left px-2 py-1.5 rounded-md text-xs ${
                    selected === s.key ? 'bg-blue-600/30' : has ? 'hover:bg-slate-800' : 'opacity-60 cursor-default'
                  }`}
                >
                  <span className="font-bold text-sky-400 mr-1">#{s.index}</span>
                  <span className="text-slate-300">
                    {fmtTs(s.from)}
                    {s.to !== s.from && ` → ${s.to.slice(0, 10) === s.from.slice(0, 10) ? fmtTs(s.to).slice(-5) : fmtTs(s.to)}`}
                  </span>
                  <span className="text-slate-500"> · {s.records} rec</span>
                  <p className="text-slate-400 truncate">
                    {has ? place(towersByCell.get(s.cell), s.cell) : `${s.cell} (not in tower master)`}
                  </p>
                </button>
              </li>
            );
          })}
          {stops.length === 0 && <p className="text-xs text-slate-500 p-2">No records with a cell ID.</p>}
        </ol>
      );
    }

    if (mode === 'last') {
      const recent = profile.events.slice(-15).reverse();
      return (
        <div className="space-y-1">
          <p className="text-[11px] uppercase tracking-wider text-slate-500 px-2">Latest records</p>
          {recent.map((e, i) => (
            <div key={i} className="px-2 py-1 text-xs border-b border-slate-800/60">
              <span className="text-slate-300">{fmtTs(e.ts)}</span>{' '}
              <span className="text-slate-500">
                {e.record_type} {e.activity} {e.other_party && `· ${e.other_party}`}
              </span>
              <p className="text-slate-400 truncate">
                {e.lat !== null ? place(towersByCell.get(e.cell), e.cell) : e.cell ? `${e.cell} (no location)` : 'no cell ID'}
              </p>
            </div>
          ))}
        </div>
      );
    }

    if (mode === 'companions') {
      return (
        <div className="space-y-2">
          <div className="flex items-center gap-2 px-2 text-xs text-slate-400">
            <span>Same tower within ±</span>
            <select
              value={windowMinutes}
              onChange={(e) => setWindowMinutes(Number(e.target.value))}
              className="bg-slate-950 border border-slate-700 rounded px-1 py-0.5 text-slate-200"
            >
              {[5, 15, 30, 60].map((m) => (
                <option key={m} value={m}>
                  {m} min
                </option>
              ))}
            </select>
          </div>
          {companionsLoading && (
            <p className="flex items-center gap-2 text-xs text-slate-400 px-2">
              <Loader2 className="w-3 h-3 animate-spin" /> Searching…
            </p>
          )}
          {!companionsLoading && companionList.length === 0 && (
            <p className="text-xs text-slate-500 px-2">No other number was seen on the same towers at the same time.</p>
          )}
          {companionList.map((c) => (
            <div
              key={c.number}
              onClick={() => setSelectedCompanion(c.number)}
              className={`px-2 py-1.5 rounded-md text-xs cursor-pointer ${
                selectedCompanion === c.number ? 'bg-pink-600/25' : 'hover:bg-slate-800'
              }`}
            >
              <div className="flex items-center justify-between">
                <span className={`font-bold ${highlightNumbers.includes(c.number) ? 'text-pink-300' : 'text-slate-200'}`}>
                  {c.number}
                </span>
                <button
                  onClick={(ev) => {
                    ev.stopPropagation();
                    locate(c.number, 'trail');
                  }}
                  className="text-[11px] text-sky-400 hover:underline"
                >
                  Show trail
                </button>
              </div>
              <p className="text-slate-400">
                {c.shared_towers} towers · {c.meetings} times · {c.operators.join(', ')}
              </p>
              <p className="text-slate-500">
                {fmtTs(c.first_seen)} → {fmtTs(c.last_seen)}
              </p>
            </div>
          ))}
        </div>
      );
    }

    // towers / night / day
    const key = mode === 'night' ? 'nights' : mode === 'day' ? 'days' : 'events';
    const rows = [...profile.towers]
      .filter((t) => (mode === 'night' ? t.night_events : mode === 'day' ? t.day_events : t.events) > 0)
      .sort((a, b) =>
        mode === 'night'
          ? b.nights - a.nights || b.night_events - a.night_events
          : mode === 'day'
            ? b.days - a.days || b.day_events - a.day_events
            : b.events - a.events
      );
    const unit = mode === 'night' ? 'nights' : mode === 'day' ? 'days' : 'records';
    return (
      <ol className="space-y-1">
        {rows.map((t, i) => (
          <li key={t.cell}>
            <button
              disabled={t.lat === null}
              onClick={() => setSelected(`tower-${t.cell}`)}
              className={`w-full text-left px-2 py-1.5 rounded-md text-xs ${
                selected === `tower-${t.cell}` ? 'bg-blue-600/30' : t.lat !== null ? 'hover:bg-slate-800' : 'opacity-60 cursor-default'
              }`}
            >
              <span className="font-bold text-slate-200">
                {i + 1}. {t[key]} {unit}
              </span>
              {mode !== 'towers' && (
                <span className="text-slate-500"> · {mode === 'night' ? t.night_events : t.day_events} records</span>
              )}
              <p className="text-slate-400 truncate">{t.lat !== null ? place(t) : `${t.cell} (not in tower master)`}</p>
            </button>
          </li>
        ))}
        {rows.length === 0 && (
          <p className="text-xs text-slate-500 p-2">
            No records in these hours{profile.time_from ? ' for the dates chosen' : ''}.
          </p>
        )}
      </ol>
    );
  };

  const s = profile?.summary;

  return (
    <div className="space-y-4">
      {/* Search */}
      <form
        onSubmit={(e) => {
          e.preventDefault();
          locate(number);
        }}
        className="flex flex-wrap items-end gap-3"
      >
        <label className="flex flex-col text-[11px] uppercase tracking-wider text-slate-500">
          Mobile number
          <input
            value={number}
            onChange={(e) => setNumber(e.target.value)}
            placeholder="e.g. 9876543210"
            className="mt-1 w-44 bg-slate-950 border border-slate-700 rounded-lg px-3 py-2 text-sm text-slate-100 normal-case tracking-normal focus:outline-none focus:border-blue-500"
          />
        </label>
        <label className="flex flex-col text-[11px] uppercase tracking-wider text-slate-500">
          From (optional)
          <input
            type="datetime-local"
            value={from}
            onChange={(e) => setFrom(e.target.value)}
            className="mt-1 bg-slate-950 border border-slate-700 rounded-lg px-3 py-2 text-sm text-slate-100 [color-scheme:dark]"
          />
        </label>
        <label className="flex flex-col text-[11px] uppercase tracking-wider text-slate-500">
          To (optional)
          <input
            type="datetime-local"
            value={to}
            onChange={(e) => setTo(e.target.value)}
            className="mt-1 bg-slate-950 border border-slate-700 rounded-lg px-3 py-2 text-sm text-slate-100 [color-scheme:dark]"
          />
        </label>
        <button
          type="submit"
          disabled={loading || !number.trim()}
          className="px-4 py-2 bg-blue-600 hover:bg-blue-500 disabled:bg-slate-800 text-sm font-semibold rounded-lg flex items-center gap-2"
        >
          {loading ? <Loader2 className="w-4 h-4 animate-spin" /> : <Search className="w-4 h-4" />}
          Locate
        </button>
        {(from || to) && (
          <button
            type="button"
            onClick={() => {
              setFrom('');
              setTo('');
            }}
            className="px-3 py-2 text-xs text-slate-400 hover:text-slate-200"
          >
            Clear dates
          </button>
        )}
        {sqlPoints.length > 0 && profile && (
          <div className="ml-auto flex rounded-lg border border-slate-700 overflow-hidden text-xs">
            <button
              type="button"
              onClick={() => setView('profile')}
              className={`px-3 py-2 ${view === 'profile' ? 'bg-slate-700 text-white' : 'text-slate-400'}`}
            >
              Number {profile.number}
            </button>
            <button
              type="button"
              onClick={() => setView('query')}
              className={`px-3 py-2 ${view === 'query' ? 'bg-slate-700 text-white' : 'text-slate-400'}`}
            >
              AI query result
            </button>
          </div>
        )}
      </form>

      {error && (
        <p className="flex items-center gap-2 text-sm text-red-400">
          <AlertCircle className="w-4 h-4" /> {error}
        </p>
      )}
      {note && view === 'profile' && (
        <p className="flex items-center gap-2 text-xs text-amber-300">
          <Info className="w-4 h-4" /> {note}
        </p>
      )}

      {/* Summary */}
      {s && view === 'profile' && (
        <div className="grid grid-cols-2 md:grid-cols-5 gap-2">
          <Card
            label={`Records of ${profile.number}`}
            value={`${s.events_located.toLocaleString()} / ${s.events.toLocaleString()} located`}
            sub={
              profile.time_from || profile.time_to
                ? `${fmtTs(profile.time_from)} → ${fmtTs(profile.time_to)}`
                : `${fmtTs(s.first_seen)} → ${fmtTs(s.last_seen)}`
            }
          />
          <Card label="Towers" value={s.towers} sub={s.operators.join(', ') || '—'} />
          <Card
            label="Last location"
            value={s.last_location ? place(s.last_location) : '—'}
            sub={s.last_location ? fmtTs(s.last_location.ts) : 'no located record'}
            tone="text-red-400"
          />
          <Card
            label="Likely night stay"
            value={s.night_stay ? place(s.night_stay) : '—'}
            sub={s.night_stay ? `${towersByCell.get(s.night_stay.cell)?.nights ?? 0} nights` : 'no night records'}
            tone="text-indigo-300"
          />
          <Card
            label="Likely day location"
            value={s.day_location ? place(s.day_location) : '—'}
            sub={s.day_location ? `${towersByCell.get(s.day_location.cell)?.days ?? 0} days` : 'no daytime records'}
            tone="text-amber-300"
          />
        </div>
      )}

      {/* Mode */}
      {profile && view === 'profile' && (
        <div className="flex flex-wrap gap-2">
          {MODES.map(({ id, label, icon: Icon }) => (
            <button
              key={id}
              onClick={() => {
                setMode(id);
                setSelected(null);
              }}
              className={`px-3 py-1.5 rounded-lg text-xs font-semibold flex items-center gap-1.5 ${
                mode === id ? 'bg-blue-600 text-white' : 'bg-slate-950 border border-slate-800 text-slate-400 hover:bg-slate-800'
              }`}
            >
              <Icon className="w-3.5 h-3.5" />
              {label}
            </button>
          ))}
        </div>
      )}

      {/* Map + list */}
      <div className="grid grid-cols-1 lg:grid-cols-3 gap-3">
        <div className="lg:col-span-2 h-[560px] border border-slate-800 rounded-lg">
          <LocationMap points={points} path={path} selectedKey={selected} fitKey={fitKey} onSelect={setSelected} />
        </div>
        <div className="h-[560px] overflow-y-auto bg-slate-950 border border-slate-800 rounded-lg p-2">
          {profile || view === 'query' ? (
            renderList()
          ) : (
            <div className="h-full flex flex-col items-center justify-center text-center text-slate-500 px-6">
              <MapPin className="w-10 h-10 mb-3 stroke-1" />
              <p className="text-sm font-medium">Enter a mobile number and click Locate</p>
              <p className="text-xs text-slate-600 mt-2">
                Or ask in the query bar, e.g. “where was 9876543210 on 07-07-2026”, “night stay of 9876543210”, “who
                travelled with 9876543210”.
              </p>
            </div>
          )}
        </div>
      </div>

      {/* Records the map cannot show */}
      {profile && view === 'profile' && s && s.towers_unlocated > 0 && (
        <p className="text-xs text-amber-300 flex items-start gap-2">
          <AlertCircle className="w-4 h-4 flex-shrink-0" />
          <span>
            {s.towers_unlocated} of {s.towers} cells are not in the tower master, so their records are not on the map:{' '}
            <span className="font-mono text-amber-200">{profile.unlocated_cells.slice(0, 8).join(', ')}</span>
            {profile.unlocated_cells.length > 8 && ' …'}. Import the operator's tower file for that circle in Cell Tower
            Master.
          </span>
        </p>
      )}
      {profile?.events_truncated && view === 'profile' && (
        <p className="text-xs text-amber-300">
          Only the first 5,000 records are on the trail. Narrow the dates to see the rest.
        </p>
      )}
    </div>
  );
};
