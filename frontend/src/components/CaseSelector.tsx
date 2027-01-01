import React, { useState } from 'react';
import { Check, ChevronDown, FolderPlus } from 'lucide-react';
import { addCase } from '../services/api';
import { CaseInfo } from '../types/forensic';
import { countsText, messageOf } from '../utils/format';
import { usePopover } from '../utils/usePopover';
import { BUTTON, BUTTON_QUIET, ErrorNote, Field, INPUT } from './ui';

interface Props {
  caseId: string;
  cases: CaseInfo[];
  /** Why the list could not be loaded. */
  error: string | null;
  onSelect: (caseId: string) => void;
  /** Load the list again. */
  onRefresh: () => Promise<void>;
}

/** The active case of the whole screen: switch to another one, or add a new one. */
export const CaseSelector: React.FC<Props> = ({ caseId, cases, error, onSelect, onRefresh }) => {
  const { open, setOpen, ref } = usePopover();
  const [search, setSearch] = useState('');
  const [adding, setAdding] = useState(false);
  const [newId, setNewId] = useState('');
  const [title, setTitle] = useState('');
  const [saving, setSaving] = useState(false);
  const [addError, setAddError] = useState<string | null>(null);

  const text = search.trim().toLowerCase();
  const found = cases.filter((c) => `${c.case_id} ${c.title ?? ''}`.toLowerCase().includes(text));

  const toggle = () => {
    if (!open) {
      setSearch('');
      setAdding(false);
      setAddError(null);
      onRefresh();
    }
    setOpen(!open);
  };

  const choose = (id: string) => {
    onSelect(id);
    setOpen(false);
  };

  const save = async (e: React.FormEvent) => {
    e.preventDefault();
    setSaving(true);
    setAddError(null);
    try {
      const added = await addCase(newId, title);
      await onRefresh();
      setNewId('');
      setTitle('');
      choose(added.case_id);
    } catch (err) {
      setAddError(messageOf(err));
    } finally {
      setSaving(false);
    }
  };

  return (
    <div ref={ref} className="relative">
      <button
        type="button"
        onClick={toggle}
        aria-haspopup="dialog"
        aria-expanded={open}
        className="flex items-center gap-2 bg-slate-950 border border-slate-800 hover:border-slate-600 px-3 py-2 rounded-lg"
      >
        <span className="text-xs text-slate-400 uppercase font-semibold">Active Case:</span>
        <span className="text-sm font-bold text-blue-400 max-w-56 truncate">{caseId || 'Choose a case'}</span>
        <ChevronDown className="w-4 h-4 text-slate-400" />
      </button>

      {open && (
        <div
          role="dialog"
          aria-label="Cases"
          className="absolute right-0 mt-1 w-96 z-[1050] bg-slate-900 border border-slate-700 rounded-lg shadow-2xl p-3 space-y-2"
        >
          {adding ? (
            <form onSubmit={save} className="space-y-3">
              <Field label="Case number">
                <input autoFocus maxLength={50} className={INPUT} value={newId} onChange={(e) => setNewId(e.target.value)} placeholder="e.g. CR-DELHI-2027-0001" />
              </Field>
              <Field label="Title (optional)">
                <input maxLength={255} className={INPUT} value={title} onChange={(e) => setTitle(e.target.value)} />
              </Field>
              <ErrorNote text={addError} />
              <div className="flex gap-2">
                <button type="submit" disabled={!newId.trim() || saving} className={BUTTON}>
                  {saving ? 'Adding…' : 'Add and open'}
                </button>
                <button type="button" onClick={() => setAdding(false)} className={BUTTON_QUIET}>
                  Back
                </button>
              </div>
            </form>
          ) : (
            <>
              <input
                autoFocus
                aria-label="Search cases"
                className={`${INPUT} w-full`}
                placeholder="Search case number or title"
                value={search}
                onChange={(e) => setSearch(e.target.value)}
              />
              <ErrorNote text={error} />
              <ul className="max-h-72 overflow-auto divide-y divide-slate-800">
                {found.map((c) => (
                  <li key={c.case_id}>
                    <button
                      type="button"
                      onClick={() => choose(c.case_id)}
                      aria-current={c.case_id === caseId}
                      className="w-full text-left px-2 py-2 rounded hover:bg-slate-800 flex items-start gap-2"
                    >
                      <Check className={`w-4 h-4 mt-0.5 flex-shrink-0 ${c.case_id === caseId ? 'text-blue-400' : 'invisible'}`} />
                      <span className="min-w-0">
                        <span className="block text-sm font-semibold break-words">{c.case_id}</span>
                        {c.title && <span className="block text-xs text-slate-300 break-words">{c.title}</span>}
                        <span className="block text-[11px] text-slate-500">{countsText(c.records) || 'No records yet'}</span>
                      </span>
                    </button>
                  </li>
                ))}
              </ul>
              {found.length === 0 && !error && <p className="text-xs text-slate-500 px-2 py-1">No case found.</p>}
              <button
                type="button"
                onClick={() => {
                  setNewId(search.trim());
                  setAdding(true);
                }}
                className={`${BUTTON_QUIET} w-full justify-center`}
              >
                <FolderPlus className="w-4 h-4" /> Add new case
              </button>
            </>
          )}
        </div>
      )}
    </div>
  );
};
