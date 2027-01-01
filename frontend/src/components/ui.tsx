import React from 'react';
import { AlertCircle, AlertTriangle, Loader2 } from 'lucide-react';

/** Small pieces shared by the search screens. */

export const INPUT =
  'bg-slate-950 border border-slate-700 rounded-md px-2 py-1.5 text-sm text-slate-100 placeholder-slate-600 focus:outline-none focus:border-blue-500';
export const BUTTON =
  'px-3 py-1.5 rounded-md text-sm font-semibold bg-blue-600 hover:bg-blue-500 disabled:bg-slate-800 disabled:text-slate-500 flex items-center gap-1.5';
export const BUTTON_QUIET =
  'px-3 py-1.5 rounded-md text-xs font-semibold bg-slate-800 border border-slate-700 text-slate-300 hover:bg-slate-700 disabled:opacity-50 flex items-center gap-1.5';

export const Field: React.FC<{ label: string; children: React.ReactNode }> = ({ label, children }) => (
  <label className="flex flex-col gap-1 text-[11px] font-semibold text-slate-400">
    {label}
    {children}
  </label>
);

export const ErrorNote: React.FC<{ text: string | null }> = ({ text }) =>
  text ? (
    <div role="alert" className="flex items-start gap-2 text-sm text-red-300 bg-red-500/10 border border-red-500/30 rounded-lg px-3 py-2">
      <AlertCircle className="w-4 h-4 flex-shrink-0 mt-0.5" /> <span>{text}</span>
    </div>
  ) : null;

export const Warning: React.FC<{ children: React.ReactNode }> = ({ children }) => (
  <div className="flex items-start gap-2 text-sm text-amber-300 bg-amber-500/10 border border-amber-500/30 rounded-lg px-3 py-2">
    <AlertTriangle className="w-4 h-4 flex-shrink-0 mt-0.5" /> <div>{children}</div>
  </div>
);

export const Busy: React.FC<{ text?: string }> = ({ text = 'Searching…' }) => (
  <p className="flex items-center gap-2 text-sm text-slate-400">
    <Loader2 className="w-4 h-4 animate-spin" /> {text}
  </p>
);

interface TableProps {
  head: React.ReactNode[];
  children: React.ReactNode;
  empty?: string;
  maxHeight?: string;
}

export const SimpleTable: React.FC<TableProps> = ({ head, children, empty, maxHeight = 'max-h-96' }) => (
  <div className={`border border-slate-800 rounded-lg overflow-auto ${maxHeight}`}>
    <table className="w-full text-xs">
      <thead className="text-slate-500 sticky top-0 bg-slate-950 z-[1]">
        <tr className="text-left">
          {head.map((h, i) => (
            <th key={i} className="px-3 py-2 font-semibold whitespace-nowrap">
              {h}
            </th>
          ))}
        </tr>
      </thead>
      <tbody className="divide-y divide-slate-800 align-top">{children}</tbody>
    </table>
    {React.Children.count(children) === 0 && <p className="px-3 py-4 text-xs text-slate-500">{empty ?? 'Nothing found.'}</p>}
  </div>
);

export const Td: React.FC<React.TdHTMLAttributes<HTMLTableCellElement>> = ({ className = '', ...rest }) => (
  <td className={`px-3 py-2 ${className}`} {...rest} />
);
