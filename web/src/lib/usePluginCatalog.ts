/**
 * One catalog fetch per session, shared by the shelf, the composer popover and the `+`
 * toolkit (ADR-0043 S3).
 *
 * Three surfaces render the same cards, and three independent requests would let them
 * disagree for a frame (one says «Установить», another «Использовать»). A module-level
 * cache plus an in-flight promise keeps a single answer.
 *
 * Failure is honest: `failed` is set and the caller draws a message instead of falling
 * back to a mock — the mock is exactly what this slice removes.
 */
import { useCallback, useEffect, useState } from 'react';
import { listPlugins, type PluginCardPayload } from '../api/client';
import { toPluginItems, type PluginItem } from './pluginCatalog';

type CatalogState = {
  items: PluginItem[];
  loading: boolean;
  failed: boolean;
};

let cached: PluginItem[] | null = null;
let inFlight: Promise<PluginCardPayload[]> | null = null;

function load(): Promise<PluginCardPayload[]> {
  if (inFlight) return inFlight;
  inFlight = listPlugins().finally(() => {
    inFlight = null;
  });
  return inFlight;
}

/** Test seam: forget the session cache (a new deployment needs a new catalog). */
export function resetPluginCatalogCache(): void {
  cached = null;
  inFlight = null;
}

function initialState(): CatalogState {
  return { items: cached ?? [], loading: cached === null, failed: false };
}

export function usePluginCatalog(): CatalogState & { reload: () => void } {
  const [state, setState] = useState<CatalogState>(initialState);
  /* Bumping the attempt re-runs the effect; state changes stay inside the async callback,
     which keeps the effect free of synchronous setState (react-hooks rule). */
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    if (cached !== null) return undefined;
    let alive = true;
    load()
      .then(cards => {
        cached = toPluginItems(cards);
        if (alive) setState({ items: cached, loading: false, failed: false });
      })
      .catch(() => {
        /* Не подменяем мок-витриной: пустой каталог + сообщение честнее установленного
           Gmail без OAuth. */
        if (alive) setState({ items: [], loading: false, failed: true });
      });
    return () => {
      alive = false;
    };
  }, [attempt]);

  const reload = useCallback(() => {
    cached = null;
    setState({ items: [], loading: true, failed: false });
    setAttempt(previous => previous + 1);
  }, []);

  /* Cache filled between mount and render (another surface fetched it): adopt it without
     a second request. Pure derivation, no effect. */
  const items = cached ?? state.items;
  return { items, loading: cached === null && state.loading, failed: state.failed, reload };
}
