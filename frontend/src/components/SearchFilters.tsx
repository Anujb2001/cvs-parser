import React, { useEffect, useState } from 'react';
import { getFilterOptions } from '../services/api';
import { AppCategory, FileCategory, FilterOptions, SearchFilter, SourceType } from '../types/forensic';
import { Field, INPUT } from './ui';

export const EMPTY_FILTER: SearchFilter = {
  time_from: '',
  time_to: '',
  record_types: [],
  source_types: [],
  operators: [],
  apps: [],
  category: null,
  dest_ports: [],
  hide_service_numbers: true,
};

interface Props {
  caseId: string;
  refreshKey: number;
  value: SearchFilter;
  onChange: (value: SearchFilter) => void;
}

const TYPES: [FileCategory, string][] = [
  ['CDR', 'CDR'],
  ['IPDR', 'IPDR'],
  ['GPRS', 'GPRS'],
];
const SOURCES: [SourceType, string][] = [
  ['MOBILE', 'Suspect mobile'],
  ['DUMP', 'Tower dump'],
  ['APPDUMP', 'App dump'],
];

function Ticks<T extends string>({
  title,
  options,
  chosen,
  onChange,
}: {
  title: string;
  options: [T, string][];
  chosen: T[];
  onChange: (chosen: T[]) => void;
}) {
  return (
    <fieldset>
      <legend className="text-[11px] font-semibold text-slate-400 mb-1">{title}</legend>
      <div className="flex flex-wrap gap-x-3 gap-y-1">
        {options.map(([value, label]) => (
          <label key={value} className="flex items-center gap-1.5 text-xs text-slate-300 cursor-pointer">
            <input
              type="checkbox"
              checked={chosen.includes(value)}
              onChange={(e) => onChange(e.target.checked ? [...chosen, value] : chosen.filter((c) => c !== value))}
            />
            {label}
          </label>
        ))}
        {options.length === 0 && <span className="text-xs text-slate-600">none in this case</span>}
      </div>
    </fieldset>
  );
}

/** '443, 3478' -> [443, 3478]; anything that is not a port is left out. */
const parsePorts = (text: string) => [
  ...new Set(text.split(/[\s,;]+/).filter((p) => /^\d{1,5}$/.test(p)).map(Number).filter((p) => p > 0 && p < 65536)),
];

/** The tick boxes shared by the searches. Nothing ticked in a group = no filter. */
export const SearchFilters: React.FC<Props> = ({ caseId, refreshKey, value, onChange }) => {
  const [options, setOptions] = useState<FilterOptions | null>(null);
  const [ports, setPorts] = useState(value.dest_ports.join(', '));
  const set = (change: Partial<SearchFilter>) => onChange({ ...value, ...change });

  useEffect(() => {
    let current = true;
    setOptions(null);
    if (caseId) {
      getFilterOptions(caseId)
        .then((o) => current && setOptions(o))
        .catch(() => undefined); // the search itself reports a server problem
    }
    return () => {
      current = false;
    };
  }, [caseId, refreshKey]);

  const pairs = (names: string[], chosen: string[]): [string, string][] =>
    [...new Set([...names, ...chosen])].map((x) => [x, x]);

  return (
    <div className="grid md:grid-cols-2 lg:grid-cols-4 gap-4 bg-slate-950/60 border border-slate-800 rounded-lg p-3">
      <div className="space-y-2">
        <Field label="From">
          <input type="datetime-local" className={INPUT} value={value.time_from} onChange={(e) => set({ time_from: e.target.value })} />
        </Field>
        <Field label="To">
          <input type="datetime-local" className={INPUT} value={value.time_to} onChange={(e) => set({ time_to: e.target.value })} />
        </Field>
      </div>
      <div className="space-y-3">
        <Ticks title="Record type" options={TYPES} chosen={value.record_types} onChange={(record_types) => set({ record_types })} />
        <Ticks title="Data source" options={SOURCES} chosen={value.source_types} onChange={(source_types) => set({ source_types })} />
        <Ticks
          title="Operator"
          options={pairs(options?.operators ?? [], value.operators)}
          chosen={value.operators}
          onChange={(operators) => set({ operators })}
        />
      </div>
      <div className="space-y-3">
        <Ticks
          title="App (IPDR, after analysis)"
          options={pairs(options?.apps ?? [], value.apps)}
          chosen={value.apps}
          onChange={(apps) => set({ apps })}
        />
        {options && options.analysis.ipdr_records > 0 && !options.analysis.analysed && (
          <p className="text-[11px] text-amber-400">Run Analyse IPDR on the IPDR Apps tab to fill the app list.</p>
        )}
      </div>
      <div className="space-y-2">
        <Field label="App activity">
          <select
            className={INPUT}
            value={value.category ?? ''}
            onChange={(e) => set({ category: (e.target.value || null) as AppCategory | null })}
          >
            <option value="">Any</option>
            <option value="CALL">Calls only</option>
            <option value="MESSAGING">Messaging only</option>
          </select>
        </Field>
        <Field label="Destination ports">
          <input
            className={INPUT}
            placeholder="e.g. 3478, 5222"
            value={ports}
            onChange={(e) => {
              setPorts(e.target.value);
              set({ dest_ports: parsePorts(e.target.value) });
            }}
          />
        </Field>
        <label className="flex items-center gap-1.5 text-xs text-slate-300 cursor-pointer">
          <input
            type="checkbox"
            checked={value.hide_service_numbers}
            onChange={(e) => set({ hide_service_numbers: e.target.checked })}
          />
          Hide service and company numbers
        </label>
      </div>
    </div>
  );
};
