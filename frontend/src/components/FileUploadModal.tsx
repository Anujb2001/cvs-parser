import React, { useCallback, useEffect, useRef, useState } from 'react';
import { AlertCircle, CheckCircle2, FileText, Globe, Loader2, RadioTower, Smartphone, Upload, X } from 'lucide-react';
import {
  cancelImport,
  confirmImport,
  deleteLegacyRecords,
  getImportJobs,
  getLegacyRecords,
  retryImport,
  uploadImportFile,
} from '../services/api';
import { FileCategory, ImportChoice, ImportJob, ImportState, LegacyRecords, OperatorType, SourceType } from '../types/forensic';
import { fmtTs, messageOf, n } from '../utils/format';
import { BUTTON_QUIET, ErrorNote, INPUT, Warning } from './ui';

interface Props {
  currentCaseId: string;
  /** The window is on screen. It stays mounted when closed, so uploads go on. */
  open: boolean;
  /** Called when at least one import finished. */
  onImported: () => void;
}

/** A file chosen on this computer that the server does not have yet. */
interface LocalFile {
  key: string;
  file: File;
  /** 0..1 while it is being sent. */
  progress: number | null;
  error: string | null;
}

const ACCEPTED_EXTENSIONS = /\.(csv|xlsx|xls|txt)$/i;
const POLL_MS = 2000;

const SOURCE_OPTIONS: { value: SourceType; label: string; hint: string; Icon: typeof Smartphone }[] = [
  { value: 'MOBILE', label: 'Suspect Mobile', hint: 'Records of one mobile number', Icon: Smartphone },
  { value: 'DUMP', label: 'Tower Dump', hint: 'All numbers seen on a cell ID', Icon: RadioTower },
  { value: 'APPDUMP', label: 'App Dump', hint: 'All numbers that used one app IP', Icon: Globe },
];
const SOURCE_LABEL: Record<string, string> = { MOBILE: 'Suspect Mobile', DUMP: 'Tower Dump', APPDUMP: 'App Dump' };
const CATEGORY_LABEL: Record<FileCategory, string> = { CDR: 'CDR (Voice/SMS)', IPDR: 'IPDR', GPRS: 'GPRS (Data)' };

const STATE_LABEL: Record<ImportState, string> = {
  NEEDS_CONFIRM: 'Please check',
  WAITING: 'Waiting',
  READING: 'Reading',
  SAVING: 'Saving',
  DONE: 'Done',
  FAILED: 'Failed',
  CANCELLED: 'Cancelled',
};
const ACTIVE: ImportState[] = ['WAITING', 'READING', 'SAVING'];

const fileKey = (f: File) => `${f.name}:${f.size}:${f.lastModified}`;
const describe = (c: ImportChoice) => `${SOURCE_LABEL[c.source_type] ?? c.source_type} · ${c.operator} · ${c.file_type}`;
const size = (bytes: number) =>
  bytes >= 1024 ** 3 ? `${(bytes / 1024 ** 3).toFixed(2)} GB` : `${(bytes / 1024 ** 2).toFixed(2)} MB`;

const ProgressBar: React.FC<{ percent: number }> = ({ percent }) => (
  <div className="h-1.5 mt-1.5 bg-slate-800 rounded-full overflow-hidden">
    <div className="h-full bg-blue-500 transition-all" style={{ width: `${Math.min(100, percent)}%` }} />
  </div>
);

