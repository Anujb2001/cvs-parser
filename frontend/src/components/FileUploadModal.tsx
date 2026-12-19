import React, { useState } from 'react';
import { Upload, FileText, CheckCircle2, AlertCircle, Loader2, X, Smartphone, RadioTower } from 'lucide-react';
import { uploadTelecomFile } from '../services/api';
import { OperatorType, FileCategory, SourceType } from '../types/forensic';

interface Props {
  currentCaseId: string;
  /** Called after a batch in which at least one file was imported. The dialog stays open. */
  onUploadSuccess?: (rows: number, filenames: string[]) => void;
}

type FileStatus =
  | { state: 'uploading' }
  | {
      state: 'done';
      rows: number; // new records imported
      duplicates: number; // already in the case: ignored
      located?: number;
      as: string; // what the file was imported as, e.g. "Tower Dump · AIRTEL · CDR"
    }
  | { state: 'error'; error: string };

const ACCEPTED_EXTENSIONS = /\.(csv|xlsx|txt)$/i;

const SOURCE_OPTIONS: { value: SourceType; label: string; hint: string; Icon: typeof Smartphone }[] = [
  { value: 'MOBILE', label: 'Suspect Mobile', hint: 'Records of one mobile number', Icon: Smartphone },
  { value: 'DUMP', label: 'Tower Dump', hint: 'All numbers seen on a cell ID', Icon: RadioTower },
];
const SOURCE_LABEL: Record<SourceType, string> = { MOBILE: 'Suspect Mobile', DUMP: 'Tower Dump' };

const CATEGORY_LABEL: Record<FileCategory, string> = {
  CDR: 'CDR (Voice/SMS)',
  IPDR: 'IPDR',
  GPRS: 'GPRS (Data)',
};
const fileKey = (f: File) => `${f.name}:${f.size}:${f.lastModified}`;

