/* =========================================================================
   DATASET STORE — preloads real bundled datasets into memory so the engine's
   Input tool can serve them synchronously. Files live in /public/data/*.json.
   ========================================================================= */

import type { Table } from './types';

const STORE = new Map<string, Table>();

/** Registry of selectable sources -> file (real) or null (generated). */
export interface SourceDef {
  id: string;
  label: string;
  file: string | null;
  rows: string;
  real: boolean;
}

export const SOURCES: SourceDef[] = [
  { id: 'superstore', label: 'Superstore Sales', file: '/data/superstore.json', rows: '9,800', real: true },
  { id: 'apple_pricing', label: 'Apple Product Pricing', file: '/data/apple_pricing.json', rows: '6,000', real: true },
];

let loaded = false;
let loadingPromise: Promise<void> | null = null;

export function datasetsReady(): boolean {
  return loaded;
}

/** Fetch & cache all file-backed datasets. Safe to call repeatedly. */
export function loadBundledDatasets(): Promise<void> {
  if (loadingPromise) return loadingPromise;
  loadingPromise = (async () => {
    await Promise.all(
      SOURCES.filter((s) => s.file).map(async (s) => {
        try {
          const res = await fetch(s.file!);
          if (!res.ok) throw new Error(String(res.status));
          const data = (await res.json()) as Table;
          STORE.set(s.id, data);
        } catch (err) {
          // leave missing; engine falls back to synthetic
          console.warn(`Velocity: failed to load dataset ${s.id}`, err);
        }
      }),
    );
    loaded = true;
  })();
  return loadingPromise;
}

export function getRealDataset(name: string): Table | undefined {
  return STORE.get(name);
}
