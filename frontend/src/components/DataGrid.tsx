import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useVirtualizer } from '@tanstack/react-virtual';
import { AlertCircle, Loader2, Table } from 'lucide-react';
import { getResultPage } from '../services/api';
import { AgentQueryResult } from '../types/forensic';

const ROW_HEIGHT = 32;
const INDEX_WIDTH = 64;
const PAGE_SIZE = 1000;
/** Start fetching the next page when the view is this many rows from the end of what is loaded. */
const PREFETCH_ROWS = 300;
const MIN_WIDTH = 70;
const MAX_AUTO_WIDTH = 420;

function cellText(value: unknown): string {
  if (value === null || value === undefined) return '';
  if (typeof value === 'object') return JSON.stringify(value);
  return String(value);
}

/** Initial column widths from the header and a sample of values. */
function autoWidths(columns: string[], rows: any[][]): number[] {
  const sample = rows.slice(0, 200);
  return columns.map((col, i) => {
    const chars = Math.max(col.length + 2, ...sample.map((r) => cellText(r[i]).length));
    return Math.min(MAX_AUTO_WIDTH, Math.max(MIN_WIDTH, Math.round(chars * 7.2 + 24)));
  });
}

interface GridRowProps {
  row: any[];
  index: number;
  start: number;
  widths: number[];
  totalWidth: number;
}

/** One row. Memoised: while scrolling only rows that come into view render. */
const GridRow = React.memo<GridRowProps>(({ row, index, start, widths, totalWidth }) => (
  <div
    className={`absolute left-0 flex text-xs font-mono text-slate-300 border-b border-slate-800/50 hover:bg-slate-800/40 ${
      index % 2 ? 'bg-slate-900/40' : ''
    }`}
    style={{ top: 0, height: ROW_HEIGHT, width: totalWidth, transform: `translateY(${start}px)` }}
  >
    <div
      className="sticky left-0 z-[1] flex-none px-3 flex items-center text-slate-500 bg-slate-950 border-r border-slate-800"
      style={{ width: INDEX_WIDTH }}
    >
      {index + 1}
    </div>
    {widths.map((width, c) => {
      const text = cellText(row[c]);
      return (
        <div key={c} className="flex-none px-3 flex items-center min-w-0" style={{ width }} title={text}>
          {text === '' ? <span className="text-slate-700">—</span> : <span className="truncate">{text}</span>}
        </div>
      );
    })}
  </div>
));

interface DataGridProps {
  result: AgentQueryResult | null;
}

/**
 * Virtualised result grid: only the rows in view are in the DOM, so 50,000 rows
 * scroll as smoothly as 50. Further pages of a large result are fetched while
 * scrolling and kept, so scrolling back never refetches.
 */
