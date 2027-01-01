import React, { useEffect, useState } from 'react';
import { Download, Search } from 'lucide-react';
import { getCommonPlaces, getIdentityProfile, getSharedGroups, getSuspects, getTowerMatrix } from '../services/api';
import { CommonPlaces, IdentityProfile, SharedGroup, Suspect, TowerMatrix } from '../types/forensic';
import { downloadCsv, fmtTs, n } from '../utils/format';
import { useLoad } from '../utils/useLoad';
import { DataGrid } from './DataGrid';
import { SuspectPicker } from './SuspectPicker';
import { Busy, BUTTON, BUTTON_QUIET, ErrorNote, Field, INPUT, SimpleTable, Td } from './ui';

interface Props {
  caseId: string;
  refreshKey: number;
  /** A number opened from another tab; nonce changes on every click. */
  target: { value: string; nonce: number } | null;
}

type View = 'profile' | 'imeis' | 'numbers' | 'common' | 'matrix';

const VIEWS: [View, string][] = [
  ['profile', 'Records of a number or IMEI'],
  ['imeis', 'Phones with several SIMs'],
  ['numbers', 'SIMs in several phones'],
  ['common', 'Same place, same time'],
  ['matrix', 'Numbers on several towers'],
];

const span = (x: { first_seen: string; last_seen: string }) => `${fmtTs(x.first_seen)} – ${fmtTs(x.last_seen)}`;
const words = (text: string) => [...new Set(text.split(/[\s,;]+/).filter(Boolean))];

const Link: React.FC<{ value: string; open: (v: string) => void }> = ({ value, open }) => (
  <button type="button" onClick={() => open(value)} className="font-mono text-sky-400 hover:underline">
    {value}
  </button>
);

const Profile: React.FC<{ p: IdentityProfile; open: (v: string) => void }> = ({ p, open }) => {
  const several = p.targets.length > 1;
  const onlyImei = p.targets.every((t) => t.kind === 'IMEI');
  const onlyNumbers = p.targets.every((t) => t.kind === 'NUMBER');
  const without = p.targets.filter((t) => !p.by_type.some((x) => x.target === t.value));
  // With several numbers, each row says whose it is
  const head = (...columns: string[]) => (several ? [onlyNumbers ? 'Number' : onlyImei ? 'IMEI' : 'Number / IMEI', ...columns] : columns);
  const whose = (value: string) =>
    several && (
      <Td>
        <Link value={value} open={open} />
      </Td>
    );
  return (
    <div className="space-y-3">
      <h3 className="text-sm font-bold">
        {several ? `${p.targets.length} chosen: ` : onlyImei ? 'IMEI ' : 'Number '}
        <span className="font-mono text-blue-400">{p.targets.map((t) => t.value).join(', ')}</span>
      </h3>
      {without.length > 0 && (
        <p className="text-xs text-amber-400">No records in this case: {without.map((t) => t.value).join(', ')}</p>
      )}
      <div className="grid lg:grid-cols-2 gap-3">
        <SimpleTable
          maxHeight="max-h-60"
          head={head(onlyImei ? 'SIMs used in this phone' : onlyNumbers ? 'Phones (IMEI) of this SIM' : 'Used with phone / SIM', 'Records', 'First – last seen')}
        >
          {p.linked.map((x) => (
            <tr key={`${x.target}:${x.value}`}>
              {whose(x.target)}
              <Td>
                <Link value={x.value} open={open} />
              </Td>
              <Td className="font-mono">{n(x.records)}</Td>
              <Td className="text-slate-400">{span(x)}</Td>
            </tr>
          ))}
        </SimpleTable>
        <SimpleTable maxHeight="max-h-60" head={head('Record type', 'Source', 'Records', 'First – last seen')}>
          {p.by_type.map((x) => (
            <tr key={`${x.target}:${x.record_type}:${x.source_type}`}>
              {whose(x.target)}
              <Td>{x.record_type}</Td>
              <Td>{x.source_type}</Td>
              <Td className="font-mono">{n(x.records)}</Td>
              <Td className="text-slate-400">{span(x)}</Td>
            </tr>
          ))}
        </SimpleTable>
        <SimpleTable maxHeight="max-h-60" head={head('Cell ID', 'Location', 'Records', 'First – last seen')}>
          {p.cells.map((x) => (
            <tr key={`${x.target}:${x.cell}`}>
              {whose(x.target)}
              <Td className="font-mono">{x.cell}</Td>
              <Td className="text-slate-400">{x.lat === null || x.lon === null ? 'not known' : `${x.lat.toFixed(5)}, ${x.lon.toFixed(5)}`}</Td>
              <Td className="font-mono">{n(x.records)}</Td>
              <Td className="text-slate-400">{span(x)}</Td>
            </tr>
          ))}
        </SimpleTable>
        <SimpleTable maxHeight="max-h-60" head={head('App', 'Activity', 'Records', 'First – last seen')} empty="No app recognised (IPDR, after analysis).">
          {p.apps.map((x) => (
            <tr key={`${x.target}:${x.app}:${x.category}`}>
              {whose(x.target)}
              <Td>{x.app}</Td>
              <Td>{x.category === 'CALL' ? 'Call' : 'Messaging'}</Td>
              <Td className="font-mono">{n(x.records)}</Td>
              <Td className="text-slate-400">{span(x)}</Td>
            </tr>
          ))}
        </SimpleTable>
      </div>
      <DataGrid result={p.events} />
    </div>
  );
};

