import React, { useEffect, useRef, useState } from 'react';
import { AlertCircle, AlertTriangle, Building2, Loader2, Search } from 'lucide-react';
import { getDestinationOwners, lookupIpOwner } from '../services/api';
import { DestinationOwners as DestinationOwnersResult, IpOwner } from '../types/forensic';

interface Props {
  caseId: string;
  /** Changes after an upload, so new records are included. */
  refreshKey: number;
}

/** Owner types, as the backend names them (app/core/ip_owner.py). '' = not classified. */
const TYPES = [
  'Mobile operator',
  'ISP',
  'Cloud / hosting',
  'CDN',
  'App / service company',
  'Phone maker',
  'Private network',
];

const TYPE_STYLE: Record<string, string> = {
  'Mobile operator': 'bg-emerald-500/15 text-emerald-300 border-emerald-500/30',
  ISP: 'bg-teal-500/15 text-teal-300 border-teal-500/30',
  'Cloud / hosting': 'bg-sky-500/15 text-sky-300 border-sky-500/30',
  CDN: 'bg-indigo-500/15 text-indigo-300 border-indigo-500/30',
  'App / service company': 'bg-fuchsia-500/15 text-fuchsia-300 border-fuchsia-500/30',
  'Phone maker': 'bg-amber-500/15 text-amber-300 border-amber-500/30',
  'Private network': 'bg-slate-700/40 text-slate-300 border-slate-600',
};

const n = (v: number) => v.toLocaleString();

/** '2026-12-31 00:42:35' -> '31-12-2026 00:42' */
function fmtTs(ts: string | null): string {
  if (!ts) return '—';
  const m = /^(\d{4})-(\d{2})-(\d{2})[ T](\d{2}):(\d{2})/.exec(ts);
  return m ? `${m[3]}-${m[2]}-${m[1]} ${m[4]}:${m[5]}` : ts;
}

const TypeBadge: React.FC<{ type: string }> = ({ type }) =>
  type ? (
    <span className={`px-1.5 py-0.5 rounded border text-[10px] font-semibold whitespace-nowrap ${TYPE_STYLE[type] ?? TYPE_STYLE['Private network']}`}>
      {type}
    </span>
  ) : (
    <span className="text-slate-600">—</span>
  );

/**
 * Who the case's IPDR records talk to: the network that owns each destination
 * IP (mobile operator, ISP, cloud, CDN, app company), from the offline IP
 * owner database. Also looks up a single IP.
 */
