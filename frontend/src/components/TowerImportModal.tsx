import React, { useCallback, useEffect, useState } from 'react';
import { RadioTower, FileSpreadsheet, CheckCircle2, AlertCircle, Loader2, X, Search, Upload, MapPin } from 'lucide-react';
import { getTowerSummary, importTowerFiles, lookupTower } from '../services/api';
import { TowerImportFileResult, TowerImportResponse, TowerRecord, TowerSummary } from '../types/forensic';

type FileState =
  | { state: 'uploading' }
  | { state: 'done'; result: TowerImportFileResult; located: TowerImportResponse['records_located'] }
  | { state: 'error'; error: string };

const ACCEPTED_EXTENSIONS = /\.(xlsx|xls|csv)$/i;
const fileKey = (f: File) => `${f.name}:${f.size}:${f.lastModified}`;
const fmt = (n: number | undefined) => (n ?? 0).toLocaleString();

const Stat: React.FC<{ label: string; value: number | undefined; tone?: 'good' | 'warn' | 'plain' }> = ({
  label,
  value,
  tone = 'plain',
}) => (
  <div className="bg-slate-950 border border-slate-800 rounded-lg px-3 py-2">
    <p className="text-[11px] uppercase tracking-wider text-slate-500">{label}</p>
    <p
      className={`text-base font-bold ${
        tone === 'good' ? 'text-emerald-400' : tone === 'warn' && value ? 'text-amber-400' : 'text-slate-100'
      }`}
    >
      {fmt(value)}
    </p>
  </div>
);

const ImportResult: React.FC<{ result: TowerImportFileResult; located: TowerImportResponse['records_located'] }> = ({
  result,
  located,
}) => {
  const rejectedTotal = Object.values(result.rejected ?? {}).reduce((a, b) => a + b, 0);
  const locatedTotal = (located.cdr ?? 0) + (located.ipdr ?? 0) + (located.gprs ?? 0);
  return (
    <div className="mt-2 space-y-2">
      <p className="text-xs text-slate-400">
        {result.operators?.join(', ')} · {result.circles?.join(', ') || 'no circle'} · {fmt(result.rows_read)} rows read
      </p>
      <div className="grid grid-cols-3 sm:grid-cols-6 gap-2">
        <Stat label="Towers" value={result.towers} />
        <Stat label="New" value={result.added} tone="good" />
        <Stat label="Updated" value={result.updated} />
        <Stat label="Moved" value={result.relocated} tone="warn" />
        <Stat label="Status changed" value={result.status_changed} tone="warn" />
        <Stat label="Rejected" value={rejectedTotal} tone="warn" />
      </div>
      <ul className="text-xs text-slate-400 space-y-0.5 list-disc pl-4">
        {(result.recovered ?? 0) > 0 && (
          <li>{fmt(result.recovered)} damaged rows repaired (split or merged records, swapped or broken lat/long).</li>
        )}
        {(result.kept_not_in_file ?? 0) > 0 && (
          <li>
            {fmt(result.kept_not_in_file)} known towers of this operator/circle are not in this file. They are kept, so older
            records still find their location.
          </li>
        )}
        {rejectedTotal > 0 && (
          <li className="text-amber-300/90">
            Rejected:{' '}
            {Object.entries(result.rejected ?? {})
              .map(([reason, n]) => `${fmt(n)} ${reason}`)
              .join('; ')}
            {result.rejected_examples?.length ? ` (e.g. ${result.rejected_examples.slice(0, 3).map((e) => e.split(': ')[1]).join(', ')})` : ''}
          </li>
        )}
        <li className="text-emerald-300/90">
          {locatedTotal > 0
            ? `Location being added to ${fmt(located.cdr)} CDR, ${fmt(located.ipdr)} IPDR and ${fmt(located.gprs)} GPRS records.`
            : 'No stored CDR/IPDR/GPRS records needed a location from these towers.'}
        </li>
      </ul>
    </div>
  );
};