const Shared: React.FC<{
  by: 'imeis' | 'numbers';
  result: { groups: SharedGroup[]; truncated: boolean };
  caseId: string;
  open: (v: string) => void;
}> = ({ by, result, caseId, open }) => {
  const [group, member] = by === 'imeis' ? ['IMEI', 'SIM'] : ['Number', 'IMEI'];
  return (
    <div className="space-y-2">
      <div className="flex items-center justify-between text-xs text-slate-400">
        <p>
          {by === 'imeis'
            ? 'The same phone with more than one SIM: possibly one person who changes numbers. '
            : 'The same SIM in more than one phone. '}
          IMEIs are compared on the first 14 digits, because operators write the last ones differently.
        </p>
        <button
          type="button"
          className={BUTTON_QUIET}
          onClick={() =>
            downloadCsv(
              `shared_${by}_${caseId}.csv`,
              [group.toLowerCase(), member.toLowerCase(), 'records', 'first_seen', 'last_seen', 'operators', 'record_types', 'sources'],
              result.groups.flatMap((g) =>
                g.list.map((m) => [g.value, m.value, m.records, m.first_seen, m.last_seen, m.operators.join(' '), m.record_types.join(' '), m.source_types.join(' ')])
              )
            )
          }
        >
          <Download className="w-3.5 h-3.5" /> CSV
        </button>
      </div>
      <SimpleTable maxHeight="max-h-[34rem]" head={[group, `${member}s`, 'Records', 'First – last seen', 'Operator / type']} empty="None in this case.">
        {result.groups.flatMap((g) =>
          g.list.map((m, i) => (
            <tr key={`${g.value}:${m.value}`} className={i === 0 ? '!border-t-2 border-slate-700' : ''}>
              <Td>
                {i === 0 && (
                  <>
                    <Link value={g.value} open={open} /> <span className="text-amber-400">× {g.members}</span>
                  </>
                )}
              </Td>
              <Td>
                <Link value={m.value} open={open} />
              </Td>
              <Td className="font-mono">{n(m.records)}</Td>
              <Td className="text-slate-400">{span(m)}</Td>
              <Td className="text-slate-400">
                {m.operators.join(', ')} · {m.record_types.join(', ')}
              </Td>
            </tr>
          ))
        )}
      </SimpleTable>
      {result.truncated && <p className="text-xs text-amber-400">Only the largest groups are shown.</p>}
    </div>
  );
};

