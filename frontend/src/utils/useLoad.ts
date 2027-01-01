import { useCallback, useEffect, useRef, useState } from 'react';
import { messageOf } from './format';

/**
 * One request at a time: loading, error and result, where an answer that is no
 * longer wanted (another case, a newer search) is dropped.
 */
export function useLoad<T>(resetKey: unknown) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const latest = useRef(0);

  const run = useCallback(async (request: () => Promise<T>): Promise<void> => {
    const id = ++latest.current;
    setLoading(true);
    setError(null);
    try {
      const result = await request();
      if (id === latest.current) setData(result);
    } catch (err) {
      if (id === latest.current) {
        setData(null);
        setError(messageOf(err));
      }
    } finally {
      if (id === latest.current) setLoading(false);
    }
  }, []);

  // Another case: its results must never stay on screen
  useEffect(() => {
    latest.current += 1;
    setData(null);
    setError(null);
    setLoading(false);
  }, [resetKey]);

  return { data, error, loading, run };
}