/** One import on the server: progress, questions, result. */
const JobRow: React.FC<{ job: ImportJob; act: (action: () => Promise<unknown>) => void }> = ({ job, act }) => {
  const r = job.result;
  const active = ACTIVE.includes(job.state);
  const detected = { ...pick(job), ...(job.detected ?? {}) };
  return (
    <li className="px-3 py-2 text-sm">
      <div className="flex items-center justify-between gap-3">
        <p className="truncate text-slate-200" title={job.filename}>
          {job.filename}
        </p>
        <span className="flex-shrink-0 flex items-center gap-1.5 text-xs text-slate-400">
          {active && <Loader2 className="w-3.5 h-3.5 animate-spin text-blue-400" />}
          {job.state === 'DONE' && <CheckCircle2 className="w-3.5 h-3.5 text-emerald-400" />}
          {(job.state === 'FAILED' || job.state === 'NEEDS_CONFIRM') && <AlertCircle className="w-3.5 h-3.5 text-amber-400" />}
          {STATE_LABEL[job.state]}
          {active && (
            <button
              type="button"
              onClick={() => act(() => cancelImport(job.job_id))}
              className="text-slate-500 hover:text-rose-400"
              aria-label={`Cancel ${job.filename}`}
              title="Cancel. Nothing of this file is kept."
            >
              <X className="w-4 h-4" />
            </button>
          )}
        </span>
      </div>
      <p className="text-xs text-slate-500">
        {size(job.size_bytes)} · {describe(job)} · {fmtTs(new Date(job.created_at).toLocaleString('sv-SE'))}
      </p>

      {(job.state === 'READING' || job.state === 'SAVING') && (
        <>
          <ProgressBar percent={job.percent} />
          <p className="text-xs text-slate-400 mt-1">
            {n(job.rows_read)} rows read · {job.percent}%
          </p>
        </>
      )}

      {job.state === 'NEEDS_CONFIRM' && (
        <div className="mt-2 text-xs text-amber-200 bg-amber-500/10 border border-amber-500/30 rounded-md p-2 space-y-2">
          <p>
            You chose <b>{describe(job)}</b>, but the file looks like <b>{describe(detected)}</b>. Nothing is imported
            until you decide.
          </p>
          <div className="flex flex-wrap gap-2">
            <button type="button" className={BUTTON_QUIET} onClick={() => act(() => confirmImport(job.job_id, detected))}>
              Import as {describe(detected)}
            </button>
            <button type="button" className={BUTTON_QUIET} onClick={() => act(() => confirmImport(job.job_id, pick(job)))}>
              Keep my choice
            </button>
            <button type="button" className={BUTTON_QUIET} onClick={() => act(() => cancelImport(job.job_id))}>
              Cancel
            </button>
          </div>
        </div>
      )}

      {job.error && (
        <p className="text-xs text-rose-400 mt-1">
          {job.error}
          {job.has_file && job.state === 'FAILED' && (
            <button
              type="button"
              onClick={() => act(() => retryImport(job.job_id))}
              className="ml-2 text-sky-400 hover:underline"
            >
              Try again
            </button>
          )}
        </p>
      )}

      {r && (
        <div className="text-xs mt-1 space-y-0.5">
          <p>
            <span className="text-slate-400">{n(r.rows_in_file)} rows in file: </span>
            <span className="text-emerald-400">{n(r.rows_ingested)} new</span>
            <span className={r.duplicates_ignored ? 'text-amber-400' : 'text-slate-500'}>
              {' '}· {n(r.duplicates_ignored)} already in the case
            </span>
            <span className={r.repeats_in_file ? 'text-amber-400' : 'text-slate-500'}>
              {' '}· {n(r.repeats_in_file)} repeated in the file (one copy kept)
            </span>
          </p>
          <p className="text-slate-500">
            {n(r.located.from_file + r.located.from_tower_db)} with location · {n(r.located.missing)} without location
          </p>
          {r.warnings.map((w) => (
            <p key={w} className="text-amber-400">
              {w}
            </p>
          ))}
        </div>
      )}
    </li>
  );
};

const pick = (job: ImportJob): ImportChoice => ({
  operator: job.operator,
  file_type: job.file_type,
  source_type: job.source_type,
});