export const DestinationOwners: React.FC<Props> = ({ caseId, refreshKey }) => {
  const [type, setType] = useState<string | undefined>(undefined);
  const [result, setResult] = useState<DestinationOwnersResult | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [ip, setIp] = useState('');
  const [lookup, setLookup] = useState<IpOwner | null>(null);
  const [lookupError, setLookupError] = useState<string | null>(null);
  const caseRef = useRef(caseId);
  caseRef.current = caseId;

  useEffect(() => {
    const id = caseId.trim();
    if (!id) return;
    const timer = setTimeout(async () => {
      setLoading(true);
      setError(null);
      try {
        const r = await getDestinationOwners(id, type);
        if (caseRef.current.trim() === id) setResult(r);
      } catch (err) {
        if (caseRef.current.trim() === id) setError(err instanceof Error ? err.message : String(err));
      } finally {
        if (caseRef.current.trim() === id) setLoading(false);
      }
    }, 400);
    return () => clearTimeout(timer);
  }, [caseId, type, refreshKey]);

  const runLookup = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!ip.trim()) return;
    setLookupError(null);
    setLookup(null);
    try {
      setLookup(await lookupIpOwner(ip));
    } catch (err) {
      setLookupError(err instanceof Error ? err.message : String(err));
    }
  };

  const db = result?.database;

  return (
    <div className="space-y-3 border-t border-slate-800 pt-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h3 className="font-bold text-sm flex items-center gap-2">
            <Building2 className="w-4 h-4 text-sky-400" /> Destinations by owner
          </h3>
          <p className="text-xs text-slate-400 mt-1 max-w-2xl">
            The network that owns each destination IP, across all IPDR records of the case. A mobile operator means
            the other end was a phone on that operator: ask that operator for the subscriber (IP, port and time).
          </p>
        </div>

        {/* Single IP lookup */}
        <form onSubmit={runLookup} className="flex items-center gap-2">
          <input
            value={ip}
            onChange={(e) => setIp(e.target.value)}
            placeholder="Look up an IP, e.g. 157.49.10.121"
            className="bg-slate-950 border border-slate-800 rounded-lg px-3 py-1.5 text-xs font-mono w-64 focus:outline-none focus:border-blue-500"
          />
          <button type="submit" className="px-3 py-1.5 bg-slate-800 hover:bg-slate-700 rounded-lg text-xs font-semibold flex items-center gap-1">
            <Search className="w-3.5 h-3.5" /> Look up
          </button>
        </form>
      </div>

      {(lookup || lookupError) && (
        <div className="text-xs bg-slate-950 border border-slate-800 rounded-lg px-3 py-2 flex flex-wrap items-center gap-2">
          {lookupError ? (
            <span className="text-red-300">{lookupError}</span>
          ) : lookup && lookup.owner ? (
            <>
              <span className="font-mono">{lookup.ip}</span>
              <span className="text-slate-500">→</span>
              <span className="font-semibold">{lookup.owner}</span>
              <TypeBadge type={lookup.kind} />
              {lookup.asn > 0 && <span className="text-slate-400">AS{lookup.asn}</span>}
              {lookup.country && <span className="text-slate-400">{lookup.country}</span>}
            </>
          ) : (
            lookup && <span className="text-slate-400"><span className="font-mono">{lookup.ip}</span>: not in the IP owner database.</span>
          )}
        </div>
      )}

      {db && !db.loaded && (
        <div className="flex items-center gap-2 text-sm text-amber-300 bg-amber-500/10 border border-amber-500/30 rounded-lg px-3 py-2">
          <AlertTriangle className="w-4 h-4 flex-shrink-0" />
          {db.installed
            ? 'The IP owner database is loading (about a minute after the backend starts). Owners appear when it is ready.'
            : 'The IP owner database is not installed, so owners are unknown. See ip_data/README.md.'}
        </div>
      )}

      {error && (
        <div className="flex items-center gap-2 text-sm text-red-300 bg-red-500/10 border border-red-500/30 rounded-lg px-3 py-2">
          <AlertCircle className="w-4 h-4 flex-shrink-0" /> {error}
        </div>
      )}

      {/* Filter by owner type */}
      <div className="flex flex-wrap gap-1.5">
        {[undefined, ...TYPES].map((t) => (
          <button
            key={t ?? 'all'}
            onClick={() => setType(t)}
            className={`px-2.5 py-1 rounded-lg text-[11px] font-semibold ${
              type === t ? 'bg-blue-600 text-white' : 'bg-slate-950 border border-slate-800 text-slate-400 hover:bg-slate-800'
            }`}
          >
            {t ?? 'All'}
          </button>
        ))}
        {loading && <Loader2 className="w-4 h-4 animate-spin text-slate-400 self-center ml-1" />}
      </div>

      {result && (
        <div className="border border-slate-800 rounded-lg overflow-hidden">
          <div className="max-h-96 overflow-auto">
            <table className="w-full text-xs">
              <thead className="text-slate-500 sticky top-0 bg-slate-900">
                <tr className="text-left">
                  <th className="px-3 py-2">Owner</th>
                  <th className="px-3 py-2">Type</th>
                  <th className="px-3 py-2">ASN</th>
                  <th className="px-3 py-2 text-right">Records</th>
                  <th className="px-3 py-2 text-right">Numbers</th>
                  <th className="px-3 py-2 text-right">IPs</th>
                  <th className="px-3 py-2">Busiest IPs</th>
                  <th className="px-3 py-2">Ports</th>
                </tr>
              </thead>
              <tbody>
                {result.owners.length === 0 && (
                  <tr>
                    <td colSpan={8} className="px-3 py-4 text-center text-slate-500">
                      No IPDR records{type ? ` to a ${type} network` : ''} in this case.
                    </td>
                  </tr>
                )}
                {result.owners.map((o) => (
                  <tr key={`${o.owner}:${o.owner_type}`} className="border-t border-slate-800 align-top hover:bg-slate-800/40">
                    <td className="px-3 py-2 font-semibold">
                      {o.owner}
                      {o.country && <span className="ml-1 text-[10px] text-slate-500 font-normal">{o.country}</span>}
                    </td>
                    <td className="px-3 py-2">
                      <TypeBadge type={o.owner_type} />
                    </td>
                    <td className="px-3 py-2 font-mono text-slate-400">{o.asns.map((a) => `AS${a}`).join(', ') || '—'}</td>
                    <td className="px-3 py-2 text-right font-mono">{n(o.records)}</td>
                    <td className="px-3 py-2 text-right font-mono">{n(o.numbers)}</td>
                    <td className="px-3 py-2 text-right font-mono">{n(o.addresses)}</td>
                    <td className="px-3 py-2 font-mono text-slate-400 max-w-xs">
                      <span title={o.top_addresses.join('\n')} className="block truncate">
                        {o.top_addresses.slice(0, 3).join(', ')}
                      </span>
                    </td>
                    <td className="px-3 py-2 font-mono text-slate-400">{o.top_ports.join(', ')}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {db?.loaded && (
            <div className="px-3 py-1.5 text-[11px] text-slate-500 bg-slate-950 border-t border-slate-800">
              Owners from {db.file} ({n(db.prefixes)} address blocks), loaded {fmtTs(db.loaded_at)}. Offline: nothing is looked up on the internet.
            </div>
          )}
        </div>
      )}
    </div>
  );
};