export const DataGrid: React.FC<DataGridProps> = ({ result }) => {
  const scrollRef = useRef<HTMLDivElement>(null);
  // Loaded rows, tagged with the result they belong to: a new result shows its
  // own first page on the very first render, never the previous result's rows
  const [loaded, setLoaded] = useState<{ owner: AgentQueryResult | null; rows: any[][] }>({ owner: null, rows: [] });
  const rows = loaded.owner === result ? loaded.rows : result?.rows ?? [];
  const [widths, setWidths] = useState<number[]>([]);
  const [loadingMore, setLoadingMore] = useState(false);
  const [pageError, setPageError] = useState<string | null>(null);
  const loadingRef = useRef(false);
  const resultRef = useRef(result);

  // New result: start from its first page, at the top
  useEffect(() => {
    resultRef.current = result;
    setLoaded({ owner: result, rows: result?.rows ?? [] });
    setWidths(result ? autoWidths(result.columns, result.rows) : []);
    setPageError(null);
    loadingRef.current = false;
    setLoadingMore(false);
    if (scrollRef.current) scrollRef.current.scrollTop = 0;
  }, [result]);

  const total = result?.total_rows ?? rows.length;
  const hasMore = !!result?.query_id && rows.length < total;

  const virtualizer = useVirtualizer({
    count: rows.length,
    getScrollElement: () => scrollRef.current,
    estimateSize: () => ROW_HEIGHT,
    overscan: 20,
  });
  const items = virtualizer.getVirtualItems();
  const lastVisible = items.length ? items[items.length - 1].index : 0;

  const loadMore = useCallback(async () => {
    const current = resultRef.current;
    if (!current?.query_id || loadingRef.current) return;
    loadingRef.current = true;
    setLoadingMore(true);
    setPageError(null);
    try {
      const offset = rows.length;
      const page = await getResultPage(current.query_id, offset, PAGE_SIZE);
      // Ignore a page that arrives after a new query replaced this result
      setLoaded((prev) =>
        prev.owner === current && prev.rows.length === offset ? { owner: current, rows: [...prev.rows, ...page.rows] } : prev
      );
    } catch (err) {
      if (resultRef.current === current) setPageError(err instanceof Error ? err.message : String(err));
    } finally {
      if (resultRef.current === current) {
        loadingRef.current = false;
        setLoadingMore(false);
      }
    }
  }, [rows.length]);

  // Infinite scroll: fetch the next page as the end of the loaded rows comes near
  useEffect(() => {
    if (loaded.owner !== result) return; // first render of a new result
    if (hasMore && !pageError && lastVisible >= rows.length - PREFETCH_ROWS) loadMore();
  }, [loaded.owner, result, hasMore, pageError, lastVisible, rows.length, loadMore]);

  // Drag the right edge of a header to resize its column
  const startResize = (col: number, e: React.MouseEvent) => {
    e.preventDefault();
    const startX = e.clientX;
    const startWidth = widths[col];
    const onMove = (ev: MouseEvent) =>
      setWidths((w) => w.map((v, i) => (i === col ? Math.max(MIN_WIDTH, startWidth + ev.clientX - startX) : v)));
    const onUp = () => {
      window.removeEventListener('mousemove', onMove);
      window.removeEventListener('mouseup', onUp);
      document.body.style.cursor = '';
    };
    document.body.style.cursor = 'col-resize';
    window.addEventListener('mousemove', onMove);
    window.addEventListener('mouseup', onUp);
  };

  const totalWidth = useMemo(() => INDEX_WIDTH + widths.reduce((a, b) => a + b, 0), [widths]);

  if (!result || result.rows.length === 0) {
    return (
      <div className="flex flex-col items-center justify-center h-80 text-slate-500">
        <Table className="w-12 h-12 mb-3 stroke-1" />
        <p className="text-sm font-medium">
          {result ? 'The query returned no rows.' : 'No active search query results to display.'}
        </p>
        <p className="text-xs text-slate-600 mt-1">Upload telecom files or run a prompt above.</p>
      </div>
    );
  }

  return (
    <div className="space-y-2">
      {/* Fixed height: both scrollbars stay on screen however many rows there are */}
      <div
        ref={scrollRef}
        className="h-[600px] overflow-auto border border-slate-800 rounded-lg bg-slate-950/40"
        style={{ scrollbarColor: '#475569 #0f172a', scrollbarGutter: 'stable' }}
      >
        <div style={{ width: totalWidth, minWidth: '100%' }}>
          <div
            className="sticky top-0 z-10 flex bg-slate-950 border-b border-slate-800 text-[11px] text-slate-400 uppercase tracking-wider font-mono"
            style={{ height: ROW_HEIGHT + 4 }}
          >
            <div
              className="sticky left-0 z-[2] flex-none px-3 flex items-center text-slate-600 bg-slate-950 border-r border-slate-800"
              style={{ width: INDEX_WIDTH }}
            >
              #
            </div>
            {result.columns.map((col, i) => (
              <div
                key={i}
                className="relative flex-none px-3 flex items-center font-semibold"
                style={{ width: widths[i] }}
                title={col}
              >
                <span className="truncate">{col}</span>
                <span
                  onMouseDown={(e) => startResize(i, e)}
                  className="absolute right-0 top-1 bottom-1 w-1.5 cursor-col-resize border-r border-slate-700 hover:border-blue-500"
                />
              </div>
            ))}
          </div>

          <div className="relative" style={{ height: virtualizer.getTotalSize() }}>
            {items.map((item) => (
              <GridRow
                key={item.key}
                row={rows[item.index]}
                index={item.index}
                start={item.start}
                widths={widths}
                totalWidth={totalWidth}
              />
            ))}
          </div>
        </div>
      </div>

      <div className="flex items-center gap-3 text-xs text-slate-500">
        <span>
          {rows.length.toLocaleString()} of {total.toLocaleString()} rows loaded
          {result.columns.length > 0 && ` · ${result.columns.length} columns`}
        </span>
        {loadingMore && (
          <span className="flex items-center gap-1 text-slate-400">
            <Loader2 className="w-3 h-3 animate-spin" /> loading more…
          </span>
        )}
        {pageError && (
          <span className="flex items-center gap-1 text-red-400">
            <AlertCircle className="w-3 h-3" /> {pageError}
            {result.query_id && (
              <button onClick={() => setPageError(null)} className="ml-1 text-sky-400 hover:underline">
                Retry
              </button>
            )}
          </span>
        )}
        {result.truncated && (
          <span className="text-amber-400">
            Result capped at {total.toLocaleString()} rows: add filters (dates, numbers) to see everything.
          </span>
        )}
      </div>
    </div>
  );
};