/** Records of an older version, which cannot be compared with new ones. */
const LegacyNotice: React.FC<{ caseId: string; legacy: LegacyRecords; onDeleted: () => void }> = ({
  caseId,
  legacy,
  onDeleted,
}) => {
  const [asking, setAsking] = useState(false);
  const [typed, setTyped] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const remove = async () => {
    setBusy(true);
    setError(null);
    try {
      await deleteLegacyRecords(caseId, legacy.records);
      onDeleted();
    } catch (err) {
      setError(messageOf(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Warning>
      <p>
        This case has <b>{n(legacy.records)} IPDR records from an older version</b>. New IPDR files are refused until
        these are deleted, because the same sessions would be stored twice.
      </p>
      <ul className="text-xs mt-1 max-h-24 overflow-auto">
        {legacy.files.map((f) => (
          <li key={f.filename}>
            {f.filename}: {n(f.records)} records, expire {fmtTs(f.expires).slice(0, 10)}
          </li>
        ))}
      </ul>
      {!asking ? (
        <button type="button" onClick={() => setAsking(true)} className="mt-2 text-xs underline hover:text-amber-100">
          Delete the old IPDR records…
        </button>
      ) : (
        <div className="mt-2 space-y-2 text-xs">
          <p>
            This cannot be undone. Make sure you still have the original files: you must upload them again. CDR and GPRS
            records are not touched. Type the case ID to confirm.
          </p>
          <div className="flex gap-2">
            <input value={typed} onChange={(e) => setTyped(e.target.value)} placeholder={caseId} className={INPUT} />
            <button
              type="button"
              disabled={busy || typed.trim() !== caseId}
              onClick={remove}
              className="px-3 rounded-md font-semibold bg-rose-700 hover:bg-rose-600 text-white disabled:opacity-40"
            >
              {busy ? 'Deleting…' : `Delete ${n(legacy.records)} records`}
            </button>
            <button type="button" onClick={() => setAsking(false)} className={BUTTON_QUIET}>
              Keep them
            </button>
          </div>
          <ErrorNote text={error} />
        </div>
      )}
    </Warning>
  );
};

export const FileUploadModal: React.FC<Props> = ({ currentCaseId: caseId, open, onImported }) => {
  const [sourceType, setSourceType] = useState<SourceType>('MOBILE');
  const [operator, setOperator] = useState<OperatorType>('AIRTEL');
  const [fileType, setFileType] = useState<FileCategory>('CDR');
  const [files, setFiles] = useState<LocalFile[]>([]);
  const [sending, setSending] = useState(false);
  const [jobs, setJobs] = useState<ImportJob[]>([]);
  const [legacy, setLegacy] = useState<LegacyRecords | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [dragActive, setDragActive] = useState(false);
  const caseRef = useRef(caseId);
  caseRef.current = caseId;
  const finished = useRef<Set<string> | null>(null);

  const refresh = useCallback(async () => {
    if (!caseId) return;
    try {
      const list = await getImportJobs(caseId);
      if (caseRef.current !== caseId) return;
      setJobs(list);
      const done = new Set(list.filter((j) => j.state === 'DONE').map((j) => j.job_id));
      // Not on the first load: those finished earlier
      if (finished.current && [...done].some((id) => !finished.current!.has(id))) onImported();
      finished.current = done;
      setError(null);
    } catch (err) {
      if (caseRef.current === caseId) setError(messageOf(err));
    }
  }, [caseId, onImported]);

  const refreshLegacy = useCallback(() => {
    if (!caseId) return;
    getLegacyRecords(caseId)
      .then((l) => caseRef.current === caseId && setLegacy(l))
      .catch(() => undefined); // an upload is refused with the reason anyway
  }, [caseId]);

  useEffect(() => {
    finished.current = null;
    setJobs([]);
    setLegacy(null);
  }, [caseId]);

  useEffect(() => {
    if (!open) return;
    refresh();
    refreshLegacy();
  }, [open, refresh, refreshLegacy]);

  // Imports run on the server: follow them while there are any, also with the window closed
  const running = jobs.some((j) => ACTIVE.includes(j.state));
  useEffect(() => {
    if (!running) return;
    const timer = setInterval(refresh, POLL_MS);
    return () => clearInterval(timer);
  }, [running, refresh]);

  // Sending stops when the page is closed; the import itself does not
  useEffect(() => {
    if (!sending) return;
    const warn = (e: BeforeUnloadEvent) => e.preventDefault();
    window.addEventListener('beforeunload', warn);
    return () => window.removeEventListener('beforeunload', warn);
  }, [sending]);

  const addFiles = (incoming: FileList | null) => {
    if (!incoming?.length) return;
    const all = Array.from(incoming);
    const accepted = all.filter((f) => ACCEPTED_EXTENSIONS.test(f.name));
    setFiles((prev) => {
      const known = new Set(prev.map((f) => f.key));
      return [
        ...prev,
        ...accepted
          .filter((f) => !known.has(fileKey(f)))
          .map((file) => ({ key: fileKey(file), file, progress: null, error: null })),
      ];
    });
    setError(
      accepted.length < all.length ? 'Some files were skipped: only .csv, .xlsx, .xls and .txt are supported.' : null
    );
  };

  const update = (key: string, change: Partial<LocalFile>) =>
    setFiles((prev) => prev.map((f) => (f.key === key ? { ...f, ...change } : f)));

  const handleUpload = async (e: React.FormEvent) => {
    e.preventDefault();
    // The case and choice at the moment of the click count for all files
    const target = caseId;
    if (!target) {
      setError('Choose a case first.');
      return;
    }
    const choice: ImportChoice = { operator, file_type: fileType, source_type: sourceType };
    setSending(true);
    for (const { key, file } of files) {
      update(key, { progress: 0, error: null });
      try {
        const job = await uploadImportFile(target, choice, file, (progress) => update(key, { progress }));
        setFiles((prev) => prev.filter((f) => f.key !== key));
        if (caseRef.current === target) setJobs((prev) => [job, ...prev.filter((j) => j.job_id !== job.job_id)]);
      } catch (err) {
        update(key, { progress: null, error: messageOf(err) });
      }
    }
    setSending(false);
    refresh();
  };

  const act = async (action: () => Promise<unknown>) => {
    try {
      await action();
      await refresh();
    } catch (err) {
      setError(messageOf(err));
    }
  };

  const newestFirst = [...jobs].sort((a, b) => b.created_at.localeCompare(a.created_at));

  return (
    <div className="bg-slate-900 border border-slate-800 rounded-xl p-6 shadow-2xl text-slate-100 w-[42rem] max-w-full max-h-[92vh] overflow-y-auto">
      <div className="flex items-center space-x-3 mb-5 border-b border-slate-800 pb-4">
        <Upload className="w-6 h-6 text-blue-500" />
        <div>
          <h2 className="text-lg font-bold">Upload Telecom Logs</h2>
          <p className="text-xs text-slate-400">
            Into case <span className="text-blue-400 font-semibold">{caseId || '—'}</span>. Files are imported in
            the background: you can close this window and keep working.
          </p>
        </div>
      </div>

      <form onSubmit={handleUpload} className="space-y-4">
        {legacy && legacy.records > 0 && (
          <LegacyNotice
            key={caseId}
            caseId={caseId}
            legacy={legacy}
            onDeleted={() => {
              refreshLegacy();
              onImported();
            }}
          />
        )}

        <fieldset disabled={sending} className="space-y-4">
          <div>
            <p className="text-xs font-semibold text-slate-300 uppercase tracking-wider mb-2">1. Data source</p>
            <div className="grid grid-cols-3 gap-3">
              {SOURCE_OPTIONS.map(({ value, label, hint, Icon }) => (
                <button
                  type="button"
                  key={value}
                  onClick={() => {
                    setSourceType(value);
                    if (value === 'APPDUMP') setFileType('IPDR');
                  }}
                  className={`py-2 px-3 rounded-lg text-left border flex items-center space-x-2 ${
                    sourceType === value
                      ? 'bg-amber-600 border-amber-500 text-white'
                      : 'bg-slate-800 border-slate-700 text-slate-400 hover:bg-slate-700'
                  }`}
                >
                  <Icon className="w-5 h-5 flex-shrink-0" />
                  <span>
                    <span className="block text-sm font-semibold">{label}</span>
                    <span className={`block text-[11px] ${sourceType === value ? 'text-amber-100' : 'text-slate-500'}`}>
                      {hint}
                    </span>
                  </span>
                </button>
              ))}
            </div>
          </div>

          <div className="grid sm:grid-cols-2 gap-4">
            <div>
              <p className="text-xs font-semibold text-slate-300 uppercase tracking-wider mb-2">2. Operator</p>
              <div className="grid grid-cols-3 gap-2">
                {(['AIRTEL', 'JIO', 'VI'] as OperatorType[]).map((op) => (
                  <button
                    type="button"
                    key={op}
                    onClick={() => setOperator(op)}
                    className={`py-2 px-2 rounded-lg text-sm font-semibold border ${
                      operator === op
                        ? 'bg-blue-600 border-blue-500 text-white'
                        : 'bg-slate-800 border-slate-700 text-slate-400 hover:bg-slate-700'
                    }`}
                  >
                    {op}
                  </button>
                ))}
              </div>
            </div>
            <div>
              <p className="text-xs font-semibold text-slate-300 uppercase tracking-wider mb-2">3. File type</p>
              <div className="grid grid-cols-3 gap-2">
                {(['CDR', 'IPDR', 'GPRS'] as FileCategory[]).map((cat) => (
                  <button
                    type="button"
                    key={cat}
                    onClick={() => setFileType(cat)}
                    title={CATEGORY_LABEL[cat]}
                    className={`py-2 px-2 rounded-lg text-sm font-semibold border ${
                      fileType === cat
                        ? 'bg-emerald-600 border-emerald-500 text-white'
                        : 'bg-slate-800 border-slate-700 text-slate-400 hover:bg-slate-700'
                    }`}
                  >
                    {cat}
                  </button>
                ))}
              </div>
            </div>
          </div>
        </fieldset>

        <div
          onDragOver={(e) => {
            e.preventDefault();
            setDragActive(true);
          }}
          onDragLeave={() => setDragActive(false)}
          onDrop={(e) => {
            e.preventDefault();
            setDragActive(false);
            if (!sending) addFiles(e.dataTransfer.files);
          }}
          className={`border-2 border-dashed rounded-xl p-4 text-center bg-slate-950 ${
            dragActive ? 'border-blue-500' : 'border-slate-700 hover:border-blue-500'
          }`}
        >
          <input
            type="file"
            id="file-input"
            accept=".csv,.xlsx,.xls,.txt"
            multiple
            disabled={sending}
            onChange={(e) => {
              addFiles(e.target.files);
              e.target.value = ''; // allow re-selecting the same file after removing it
            }}
            className="hidden"
          />
          <label htmlFor="file-input" className="cursor-pointer flex flex-col items-center gap-1">
            <FileText className="w-8 h-8 text-slate-500" />
            <span className="text-sm text-slate-300 font-medium">
              {files.length ? `${files.length} file(s) chosen. Click to add more` : 'Click to browse or drop files here'}
            </span>
            <span className="text-xs text-slate-500">.csv, .xlsx, .xls, .txt · very large files: use .csv</span>
          </label>
        </div>

        {files.length > 0 && (
          <ul className="max-h-40 overflow-y-auto divide-y divide-slate-800 border border-slate-800 rounded-lg">
            {files.map((f) => (
              <li key={f.key} className="px-3 py-2 text-sm">
                <div className="flex justify-between gap-3">
                  <p className="truncate">{f.file.name}</p>
                  {!sending && (
                    <button
                      type="button"
                      onClick={() => setFiles((prev) => prev.filter((x) => x.key !== f.key))}
                      className="text-slate-500 hover:text-rose-400"
                      aria-label={`Remove ${f.file.name}`}
                    >
                      <X className="w-4 h-4" />
                    </button>
                  )}
                </div>
                <p className="text-xs text-slate-500">
                  {size(f.file.size)}
                  {f.progress !== null && ` · sending ${Math.round(f.progress * 100)}%`}
                </p>
                {f.progress !== null && <ProgressBar percent={f.progress * 100} />}
                {f.error && <p className="text-xs text-rose-400">{f.error}</p>}
              </li>
            ))}
          </ul>
        )}

        <ErrorNote text={error} />

        <button
          type="submit"
          disabled={sending || files.length === 0}
          className="w-full py-2.5 bg-blue-600 hover:bg-blue-500 disabled:bg-slate-800 disabled:text-slate-600 font-semibold rounded-lg flex items-center justify-center gap-2"
        >
          {sending ? <Loader2 className="w-5 h-5 animate-spin" /> : <Upload className="w-5 h-5" />}
          {sending
            ? 'Sending files…'
            : `Import ${files.length || ''} ${operator} ${SOURCE_LABEL[sourceType]} ${fileType} file${files.length > 1 ? 's' : ''}`}
        </button>
      </form>

      {newestFirst.length > 0 && (
        <div className="mt-5">
          <p className="text-xs font-semibold text-slate-300 uppercase tracking-wider mb-2">Imports of this case</p>
          <ul className="max-h-72 overflow-y-auto divide-y divide-slate-800 border border-slate-800 rounded-lg">
            {newestFirst.map((job) => (
              <JobRow key={job.job_id} job={job} act={act} />
            ))}
          </ul>
        </div>
      )}
    </div>
  );
};
