import React, { useCallback, useEffect, useRef, useState } from 'react';
import { AlertCircle, AlertTriangle, ChevronDown, ChevronRight, Loader2, MessageSquare, PhoneCall, Play, X } from 'lucide-react';
import { DataGrid } from './DataGrid';
import { DestinationOwners } from './DestinationOwners';
import { IpInvestigation } from './IpInvestigation';
import { analyseIpdr, getIpdrEvents, getIpdrSignatures, getIpdrSummary } from '../services/api';
import {
  AgentQueryResult,
  AppCategory,
  Confidence,
  IpdrAnalysisSummary,
  IpdrEventFilter,
  VoipSignature,
} from '../types/forensic';
import { fmtTs, n } from '../utils/format';

interface Props {
  caseId: string;
  /** Changes after an upload, so a stale result is noticed without reopening the tab. */
  refreshKey: number;
  onOpenNumber: (number: string) => void;
  onAnalysed: () => void;
}

type CategoryView = AppCategory | 'ALL';

const CONFIDENCE_STYLE: Record<Confidence, string> = {
  HIGH: 'bg-emerald-500/15 text-emerald-300 border-emerald-500/30',
  MEDIUM: 'bg-amber-500/15 text-amber-300 border-amber-500/30',
  LOW: 'bg-slate-700/40 text-slate-300 border-slate-600',
};
const CONFIDENCE_ORDER: Confidence[] = ['HIGH', 'MEDIUM', 'LOW'];

const ConfidenceBadges: React.FC<{ counts: Partial<Record<Confidence, number>> }> = ({ counts }) => (
  <div className="flex flex-wrap gap-1">
    {CONFIDENCE_ORDER.filter((c) => counts[c]).map((c) => (
      <span key={c} className={`px-1.5 py-0.5 rounded border text-[10px] font-semibold ${CONFIDENCE_STYLE[c]}`}>
        {c} {n(counts[c] ?? 0)}
      </span>
    ))}
  </div>
);

const Stat: React.FC<{ label: string; value: number; accent?: string }> = ({ label, value, accent }) => (
  <div className="bg-slate-950 border border-slate-800 rounded-lg px-4 py-3">
    <div className="text-[11px] uppercase tracking-wider text-slate-500 font-semibold">{label}</div>
    <div className={`text-2xl font-bold mt-1 ${accent ?? 'text-slate-100'}`}>{n(value)}</div>
  </div>
);

function filterLabel(f: IpdrEventFilter): string {
  const parts = [f.msisdn, f.app, f.category === 'CALL' ? 'calls' : f.category === 'MESSAGING' ? 'messaging' : null];
  return parts.filter(Boolean).join(' · ') || 'all app records';
}

/**
 * IPDR calling-app analysis: which numbers used WhatsApp, Telegram, Signal, ...
 * calls, recognised from the destination IP and port of each IPDR record.
 */