export const TowerImportModal: React.FC = () => {
  const [selectedFiles, setSelectedFiles] = useState<File[]>([]);
  const [fileStatus, setFileStatus] = useState<Record<string, FileState>>({});
  const [uploading, setUploading] = useState(false);
  const [dragActive, setDragActive] = useState(false);
  const [message, setMessage] = useState<{ type: 'success' | 'error'; text: string } | null>(null);

  const [summary, setSummary] = useState<TowerSummary | null>(null);
  const [summaryError, setSummaryError] = useState<string | null>(null);

  const [cellQuery, setCellQuery] = useState('');
  const [lookupResult, setLookupResult] = useState<TowerRecord | null | undefined>(undefined);
  const [lookupError, setLookupError] = useState<string | null>(null);
  const [lookingUp, setLookingUp] = useState(false);

  const refreshSummary = useCallback(async () => {
    try {
      setSummary(await getTowerSummary());
      setSummaryError(null);
    } catch (err: any) {
      setSummaryError(err.message || 'Could not load tower summary');
    }
  }, []);

  useEffect(() => {
    refreshSummary();
  }, [refreshSummary]);

  const addFiles = (incoming: FileList | null) => {
    if (!incoming || incoming.length === 0) return;
    const accepted = Array.from(incoming).filter((f) => ACCEPTED_EXTENSIONS.test(f.name));
    setSelectedFiles((prev) => {
      const seen = new Set(prev.map(fileKey));
      return [...prev, ...accepted.filter((f) => !seen.has(fileKey(f)))];
    });
    setMessage(
      accepted.length < incoming.length
        ? { type: 'error', text: 'Some files were skipped: only .xlsx, .xls and .csv are supported.' }
        : null
    );
  };

  const removeFile = (key: string) => {
    setSelectedFiles((prev) => prev.filter((f) => fileKey(f) !== key));
    setFileStatus((prev) => {
      const next = { ...prev };
      delete next[key];
      return next;
    });
  };

  const handleImport = async () => {
    const pending = selectedFiles.filter((f) => fileStatus[fileKey(f)]?.state !== 'done');
    if (pending.length === 0) return;
    setUploading(true);
    setMessage(null);

    // One request per file: a state file takes a while, and each gets its own result.
    let ok = 0;
    for (const file of pending) {
      const key = fileKey(file);
      setFileStatus((prev) => ({ ...prev, [key]: { state: 'uploading' } }));
      try {
        const res = await importTowerFiles([file]);
        const result = res.files[0];
        if (result.status === 'SUCCESS') {
          ok += 1;
          setFileStatus((prev) => ({ ...prev, [key]: { state: 'done', result, located: res.records_located } }));
          if (res.location_error) {
            setMessage({ type: 'error', text: `Towers saved, but updating record locations failed: ${res.location_error}` });
          }
        } else {
          setFileStatus((prev) => ({ ...prev, [key]: { state: 'error', error: result.error || 'Import failed' } }));
        }
      } catch (err: any) {
        setFileStatus((prev) => ({ ...prev, [key]: { state: 'error', error: err.message || 'Import failed' } }));
      }
    }

    setUploading(false);
    await refreshSummary();
    setMessage((prev) =>
      prev ??
      (ok === pending.length
        ? { type: 'success', text: `Imported ${ok} tower file(s).` }
        : { type: 'error', text: `${pending.length - ok} of ${pending.length} file(s) failed.` })
    );
  };

  const handleLookup = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!cellQuery.trim()) return;
    setLookingUp(true);
    setLookupError(null);
    try {
      setLookupResult(await lookupTower(cellQuery));
    } catch (err: any) {
      setLookupError(err.message || 'Lookup failed');
      setLookupResult(undefined);
    } finally {
      setLookingUp(false);
    }
  };

  const pendingCount = selectedFiles.filter((f) => fileStatus[fileKey(f)]?.state !== 'done').length;

  return (
    <div className="bg-slate-900 border border-slate-800 rounded-xl p-6 shadow-2xl text-slate-100 w-[min(56rem,calc(100vw-2rem))] max-h-[calc(100vh-4rem)] overflow-y-auto">
      <div className="flex items-center space-x-3 mb-5 border-b border-slate-800 pb-4">
        <RadioTower className="w-6 h-6 text-amber-400" />
        <div>
          <h2 className="text-lg font-bold">Cell Tower Master</h2>
          <p className="text-xs text-slate-400">
            Cell ID (CGI) → latitude / longitude for every provider and state. Shared by all cases.
          </p>
        </div>
      </div>

      {/* Import */}
      <section className="space-y-3">
        <p className="text-xs text-slate-400">
          Upload each state's monthly tower file (.xlsx, .xls or .csv). New towers are added and existing ones updated
          (location, status, site details); towers missing from a newer file are kept. Afterwards, CDR, IPDR and GPRS
          records without a location get the latitude/longitude of their cell.
        </p>
        <div
          onDragOver={(e) => {
            e.preventDefault();
            setDragActive(true);
          }}
          onDragLeave={() => setDragActive(false)}
          onDrop={(e) => {
            e.preventDefault();
            setDragActive(false);
            if (!uploading) addFiles(e.dataTransfer.files);
          }}
          className={`border-2 border-dashed rounded-xl p-5 text-center bg-slate-950 transition-colors ${
            dragActive ? 'border-amber-500' : 'border-slate-700 hover:border-amber-500'
          }`}
        >
          <input
            type="file"
            id="tower-file-input"
            accept=".xlsx,.xls,.csv"
            multiple
            disabled={uploading}
            onChange={(e) => {
              addFiles(e.target.files);
              e.target.value = '';
            }}
            className="hidden"
          />
          <label htmlFor="tower-file-input" className="cursor-pointer flex flex-col items-center space-y-1.5">
            <FileSpreadsheet className="w-9 h-9 text-slate-500" />
            <span className="text-sm text-slate-300 font-medium">
              {selectedFiles.length > 0
                ? `${selectedFiles.length} file(s) selected — click to add more`
                : 'Click to browse or drop tower files here'}
            </span>
            <span className="text-xs text-slate-500">e.g. "Delhi Tower Cell ID info.xlsx" — one file per state and provider</span>
          </label>
        </div>

        {selectedFiles.length > 0 && (
          <ul className="divide-y divide-slate-800 border border-slate-800 rounded-lg">
            {selectedFiles.map((f) => {
              const key = fileKey(f);
              const st = fileStatus[key];
              return (
                <li key={key} className="px-3 py-2 text-sm">
                  <div className="flex items-center justify-between">
                    <div className="min-w-0 flex-1">
                      <p className="truncate text-slate-200">{f.name}</p>
                      <p className="text-xs text-slate-500">
                        {(f.size / (1024 * 1024)).toFixed(2)} MB
                        {st?.state === 'uploading' && (
                          <span className="text-blue-300"> · reading and updating towers (a state file takes a minute or two)…</span>
                        )}
                        {st?.state === 'error' && <span className="text-rose-400"> · {st.error}</span>}
                      </p>
                    </div>
                    <div className="ml-3 flex-shrink-0 flex items-center space-x-2">
                      {st?.state === 'uploading' && <Loader2 className="w-4 h-4 animate-spin text-blue-400" />}
                      {st?.state === 'done' && <CheckCircle2 className="w-4 h-4 text-emerald-400" />}
                      {st?.state === 'error' && <AlertCircle className="w-4 h-4 text-rose-400" />}
                      {st?.state !== 'uploading' && !uploading && (
                        <button
                          type="button"
                          onClick={() => removeFile(key)}
                          className="text-slate-500 hover:text-rose-400"
                          aria-label={`Remove ${f.name}`}
                        >
                          <X className="w-4 h-4" />
                        </button>
                      )}
                    </div>
                  </div>
                  {st?.state === 'done' && <ImportResult result={st.result} located={st.located} />}
                </li>
              );
            })}
          </ul>
        )}

        {message && (
          <div
            className={`p-3 rounded-lg flex items-center space-x-2 text-sm ${
              message.type === 'success'
                ? 'bg-emerald-950/80 border border-emerald-800 text-emerald-300'
                : 'bg-rose-950/80 border border-rose-800 text-rose-300'
            }`}
          >
            {message.type === 'success' ? <CheckCircle2 className="w-4 h-4" /> : <AlertCircle className="w-4 h-4" />}
            <span>{message.text}</span>
          </div>
        )}

        <button
          type="button"
          onClick={handleImport}
          disabled={uploading || pendingCount === 0}
          className="w-full py-2.5 px-4 bg-amber-600 hover:bg-amber-500 disabled:bg-slate-800 disabled:text-slate-600 text-white font-semibold rounded-lg flex items-center justify-center space-x-2 transition-all"
        >
          {uploading ? <Loader2 className="w-5 h-5 animate-spin" /> : <Upload className="w-5 h-5" />}
          <span>{uploading ? 'Importing towers…' : `Import ${pendingCount || ''} Tower File${pendingCount === 1 ? '' : 's'}`}</span>
        </button>
      </section>

      {/* Current master */}
      <section className="mt-6">
        <div className="flex items-baseline justify-between mb-2">
          <h3 className="text-xs font-semibold text-slate-300 uppercase tracking-wider">Towers in the master</h3>
          {summary && <span className="text-xs text-slate-400">{fmt(summary.total)} towers</span>}
        </div>
        {summaryError && <p className="text-xs text-rose-400">{summaryError}</p>}
        {summary && summary.groups.length === 0 && (
          <p className="text-xs text-slate-500">No towers imported yet.</p>
        )}
        {summary && summary.groups.length > 0 && (
          <div className="border border-slate-800 rounded-lg overflow-x-auto">
            <table className="w-full text-sm">
              <thead className="bg-slate-950 text-xs text-slate-400 uppercase">
                <tr>
                  <th className="text-left px-3 py-2">Provider</th>
                  <th className="text-left px-3 py-2">Circle</th>
                  <th className="text-right px-3 py-2">Towers</th>
                  <th className="text-right px-3 py-2">Decommissioned</th>
                  <th className="text-left px-3 py-2">Last import</th>
                  <th className="text-left px-3 py-2">File</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800">
                {summary.groups.map((g) => (
                  <tr key={`${g.operator}|${g.circle}`}>
                    <td className="px-3 py-2 font-semibold">{g.operator}</td>
                    <td className="px-3 py-2">{g.circle || '—'}</td>
                    <td className="px-3 py-2 text-right tabular-nums">{fmt(g.towers)}</td>
                    <td className="px-3 py-2 text-right tabular-nums">{fmt(g.decommissioned)}</td>
                    <td className="px-3 py-2 text-slate-400">
                      {g.last_imported_at ? new Date(g.last_imported_at).toLocaleString() : '—'}
                    </td>
                    <td className="px-3 py-2 text-slate-400 truncate max-w-[14rem]" title={g.last_file ?? ''}>
                      {g.last_file ?? '—'}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      {/* Lookup */}
      <section className="mt-6">
        <h3 className="text-xs font-semibold text-slate-300 uppercase tracking-wider mb-2">Find a tower</h3>
        <form onSubmit={handleLookup} className="flex space-x-2">
          <input
            type="text"
            value={cellQuery}
            onChange={(e) => setCellQuery(e.target.value)}
            placeholder="Cell ID / CGI, e.g. 4058720281130"
            className="flex-1 bg-slate-950 border border-slate-800 rounded-lg px-3 py-2 text-sm placeholder-slate-500 focus:outline-none focus:border-amber-500"
          />
          <button
            type="submit"
            disabled={lookingUp || !cellQuery.trim()}
            className="px-4 py-2 bg-slate-800 hover:bg-slate-700 disabled:text-slate-600 rounded-lg text-sm font-semibold flex items-center space-x-2"
          >
            {lookingUp ? <Loader2 className="w-4 h-4 animate-spin" /> : <Search className="w-4 h-4" />}
            <span>Look up</span>
          </button>
        </form>
        {lookupError && <p className="mt-2 text-xs text-rose-400">{lookupError}</p>}
        {lookupResult === null && <p className="mt-2 text-xs text-slate-400">That cell ID is not in the tower master.</p>}
        {lookupResult && (
          <div className="mt-2 bg-slate-950 border border-slate-800 rounded-lg p-3 text-sm grid grid-cols-1 sm:grid-cols-2 gap-x-6 gap-y-1">
            <p className="sm:col-span-2 flex items-center space-x-2 font-semibold">
              <MapPin className="w-4 h-4 text-amber-400" />
              <span>
                {lookupResult.latitude.toFixed(6)}, {lookupResult.longitude.toFixed(6)}
              </span>
              <span className="text-slate-500 font-normal">({lookupResult.cell_id})</span>
            </p>
            <p><span className="text-slate-500">Provider / circle:</span> {lookupResult.operator} / {lookupResult.circle || '—'}</p>
            <p><span className="text-slate-500">Status:</span> {lookupResult.status || '—'}</p>
            <p><span className="text-slate-500">Site:</span> {lookupResult.site_name || '—'}</p>
            <p><span className="text-slate-500">Azimuth:</span> {lookupResult.azimuth ?? '—'}</p>
            <p className="sm:col-span-2"><span className="text-slate-500">Address:</span> {lookupResult.site_address || '—'}</p>
            <p className="sm:col-span-2 text-xs text-slate-500">
              From {lookupResult.source_file || 'unknown file'}, last imported{' '}
              {lookupResult.last_imported_at ? new Date(lookupResult.last_imported_at).toLocaleString() : '—'}
            </p>
          </div>
        )}
      </section>
    </div>
  );
};
