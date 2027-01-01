import React, { useState } from 'react';
import { ChevronDown } from 'lucide-react';
import { Suspect } from '../types/forensic';
import { countsText, fmtTs } from '../utils/format';
import { usePopover } from '../utils/usePopover';
import { Busy, ErrorNote, INPUT } from './ui';

interface Props {
  /** null while loading. */
  suspects: Suspect[] | null;
  error: string | null;
  chosen: string[];
  onChange: (numbers: string[]) => void;
}

/** Dropdown with a tick box for each suspect number of the case. */
export const SuspectPicker: React.FC<Props> = ({ suspects, error, chosen, onChange }) => {
  const { open, setOpen, ref } = usePopover();
  const [search, setSearch] = useState('');
  const all = suspects ?? [];
  const found = all.filter((s) => s.number.includes(search.trim()));
  const label =
    chosen.length === 0
      ? `Choose (${suspects ? all.length : '…'} in this case)`
      : chosen.length <= 2
        ? chosen.join(', ')
        : `${chosen.length} numbers chosen`;

  return (
    <div ref={ref} className="relative flex flex-col gap-1">
      <span className="text-[11px] font-semibold text-slate-400">Suspect numbers</span>
      <button
        type="button"
        onClick={() => setOpen(!open)}
        aria-haspopup="dialog"
        aria-expanded={open}
        aria-label={`Suspect numbers: ${label}`}
        className={`${INPUT} w-72 flex items-center justify-between gap-2 text-left`}
      >
        <span className={`truncate ${chosen.length ? 'font-mono' : 'text-slate-400'}`}>{label}</span>
        <ChevronDown className="w-4 h-4 flex-shrink-0 text-slate-400" />
      </button>

      {open && (
        <div
          role="dialog"
          aria-label="Suspect numbers"
          className="absolute top-full left-0 mt-1 w-96 z-[1050] bg-slate-900 border border-slate-700 rounded-lg shadow-2xl p-3 space-y-2"
        >
          <ErrorNote text={error} />
          {!suspects && !error && <Busy text="Loading the numbers…" />}
          {suspects && all.length === 0 && (
            <p className="text-xs text-slate-400">
              This case has no suspect numbers yet. They come from CDR, IPDR and GPRS files uploaded as “Suspect
              Mobile”. You can still type any number.
            </p>
          )}
          {all.length > 0 && (
            <>
              <input
                autoFocus
                aria-label="Search suspect numbers"
                className={`${INPUT} w-full`}
                placeholder="Search"
                value={search}
                onChange={(e) => setSearch(e.target.value)}
              />
              <div className="flex gap-4 text-xs">
                <button
                  type="button"
                  className="text-sky-400 hover:underline"
                  onClick={() => onChange([...new Set([...chosen, ...found.map((s) => s.number)])])}
                >
                  Select all
                </button>
                <button type="button" className="text-slate-400 hover:underline" onClick={() => onChange([])}>
                  Clear
                </button>
              </div>
              <ul className="max-h-72 overflow-auto">
                {found.map((s) => (
                  <li key={s.number}>
                    <label className="flex items-start gap-2 px-2 py-1.5 rounded hover:bg-slate-800 cursor-pointer">
                      <input
                        type="checkbox"
                        className="mt-1"
                        checked={chosen.includes(s.number)}
                        onChange={(e) =>
                          onChange(e.target.checked ? [...chosen, s.number] : chosen.filter((x) => x !== s.number))
                        }
                      />
                      <span>
                        <span className="block text-sm font-mono">{s.number}</span>
                        <span className="block text-[11px] text-slate-400">{countsText(s.records)}</span>
                        <span className="block text-[11px] text-slate-500">
                          {fmtTs(s.first_seen)} – {fmtTs(s.last_seen)}
                        </span>
                      </span>
                    </label>
                  </li>
                ))}
              </ul>
              {found.length === 0 && <p className="text-xs text-slate-500">No suspect number matches.</p>}
            </>
          )}
        </div>
      )}
    </div>
  );
};