/** Who is who: numbers and phones that belong together, and who was where with whom. */
export const IdentityPanel: React.FC<Props> = ({ caseId, refreshKey, target }) => {
  const [view, setView] = useState<View>('profile');
  // Ticked suspects and typed numbers, used by both searches by number
  const [chosen, setChosen] = useState<string[]>([]);
  const [typed, setTyped] = useState('');
  const [windowMin, setWindowMin] = useState(15);
  const [cells, setCells] = useState('');
  const [from, setFrom] = useState('');
  const [to, setTo] = useState('');
  const [minTowers, setMinTowers] = useState('');
  const [inputError, setInputError] = useState<string | null>(null);
  const profile = useLoad<IdentityProfile>(caseId);
  const shared = useLoad<{ by: 'imeis' | 'numbers'; groups: SharedGroup[]; truncated: boolean }>(caseId);
  const common = useLoad<CommonPlaces>(caseId);
  const matrix = useLoad<TowerMatrix>(caseId);

  const suspects = useLoad<Suspect[]>(caseId);
  const values = [...new Set([...chosen, ...words(typed)])];

  const loadSuspects = suspects.run;
  useEffect(() => {
    setChosen([]);
    setTyped('');
    setCells('');
    setInputError(null);
  }, [caseId]);
  useEffect(() => {
    if (caseId) loadSuspects(() => getSuspects(caseId));
  }, [caseId, refreshKey, loadSuspects]);

  const show = (list: string[]) => {
    setInputError(null);
    if (list.length && caseId) profile.run(() => getIdentityProfile(caseId, list));
  };

  const open = (v: string) => {
    const known = suspects.data?.some((s) => s.number === v);
    setChosen(known ? [v] : []);
    setTyped(known ? '' : v);
    setView('profile');
    show([v]);
  };

  useEffect(() => {
    if (target) open(target.value);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [target]);

  const runShared = shared.run;
  useEffect(() => {
    if ((view === 'imeis' || view === 'numbers') && caseId) {
      runShared(async () => ({ by: view, ...(await getSharedGroups(caseId, view)) }));
    }
  }, [view, caseId, refreshKey, runShared]);

  const searchCommon = (e: React.FormEvent) => {
    e.preventDefault();
    const problem = values.length < 2 ? 'Choose or enter at least two numbers.' : values.length > 20 ? 'At most 20 numbers at once.' : null;
    setInputError(problem);
    if (!problem) common.run(() => getCommonPlaces(caseId, values, windowMin));
  };

  const searchMatrix = (e: React.FormEvent) => {
    e.preventDefault();
    const list = words(cells);
    const problem = list.length < 2 ? 'Enter at least two cell IDs.' : !from || !to ? 'Enter both times.' : from > to ? 'The start time is after the end time.' : null;
    setInputError(problem);
    if (problem) return;
    const min = Math.min(Number(minTowers) || list.length, list.length);
    matrix.run(() => getTowerMatrix(caseId, list, from, to, min));
  };

  const numberFields = (label: string) => (
    <>
      <SuspectPicker suspects={suspects.data} error={suspects.error} chosen={chosen} onChange={setChosen} />
      <Field label={label}>
        <input
          className={`${INPUT} w-72`}
          placeholder="Separate with space or comma"
          value={typed}
          onChange={(e) => setTyped(e.target.value)}
        />
      </Field>
    </>
  );

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap gap-2">
        {VIEWS.map(([id, label]) => (
          <button
            key={id}
            type="button"
            onClick={() => {
              setInputError(null);
              setView(id);
            }}
            className={`px-3 py-1.5 rounded-lg text-xs font-semibold ${
              view === id ? 'bg-blue-600 text-white' : 'bg-slate-950 border border-slate-800 text-slate-400 hover:bg-slate-800'
            }`}
          >
            {label}
          </button>
        ))}
      </div>
      <ErrorNote text={inputError} />

      {view === 'profile' && (
        <>
          <form
            onSubmit={(e) => {
              e.preventDefault();
              show(values);
            }}
            className="flex flex-wrap items-end gap-3"
          >
            {numberFields('Other number or IMEI (optional)')}
            <button type="submit" disabled={!values.length || !caseId} className={BUTTON}>
              <Search className="w-4 h-4" /> Show all records
            </button>
          </form>
          {profile.loading && <Busy />}
          <ErrorNote text={profile.error} />
          {profile.data && <Profile p={profile.data} open={open} />}
        </>
      )}

      {(view === 'imeis' || view === 'numbers') && (
        <>
          {shared.loading && <Busy />}
          <ErrorNote text={shared.error} />
          {shared.data?.by === view && <Shared by={view} result={shared.data} caseId={caseId} open={open} />}
        </>
      )}

      {view === 'common' && (
        <>
          <form onSubmit={searchCommon} className="flex flex-wrap items-end gap-3">
            {numberFields('Other numbers (optional, 2 to 20 in all)')}
            <Field label="Same time means within">
              <select className={INPUT} value={windowMin} onChange={(e) => setWindowMin(Number(e.target.value))}>
                {[5, 15, 30, 60, 120].map((m) => (
                  <option key={m} value={m}>
                    {m} minutes
                  </option>
                ))}
              </select>
            </Field>
            <button type="submit" disabled={!caseId} className={BUTTON}>
              <Search className="w-4 h-4" /> Search
            </button>
          </form>
          {common.loading && <Busy />}
          <ErrorNote text={common.error} />
          {common.data && (
            <div className="space-y-3">
              <h3 className="text-sm font-bold">On the same cell within {common.data.window_minutes} minutes</h3>
              <SimpleTable head={['Numbers', 'Day', 'Time', 'Closest', 'Times', 'Cell / address']} empty="These numbers were never on the same cell at the same time.">
                {common.data.meetings.map((m, i) => (
                  <tr key={i}>
                    <Td>
                      <Link value={m.number_a} open={open} /> and <Link value={m.number_b} open={open} />
                    </Td>
                    <Td className="whitespace-nowrap">{fmtTs(`${m.day} 00:00`).slice(0, 10)}</Td>
                    <Td className="whitespace-nowrap">
                      {fmtTs(m.first_time).slice(-5)} – {fmtTs(m.last_time).slice(-5)}
                    </Td>
                    <Td>{m.closest_seconds < 60 ? `${m.closest_seconds} s` : `${Math.round(m.closest_seconds / 60)} min`}</Td>
                    <Td className="font-mono">{n(m.times)}</Td>
                    <Td className="text-slate-400">
                      <span className="font-mono">{m.cell}</span> {m.address}
                    </Td>
                  </tr>
                ))}
              </SimpleTable>
              <h3 className="text-sm font-bold">Used the same cell, at any time</h3>
              <SimpleTable head={['Cell / address', 'Numbers', 'Records', 'First – last seen']}>
                {common.data.places.map((p) => (
                  <tr key={p.cell}>
                    <Td className="text-slate-400">
                      <span className="font-mono">{p.cell}</span> {p.address}
                    </Td>
                    <Td className="font-mono">{p.numbers.join(', ')}</Td>
                    <Td className="font-mono">{n(p.records)}</Td>
                    <Td className="text-slate-400">{span(p)}</Td>
                  </tr>
                ))}
              </SimpleTable>
            </div>
          )}
        </>
      )}

      {view === 'matrix' && (
        <>
          <p className="text-xs text-slate-400">Searches the tower dumps of this case.</p>
          <form onSubmit={searchMatrix} className="flex flex-wrap items-end gap-3">
            <Field label="Cell IDs (separated by space or comma)">
              <textarea rows={2} className={`${INPUT} w-96 max-w-full`} value={cells} onChange={(e) => setCells(e.target.value)} />
            </Field>
            <Field label="From">
              <input type="datetime-local" className={INPUT} value={from} onChange={(e) => setFrom(e.target.value)} />
            </Field>
            <Field label="To">
              <input type="datetime-local" className={INPUT} value={to} onChange={(e) => setTo(e.target.value)} />
            </Field>
            <Field label="On at least (empty = all)">
              <input type="number" min={1} className={`${INPUT} w-24`} value={minTowers} onChange={(e) => setMinTowers(e.target.value)} />
            </Field>
            <button type="submit" disabled={!caseId} className={BUTTON}>
              <Search className="w-4 h-4" /> Search
            </button>
          </form>
          {matrix.loading && <Busy />}
          <ErrorNote text={matrix.error} />
          {matrix.data && (
            <SimpleTable head={['Number', 'Towers', 'Records', 'First – last seen', 'Cells']} empty="No number was on that many of these towers.">
              {matrix.data.data.map((m) => (
                <tr key={m.msisdn}>
                  <Td>
                    <Link value={m.msisdn} open={open} />
                  </Td>
                  <Td>
                    {m.towers_matched} of {matrix.data!.towers_searched}
                  </Td>
                  <Td className="font-mono">{n(m.records)}</Td>
                  <Td className="text-slate-400">{span(m)}</Td>
                  <Td className="font-mono text-slate-400">{m.towers.join(', ')}</Td>
                </tr>
              ))}
            </SimpleTable>
          )}
        </>
      )}
    </div>
  );
};