export const FileUploadModal: React.FC<Props> = ({ currentCaseId, onUploadSuccess }) => {
  const [sourceType, setSourceType] = useState<SourceType>('MOBILE');
  const [operator, setOperator] = useState<OperatorType>('AIRTEL');
  const [fileType, setFileType] = useState<FileCategory>('CDR');
  const [selectedFiles, setSelectedFiles] = useState<File[]>([]);
  const [fileStatus, setFileStatus] = useState<Record<string, FileStatus>>({});
  const [uploading, setUploading] = useState<boolean>(false);
  const [statusMessage, setStatusMessage] = useState<{ type: 'success' | 'error'; text: string } | null>(null);
  const [dragActive, setDragActive] = useState<boolean>(false);
  const [batch, setBatch] = useState<{ done: number; size: number }>({ done: 0, size: 0 });

  const addFiles = (incoming: FileList | null) => {
    if (!incoming || incoming.length === 0) return;
    const accepted = Array.from(incoming).filter((f) => ACCEPTED_EXTENSIONS.test(f.name));
    setSelectedFiles((prev) => {
      const seen = new Set(prev.map(fileKey));
      return [...prev, ...accepted.filter((f) => !seen.has(fileKey(f)))];
    });
    setStatusMessage(
      accepted.length < incoming.length
        ? { type: 'error', text: 'Some files were skipped: only .csv, .xlsx and .txt are supported.' }
        : null
    );
  };

  const handleFileChange = (e: React.ChangeEvent<HTMLInputElement>) => {
    addFiles(e.target.files);
    e.target.value = ''; // allow re-selecting the same file after removing it
  };

  const handleDrop = (e: React.DragEvent<HTMLDivElement>) => {
    e.preventDefault();
    setDragActive(false);
    if (!uploading) addFiles(e.dataTransfer.files);
  };

  const removeFile = (key: string) => {
    setSelectedFiles((prev) => prev.filter((f) => fileKey(f) !== key));
    setFileStatus((prev) => {
      const next = { ...prev };
      delete next[key];
      return next;
    });
  };

  const clearList = () => {
    setSelectedFiles([]);
    setFileStatus({});
    setStatusMessage(null);
  };

  // Files still to upload: new ones and failed ones (to retry). Finished files stay
  // in the list with their results until the list is cleared.
  const pendingFiles = selectedFiles.filter((f) => fileStatus[fileKey(f)]?.state !== 'done');

  const handleUpload = async (e: React.FormEvent) => {
    e.preventDefault();
    if (pendingFiles.length === 0) {
      setStatusMessage({ type: 'error', text: 'Please select at least one CDR, IPDR, or GPRS file first.' });
      return;
    }

    setUploading(true);
    setStatusMessage(null);
    setBatch({ done: 0, size: pendingFiles.length });
    const importedAs = `${SOURCE_LABEL[sourceType]} · ${operator} · ${fileType}`;

    // One request per file: keeps large dumps independent and gives per-file progress.
    let totalRows = 0;
    let totalDuplicates = 0;
    const succeeded: File[] = [];
    for (const file of pendingFiles) {
      const key = fileKey(file);
      setFileStatus((prev) => ({ ...prev, [key]: { state: 'uploading' } }));
      try {
        const res = await uploadTelecomFile(currentCaseId, fileType, operator, sourceType, [file]);
        const result = res.files[0];
        const rows = result?.rows_ingested ?? res.rows_ingested;
        const duplicates = result?.duplicates_ignored ?? 0;
        totalRows += rows;
        totalDuplicates += duplicates;
        succeeded.push(file);
        const loc = result?.located;
        const located = loc ? loc.from_file + loc.from_tower_db : undefined;
        setFileStatus((prev) => ({ ...prev, [key]: { state: 'done', rows, duplicates, located, as: importedAs } }));
      } catch (err: any) {
        setFileStatus((prev) => ({
          ...prev,
          [key]: { state: 'error', error: err.message || 'Error uploading file.' },
        }));
      }
      setBatch((b) => ({ ...b, done: b.done + 1 }));
    }

    const failedCount = pendingFiles.length - succeeded.length;
    const counts =
      `${totalRows.toLocaleString()} new record(s) imported` +
      (totalDuplicates > 0
        ? `, ${totalDuplicates.toLocaleString()} duplicate(s) already in case ${currentCaseId} ignored`
        : '');
    if (failedCount === 0) {
      setStatusMessage({
        type: 'success',
        text: `${succeeded.length} file(s) done: ${counts}.`,
      });
    } else {
      setStatusMessage({
        type: 'error',
        text: `${failedCount} of ${pendingFiles.length} file(s) failed.${
          succeeded.length > 0 ? ` From the rest: ${counts}.` : ''
        }`,
      });
    }
    if (succeeded.length > 0) onUploadSuccess?.(totalRows, succeeded.map((f) => f.name));
    setUploading(false);
  };

  return (
    <div className="bg-slate-900 border border-slate-800 rounded-xl p-6 shadow-2xl text-slate-100 max-w-xl w-full">
      <div className="flex items-center space-x-3 mb-6 border-b border-slate-800 pb-4">
        <Upload className="w-6 h-6 text-blue-500" />
        <div>
          <h2 className="text-lg font-bold">Ingest Telecom Dump</h2>
          <p className="text-xs text-slate-400">
            Suspect mobile data or tower dumps (CDR, IPDR, GPRS) for Airtel, Jio & Vodafone Idea
          </p>
        </div>
      </div>

      <form onSubmit={handleUpload} className="space-y-5">
        {/* Data Source Selection: both go to the same tables, tagged by source_type */}
        <div>
          <label className="block text-xs font-semibold text-slate-300 uppercase tracking-wider mb-2">
            1. Select Data Source
          </label>
          <div className="grid grid-cols-2 gap-3">
            {SOURCE_OPTIONS.map(({ value, label, hint, Icon }) => (
              <button
                type="button"
                key={value}
                onClick={() => setSourceType(value)}
                disabled={uploading}
                className={`py-2 px-3 rounded-lg text-left border transition-all flex items-center space-x-3 ${
                  sourceType === value
                    ? 'bg-amber-600 border-amber-500 text-white shadow-lg shadow-amber-500/30'
                    : 'bg-slate-800 border-slate-700 text-slate-400 hover:bg-slate-700'
                }`}
              >
                <Icon className="w-5 h-5 flex-shrink-0" />
                <span>
                  <span className="block text-sm font-semibold">{label}</span>
                  <span className={`block text-xs ${sourceType === value ? 'text-amber-100' : 'text-slate-500'}`}>
                    {hint}
                  </span>
                </span>
              </button>
            ))}
          </div>
        </div>

        {/* Operator Selection */}
        <div>
          <label className="block text-xs font-semibold text-slate-300 uppercase tracking-wider mb-2">
            2. Select Telecom Operator
          </label>
          <div className="grid grid-cols-3 gap-3">
            {(['AIRTEL', 'JIO', 'VI'] as OperatorType[]).map((op) => (
              <button
                type="button"
                key={op}
                onClick={() => setOperator(op)}
                className={`py-2 px-3 rounded-lg text-sm font-semibold border transition-all ${
                  operator === op
                    ? 'bg-blue-600 border-blue-500 text-white shadow-lg shadow-blue-500/30'
                    : 'bg-slate-800 border-slate-700 text-slate-400 hover:bg-slate-700'
                }`}
              >
                {op === 'VI' ? 'Vodafone Idea (VI)' : op}
              </button>
            ))}
          </div>
        </div>

        {/* File Category Selection */}
        <div>
          <label className="block text-xs font-semibold text-slate-300 uppercase tracking-wider mb-2">
            3. Select File Category
          </label>
          <div className="grid grid-cols-3 gap-3">
            {(['CDR', 'IPDR', 'GPRS'] as FileCategory[]).map((cat) => (
              <button
                type="button"
                key={cat}
                onClick={() => setFileType(cat)}
                className={`py-2 px-3 rounded-lg text-sm font-semibold border transition-all ${
                  fileType === cat
                    ? 'bg-emerald-600 border-emerald-500 text-white shadow-lg shadow-emerald-500/30'
                    : 'bg-slate-800 border-slate-700 text-slate-400 hover:bg-slate-700'
                }`}
              >
                {CATEGORY_LABEL[cat]}
              </button>
            ))}
          </div>
        </div>

        {/* Dropzone File Upload Input */}
        <div>
          <label className="block text-xs font-semibold text-slate-300 uppercase tracking-wider mb-2">
            4. Select Files (.csv, .xlsx, .txt)
          </label>
          <div
            onDragOver={(e) => {
              e.preventDefault();
              setDragActive(true);
            }}
            onDragLeave={() => setDragActive(false)}
            onDrop={handleDrop}
            className={`border-2 border-dashed rounded-xl p-6 text-center bg-slate-950 transition-colors ${
              dragActive ? 'border-blue-500' : 'border-slate-700 hover:border-blue-500'
            }`}
          >
            <input
              type="file"
              id="file-input"
              accept=".csv,.xlsx,.txt"
              multiple
              disabled={uploading}
              onChange={handleFileChange}
              className="hidden"
            />
            <label htmlFor="file-input" className="cursor-pointer flex flex-col items-center justify-center space-y-2">
              <FileText className="w-10 h-10 text-slate-500" />
              <span className="text-sm text-slate-300 font-medium">
                {pendingFiles.length > 0
                  ? `${pendingFiles.length} file(s) to upload — click to add more`
                  : 'Click to browse or drop files here'}
              </span>
              <span className="text-xs text-slate-500">Select multiple Airtel, Jio, VI exports, up to 2GB each</span>
            </label>
          </div>

          {selectedFiles.length > 0 && (
            <ul className="mt-3 max-h-48 overflow-y-auto divide-y divide-slate-800 border border-slate-800 rounded-lg">
              {selectedFiles.map((f) => {
                const key = fileKey(f);
                const st = fileStatus[key];
                return (
                  <li key={key} className="flex items-center justify-between px-3 py-2 text-sm">
                    <div className="min-w-0 flex-1">
                      <p className="truncate text-slate-200">{f.name}</p>
                      <p className="text-xs text-slate-500">
                        {(f.size / (1024 * 1024)).toFixed(2)} MB
                        {st?.state === 'done' && (
                          <>
                            <span className="text-emerald-400"> · {st.rows.toLocaleString()} new</span>
                            <span className={st.duplicates > 0 ? 'text-amber-400' : 'text-slate-500'}>
                              {' '}· {st.duplicates.toLocaleString()} duplicate{st.duplicates === 1 ? '' : 's'} ignored
                            </span>
                            {st.located !== undefined && (
                              <span className="text-slate-400"> · {st.located.toLocaleString()} rows with location</span>
                            )}
                            <span className="block text-slate-500">Imported as {st.as}</span>
                          </>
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
                  </li>
                );
              })}
            </ul>
          )}
        </div>

        {/* Status Alerts */}
        {statusMessage && (
          <div
            className={`p-4 rounded-lg flex items-center space-x-3 text-sm font-medium ${
              statusMessage.type === 'success'
                ? 'bg-emerald-950/80 border border-emerald-800 text-emerald-300'
                : 'bg-rose-950/80 border border-rose-800 text-rose-300'
            }`}
          >
            {statusMessage.type === 'success' ? (
              <CheckCircle2 className="w-5 h-5 flex-shrink-0 text-emerald-400" />
            ) : (
              <AlertCircle className="w-5 h-5 flex-shrink-0 text-rose-400" />
            )}
            <span>{statusMessage.text}</span>
          </div>
        )}

        {/* Submit Button */}
        {selectedFiles.length > 0 && !uploading && (
          <div className="flex justify-end -mb-2">
            <button type="button" onClick={clearList} className="text-xs text-slate-400 hover:text-slate-200">
              Clear list
            </button>
          </div>
        )}
        <button
          type="submit"
          disabled={uploading || pendingFiles.length === 0}
          className="w-full py-3 px-4 bg-blue-600 hover:bg-blue-500 disabled:bg-slate-800 disabled:text-slate-600 text-white font-semibold rounded-lg shadow-lg flex items-center justify-center space-x-2 transition-all"
        >
          {uploading ? (
            <>
              <Loader2 className="w-5 h-5 animate-spin" />
              <span>
                Parsing & Streaming into ClickHouse ({Math.min(batch.done + 1, batch.size)}/{batch.size})...
              </span>
            </>
          ) : (
            <>
              <Upload className="w-5 h-5" />
              <span>
                Ingest {pendingFiles.length > 1 ? `${pendingFiles.length} ` : ''}
                {operator} {SOURCE_LABEL[sourceType]} {fileType} File{pendingFiles.length > 1 ? 's' : ''}
              </span>
            </>
          )}
        </button>
      </form>
    </div>
  );
};