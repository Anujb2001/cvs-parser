import React, { useState } from 'react';
import { Download, Search } from 'lucide-react';
import { getCounterparts, getRelayEvidence, resolveIp } from '../services/api';
import { Counterparts, IpResolution, RelayEvidence } from '../types/forensic';
import { downloadCsv, fmtTs, n } from '../utils/format';
import { useLoad } from '../utils/useLoad';
import { Busy, BUTTON, BUTTON_QUIET, ErrorNote, Field, INPUT, SimpleTable, Td, Warning } from './ui';

interface Props {
  caseId: string;
  refreshKey: number;
  /** App results exist: needed for the other parties and the relays. */
  analysed: boolean;
  onOpenNumber: (number: string) => void;
}

const NumberLink: React.FC<{ value: string; open: (v: string) => void }> = ({ value, open }) => (
  <button type="button" onClick={() => open(value)} className="font-mono text-sky-400 hover:underline">
    {value}
  </button>
);

/** Questions about IP addresses: whose was it, who was at the other end, which app was behind a relay. */
export const IpInvestigation: React.FC<Props> = ({ caseId, refreshKey, analysed, onOpenNumber }) => {
  const [ip, setIp] = useState('');
  const [port, setPort] = useState('');
  const [time, setTime] = useState('');
  const key = `${caseId}|${refreshKey}`;
  const owner = useLoad<IpResolution>(key);
  const parties = useLoad<Counterparts>(key);
  const relays = useLoad<RelayEvidence>(key);
  const r = owner.data;

  return (
    <div className="space-y-5 border-t border-slate-800 pt-4">
      <section className="space-y-3">
        <div>
          <h3 className="text-sm font-bold">Which number had this IP address?</h3>
          <p className="text-xs text-slate-400">
            Searches the IPDR and GPRS records of this case. A public IPv4 address is shared by many phones: only with the
            port and the exact time does it point to one number.
          </p>
        </div>
        <form
          onSubmit={(e) => {
            e.preventDefault();
            owner.run(() => resolveIp(caseId, ip, port, time));
          }}
          className="flex flex-wrap items-end gap-3"
        >
          <Field label="IP address">
            <input required className={`${INPUT} w-64 font-mono`} value={ip} onChange={(e) => setIp(e.target.value)} />
          </Field>
          <Field label="Port">
            <input type="number" min={1} max={65535} className={`${INPUT} w-24`} value={port} onChange={(e) => setPort(e.target.value)} />
          </Field>
          <Field label="Date and time (IST)">
            <input required type="datetime-local" step={1} className={INPUT} value={time} onChange={(e) => setTime(e.target.value)} />
          </Field>
          <button type="submit" disabled={!caseId || owner.loading} className={BUTTON}>
            <Search className="w-4 h-4" /> Find number
          </button>
        </form>
        {owner.loading && <Busy />}
        <ErrorNote text={owner.error} />
        {r && (
          <div className="space-y-2">
            <p className="text-xs text-slate-400">{r.explanation}</p>
            {r.certain && (
              <p className="text-sm text-emerald-300 bg-emerald-500/10 border border-emerald-500/30 rounded-lg px-3 py-2">
                One number of this case fits: <b className="font-mono">{r.matches[0].number}</b>
              </p>
            )}
            {r.note && <Warning>{r.note}</Warning>}
            <SimpleTable
              maxHeight="max-h-72"
              head={['Number', 'IMEI', 'Ports', 'Session', 'Away', 'Operator', 'Cell']}
              empty="No number of this case had this address at that time. Ask the operator that owns it."
            >
              {r.matches.map((m) => (
                <tr key={m.number}>
                  <Td>
                    <NumberLink value={m.number} open={onOpenNumber} />
                  </Td>
                  <Td className="font-mono text-slate-400">{m.imeis.join(', ') || '—'}</Td>
                  <Td className="font-mono">
                    {m.ports.slice(0, 5).join(', ')}
                    {m.ports.length > 5 && ` +${m.ports.length - 5}`}
                  </Td>
                  <Td className="text-slate-400">
                    {fmtTs(m.session_from)} – {fmtTs(m.session_to)}
                  </Td>
                  <Td>{n(m.seconds_away)} s</Td>
                  <Td>{m.operators.join(', ')}</Td>
                  <Td className="font-mono text-slate-400">{m.cells.join(', ')}</Td>
                </tr>
              ))}
            </SimpleTable>
          </div>
        )}
      </section>

      {analysed && (
        <section className="space-y-3">
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div>
              <h3 className="text-sm font-bold">The other party of direct calls</h3>
              <p className="text-xs text-slate-400 max-w-2xl">
                When a call runs from phone to phone, the destination is the other person's own IP address. Where it is not
                in this case, the list says what to ask the operator for.
              </p>
            </div>
            <button type="button" disabled={parties.loading} onClick={() => parties.run(() => getCounterparts(caseId))} className={BUTTON_QUIET}>
              Find other parties
            </button>
          </div>
          {parties.loading && <Busy />}
          <ErrorNote text={parties.error} />
          {parties.data && (
            <>
              <SimpleTable
                maxHeight="max-h-60"
                head={['Number', 'Other party', 'App', 'Connections', 'First – last seen', 'Address']}
                empty="No other party is a number of this case."
              >
                {parties.data.matched.map((m) => (
                  <tr key={m.number + m.other}>
                    <Td>
                      <NumberLink value={m.number} open={onOpenNumber} />
                    </Td>
                    <Td>
                      <NumberLink value={m.other} open={onOpenNumber} />
                    </Td>
                    <Td>{m.apps.join(', ')}</Td>
                    <Td className="font-mono">{n(m.connections)}</Td>
                    <Td className="text-slate-400">
                      {fmtTs(m.first_seen)} – {fmtTs(m.last_seen)}
                    </Td>
                    <Td className="font-mono text-slate-400">{m.addresses.join(', ')}</Td>
                  </tr>
                ))}
              </SimpleTable>
              <div className="flex items-center justify-between">
                <p className="text-xs text-slate-400">
                  Request list for operators: {n(parties.data.requests.length)}
                  {parties.data.requests_truncated && '+'} addresses
                </p>
                <button
                  type="button"
                  disabled={!parties.data.requests.length}
                  className={BUTTON_QUIET}
                  onClick={() =>
                    downloadCsv(
                      `ip_requests_${caseId}.csv`,
                      ['owner', 'public_ip', 'port', 'from_ist', 'to_ist', 'connections', 'numbers_of_this_case', 'apps'],
                      parties.data!.requests.map((q) => [q.owner, q.ip, q.port, q.time_from, q.time_to, q.connections, q.numbers.join(' '), q.apps.join(' / ')])
                    )
                  }
                >
                  <Download className="w-3.5 h-3.5" /> CSV
                </button>
              </div>
              <SimpleTable maxHeight="max-h-72" head={['Owner of the address', 'Public IP', 'Port', 'Time', 'Number in this case', 'App']}>
                {parties.data.requests.slice(0, 300).map((q) => (
                  <tr key={`${q.ip}:${q.port}`}>
                    <Td>{q.owner || 'not known'}</Td>
                    <Td className="font-mono">{q.ip}</Td>
                    <Td className="font-mono">{q.port}</Td>
                    <Td className="text-slate-400">
                      {fmtTs(q.time_from)} – {fmtTs(q.time_to)}
                    </Td>
                    <Td className="font-mono">{q.numbers.join(', ')}</Td>
                    <Td>{q.apps.join(', ')}</Td>
                  </tr>
                ))}
              </SimpleTable>
              {parties.data.requests.length > 300 && <p className="text-xs text-slate-500">Showing the first 300; the CSV has all.</p>}
            </>
          )}
        </section>
      )}

      {analysed && (
        <section className="space-y-3">
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div>
              <h3 className="text-sm font-bold">Cloudflare relay (141.101.90.x and similar): which app?</h3>
              <p className="text-xs text-slate-400 max-w-2xl">
                Several apps use this relay, so the address alone does not prove one. The last column shows which apps the
                same number used within 10 minutes: a hint, not proof.
              </p>
            </div>
            <button type="button" disabled={relays.loading} onClick={() => relays.run(() => getRelayEvidence(caseId))} className={BUTTON_QUIET}>
              Show relay use
            </button>
          </div>
          {relays.loading && <Busy />}
          <ErrorNote text={relays.error} />
          {relays.data && (
            <SimpleTable
              maxHeight="max-h-72"
              head={['Number', 'Connections', 'First – last seen', 'Relay address', 'Apps within 10 minutes']}
              empty="No number of this case used the relay."
            >
              {relays.data.numbers.map((x) => (
                <tr key={x.msisdn}>
                  <Td>
                    <NumberLink value={x.msisdn} open={onOpenNumber} />
                  </Td>
                  <Td className="font-mono">{n(x.connections)}</Td>
                  <Td className="text-slate-400">
                    {fmtTs(x.first_seen)} – {fmtTs(x.last_seen)}
                  </Td>
                  <Td className="font-mono text-slate-400">{x.addresses.join(', ')}</Td>
                  <Td>{x.nearby_apps.map((a) => `${a.app} (${a.connections})`).join(', ') || 'none'}</Td>
                </tr>
              ))}
            </SimpleTable>
          )}
        </section>
      )}
    </div>
  );
};