export const IpdrAnalysisPanel: React.FC<Props> = ({ caseId, refreshKey, onOpenNumber, onAnalysed }) => {
  const [summary, setSummary] = useState<IpdrAnalysisSummary | null>(null);
  const [loading, setLoading] = useState(false);
  const [running, setRunning] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [view, setView] = useState<CategoryView>('CALL');
  const [filter, setFilter] = useState<IpdrEventFilter>({ category: 'CALL' });
  const [events, setEvents] = useState<AgentQueryResult | null>(null);
  const [eventsLoading, setEventsLoading] = useState(false);
  const [signatures, setSignatures] = useState<VoipSignature[] | null>(null);
  const [showRules, setShowRules] = useState(false);
  const caseRef = useRef(caseId);
  caseRef.current = caseId;

  // A short wait, so that several imports finishing together load it once
  useEffect(() => {
    const id = caseId.trim();
    setSummary(null);
    setEvents(null);
    setError(null);
    if (!id) return;
    const timer = setTimeout(async () => {
      setLoading(true);
      try {
        const s = await getIpdrSummary(id);
        if (caseRef.current.trim() === id) setSummary(s);
      } catch (err) {
        if (caseRef.current.trim() === id) setError(err instanceof Error ? err.message : String(err));
      } finally {
        if (caseRef.current.trim() === id) setLoading(false);
      }
    }, 400);
    return () => clearTimeout(timer);
  }, [caseId, refreshKey]);

  const loadEvents = useCallback(async (f: IpdrEventFilter) => {
    const id = caseRef.current.trim();
    setEventsLoading(true);
    try {
      const res = await getIpdrEvents(id, f);
      if (caseRef.current.trim() === id) setEvents(res);
    } catch (err) {
      if (caseRef.current.trim() === id) setError(err instanceof Error ? err.message : String(err));
    } finally {
      setEventsLoading(false);
    }
  }, []);

  useEffect(() => {
    if (summary?.analysed && summary.totals.app_records > 0) loadEvents(filter);
    else setEvents(null);
  }, [summary, filter, loadEvents]);

  const runAnalysis = async () => {
    setRunning(true);
    setError(null);
    try {
      setSummary(await analyseIpdr(caseId.trim()));
      onAnalysed();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setRunning(false);
    }
  };

  const toggleRules = async () => {
    setShowRules((v) => !v);
    if (!signatures) {
      try {
        setSignatures(await getIpdrSignatures());
      } catch (err) {
        setError(err instanceof Error ? err.message : String(err));
      }
    }
  };

  const changeView = (v: CategoryView) => {
    setView(v);
    setFilter(v === 'ALL' ? {} : { category: v });
  };

  const inView = <T extends { category: AppCategory }>(rows: T[]) =>
    view === 'ALL' ? rows : rows.filter((r) => r.category === view);

  const hasRaw = (summary?.totals.ipdr_records ?? 0) > 0;

  return (
    <div className="space-y-4">
      {/* Header + run button */}
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h2 className="font-bold text-base flex items-center gap-2">
            <PhoneCall className="w-4 h-4 text-emerald-400" /> Calling-app analysis (IPDR)
          </h2>
          <p className="text-xs text-slate-400 mt-1 max-w-2xl">
            Recognises WhatsApp, Telegram, Signal, FaceTime and other internet calls from the destination IP and port
            of each IPDR record of case <span className="text-blue-400 font-semibold">{caseId || '—'}</span>.
          </p>
        </div>
        <div className="flex items-center gap-3">
          {summary?.analysed_at && (
            <span className="text-xs text-slate-500">Last analysed {fmtTs(summary.analysed_at)}</span>
          )}
          <button
            onClick={runAnalysis}
            disabled={running || !hasRaw}
            title={hasRaw ? undefined : 'Upload IPDR files for this case first'}
            className="px-4 py-2 bg-emerald-600 hover:bg-emerald-500 disabled:bg-slate-800 disabled:text-slate-500 font-semibold text-sm rounded-lg flex items-center gap-2"
          >
            {running ? <Loader2 className="w-4 h-4 animate-spin" /> : <Play className="w-4 h-4" />}
            {running ? 'Analysing…' : summary?.analysed ? 'Re-analyse IPDR' : 'Analyse IPDR'}
          </button>
        </div>
      </div>

      {error && (
        <div className="flex items-center gap-2 text-sm text-red-300 bg-red-500/10 border border-red-500/30 rounded-lg px-3 py-2">
          <AlertCircle className="w-4 h-4 flex-shrink-0" /> {error}
        </div>
      )}

      {summary?.stale && (
        <div className="flex items-center gap-2 text-sm text-amber-300 bg-amber-500/10 border border-amber-500/30 rounded-lg px-3 py-2">
          <AlertTriangle className="w-4 h-4 flex-shrink-0" />
          IPDR files were uploaded after this analysis. Re-analyse to include them.
        </div>
      )}

      {loading && (
        <div className="flex items-center gap-2 text-sm text-slate-400">
          <Loader2 className="w-4 h-4 animate-spin" /> Loading…
        </div>
      )}

      {summary && !summary.analysed && (
        <div className="flex flex-col items-center justify-center h-56 text-slate-500 border border-dashed border-slate-800 rounded-lg">
          <PhoneCall className="w-10 h-10 mb-3 stroke-1" />
          <p className="text-sm font-medium">
            {hasRaw
              ? `${n(summary.totals.ipdr_records)} IPDR records in this case, not analysed yet.`
              : 'No IPDR records in this case yet.'}
          </p>
          <p className="text-xs text-slate-600 mt-1">
            {hasRaw ? 'Click Analyse IPDR to find calling-app usage.' : 'Upload IPDR files with Upload Telecom Logs.'}
          </p>
        </div>
      )}

      {summary?.analysed && (
        <>
          <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
            <Stat label="IPDR records scanned" value={summary.totals.ipdr_records} />
            <Stat label="App records found" value={summary.totals.app_records} />
            <Stat label="Call records" value={summary.totals.call_records} accent="text-emerald-400" />
            <Stat label="Numbers with app calls" value={summary.totals.numbers_with_calls} accent="text-emerald-400" />
          </div>

          {summary.totals.app_records === 0 && (
            <p className="text-sm text-slate-400">No calling or messaging app traffic was recognised in this case.</p>
          )}

          {summary.totals.app_records > 0 && (
            <>
              {/* Calls / Messaging / All */}
              <div className="flex gap-2">
                {(
                  [
                    ['CALL', 'Calls', PhoneCall],
                    ['MESSAGING', 'Messaging', MessageSquare],
                    ['ALL', 'All', null],
                  ] as const
                ).map(([v, label, Icon]) => (
                  <button
                    key={v}
                    onClick={() => changeView(v)}
                    className={`px-3 py-1.5 rounded-lg text-xs font-semibold flex items-center gap-1.5 ${
                      view === v ? 'bg-blue-600 text-white' : 'bg-slate-950 border border-slate-800 text-slate-400 hover:bg-slate-800'
                    }`}
                  >
                    {Icon && <Icon className="w-3.5 h-3.5" />} {label}
                  </button>
                ))}
              </div>

              <div className="grid lg:grid-cols-2 gap-4">
                {/* Per app */}
                <div className="border border-slate-800 rounded-lg overflow-hidden">
                  <div className="px-3 py-2 bg-slate-950 text-xs font-semibold text-slate-400 uppercase tracking-wider">
                    By app
                  </div>
                  <div className="max-h-80 overflow-auto">
                    <table className="w-full text-xs">
                      <thead className="text-slate-500 sticky top-0 bg-slate-900">
                        <tr className="text-left">
                          <th className="px-3 py-2">App</th>
                          <th className="px-3 py-2 text-right">Records</th>
                          <th className="px-3 py-2 text-right">Numbers</th>
                          <th className="px-3 py-2">Confidence</th>
                          <th className="px-3 py-2">First – last seen</th>
                        </tr>
                      </thead>
                      <tbody>
                        {inView(summary.apps).map((a) => {
                          const active = filter.app === a.app && filter.category === a.category && !filter.msisdn;
                          return (
                            <tr
                              key={`${a.app}:${a.category}`}
                              onClick={() => setFilter({ app: a.app, category: a.category })}
                              className={`border-t border-slate-800 cursor-pointer ${active ? 'bg-blue-600/20' : 'hover:bg-slate-800/50'}`}
                            >
                              <td className="px-3 py-2 font-semibold">
                                {a.app}
                                {view === 'ALL' && (
                                  <span className="ml-1 text-[10px] text-slate-500 font-normal">
                                    {a.category === 'CALL' ? 'call' : 'messaging'}
                                  </span>
                                )}
                              </td>
                              <td className="px-3 py-2 text-right font-mono">{n(a.records)}</td>
                              <td className="px-3 py-2 text-right font-mono">{n(a.numbers)}</td>
                              <td className="px-3 py-2">
                                <ConfidenceBadges counts={a.confidence} />
                              </td>
                              <td className="px-3 py-2 text-slate-400 whitespace-nowrap">
                                {fmtTs(a.first_seen)} – {fmtTs(a.last_seen)}
                              </td>
                            </tr>
                          );
                        })}
                      </tbody>
                    </table>
                  </div>
                </div>

                {/* Per number */}
                <div className="border border-slate-800 rounded-lg overflow-hidden">
                  <div className="px-3 py-2 bg-slate-950 text-xs font-semibold text-slate-400 uppercase tracking-wider">
                    By number
                    {summary.numbers_truncated && <span className="normal-case font-normal"> (top 1000)</span>}
                  </div>
                  <div className="max-h-80 overflow-auto">
                    <table className="w-full text-xs">
                      <thead className="text-slate-500 sticky top-0 bg-slate-900">
                        <tr className="text-left">
                          <th className="px-3 py-2">Number</th>
                          <th className="px-3 py-2">App</th>
                          <th className="px-3 py-2 text-right">Records</th>
                          <th className="px-3 py-2 text-right" title="Distinct servers or peer phones contacted">
                            IPs
                          </th>
                          <th className="px-3 py-2">First – last seen</th>
                        </tr>
                      </thead>
                      <tbody>
                        {inView(summary.numbers).map((r) => {
                          const active = filter.msisdn === r.msisdn && filter.app === r.app && filter.category === r.category;
                          return (
                            <tr
                              key={`${r.msisdn}:${r.app}:${r.category}`}
                              onClick={() => setFilter({ msisdn: r.msisdn, app: r.app, category: r.category })}
                              className={`border-t border-slate-800 cursor-pointer ${active ? 'bg-blue-600/20' : 'hover:bg-slate-800/50'}`}
                              title={r.imeis.length ? `IMEI: ${r.imeis.join(', ')}` : undefined}
                            >
                              <td className="px-3 py-2 font-mono">
                                {r.msisdn || <span className="text-slate-600">(no number)</span>}
                                {r.source_type !== 'MOBILE' && (
                                  <span className="ml-1 text-[10px] text-amber-400">
                                    {r.source_type === 'DUMP' ? 'dump' : 'app dump'}
                                  </span>
                                )}
                              </td>
                              <td className="px-3 py-2">{r.app}</td>
                              <td className="px-3 py-2 text-right font-mono">{n(r.records)}</td>
                              <td className="px-3 py-2 text-right font-mono">{n(r.destinations)}</td>
                              <td className="px-3 py-2 text-slate-400 whitespace-nowrap">
                                {fmtTs(r.first_seen)} – {fmtTs(r.last_seen)}
                              </td>
                            </tr>
                          );
                        })}
                      </tbody>
                    </table>
                  </div>
                </div>
              </div>

              {/* Records of the selected app / number */}
              <div className="space-y-2">
                <div className="flex items-center gap-2 text-xs">
                  <span className="text-slate-400">
                    Records: <span className="text-slate-200 font-semibold">{filterLabel(filter)}</span>
                  </span>
                  {(filter.app || filter.msisdn) && (
                    <button
                      onClick={() => setFilter(view === 'ALL' ? {} : { category: view })}
                      className="flex items-center gap-1 text-sky-400 hover:underline"
                    >
                      <X className="w-3 h-3" /> clear
                    </button>
                  )}
                  {eventsLoading && <Loader2 className="w-3 h-3 animate-spin text-slate-400" />}
                </div>
                <DataGrid result={events} />
              </div>
            </>
          )}
        </>
      )}

      {/* Works on the raw records, so it does not wait for an analysis */}
      {hasRaw && <DestinationOwners caseId={caseId} refreshKey={refreshKey} />}

      <IpInvestigation
        caseId={caseId}
        refreshKey={refreshKey}
        analysed={summary?.analysed ?? false}
        onOpenNumber={onOpenNumber}
      />

      {/* The rules, so an officer can say why a record was attributed to an app */}
      <div className="border-t border-slate-800 pt-3">
        <button onClick={toggleRules} className="flex items-center gap-1 text-xs text-slate-400 hover:text-slate-200">
          {showRules ? <ChevronDown className="w-3.5 h-3.5" /> : <ChevronRight className="w-3.5 h-3.5" />}
          How apps are recognised
        </button>
        {showRules && signatures && (
          <div className="mt-2 overflow-auto border border-slate-800 rounded-lg">
            <p className="px-3 py-2 text-xs text-slate-500">
              Rules are tried in this order; the first match decides. A record matching none is not shown here.
            </p>
            <table className="w-full text-xs">
              <thead className="text-slate-500 bg-slate-950">
                <tr className="text-left">
                  <th className="px-3 py-2">Rule</th>
                  <th className="px-3 py-2">App</th>
                  <th className="px-3 py-2">Type</th>
                  <th className="px-3 py-2">Confidence</th>
                  <th className="px-3 py-2">Ports</th>
                  <th className="px-3 py-2">Destination</th>
                  <th className="px-3 py-2">Why</th>
                </tr>
              </thead>
              <tbody>
                {signatures.map((s) => (
                  <tr key={s.id} className="border-t border-slate-800 align-top">
                    <td className="px-3 py-2 font-mono text-slate-400">{s.id}</td>
                    <td className="px-3 py-2 font-semibold">{s.app}</td>
                    <td className="px-3 py-2">{s.category === 'CALL' ? 'Call' : 'Messaging'}</td>
                    <td className="px-3 py-2">
                      <span className={`px-1.5 py-0.5 rounded border text-[10px] font-semibold ${CONFIDENCE_STYLE[s.confidence]}`}>
                        {s.confidence}
                      </span>
                    </td>
                    <td className="px-3 py-2 font-mono">{s.ports.join(', ') || 'any'}</td>
                    <td className="px-3 py-2 font-mono text-slate-400 max-w-xs">
                      {s.networks.length ? (
                        <span title={s.networks.join('\n')}>
                          {s.networks.slice(0, 3).join(', ')}
                          {s.networks.length > 3 && ` +${s.networks.length - 3} more`}
                        </span>
                      ) : (
                        'any'
                      )}
                    </td>
                    <td className="px-3 py-2 text-slate-400">
                      {s.evidence}
                      {s.min_distinct > 0 && (
                        <span className="block text-amber-400/80 mt-0.5">
                          Needs {s.min_distinct}+ of these addresses from one number within 10 minutes
                        </span>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </div>
  );
};
