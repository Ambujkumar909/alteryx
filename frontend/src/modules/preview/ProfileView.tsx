import { useEffect, useMemo, useState } from 'react';
import { Icon } from '../../shared/ui/Icon';
import { useStore } from '../../shared/store';
import type { Cell, DType, Table } from '../../shared/types';

interface Prof {
  name: string;
  type: DType;
  count: number;
  nulls: number;
  empties: number;
  distinct: number;
  min?: number;
  max?: number;
  mean?: number;
  top: { value: string; count: number }[];
  hist: number[];
}

export function ProfileView({ table, workflow, nodeId, anchor }: { table: Table; workflow?: unknown; nodeId?: string; anchor?: string }) {
  const backendReady = useStore((s) => s.backendReady);
  const ensureProfile = useStore((s) => s.ensureProfile);
  const [remote, setRemote] = useState<{ total: number; profs: Prof[] } | null>(null);
  const [loading, setLoading] = useState(false);

  // Full-dataset stats via the shared, cached ensureProfile (computed once per
  // data-version; re-opening the tab or re-running the same graph is instant).
  const sig = nodeId ? JSON.stringify(workflow) + nodeId + (anchor ?? '') : '';
  useEffect(() => {
    if (!backendReady || !nodeId) {
      setRemote(null);
      return;
    }
    let cancelled = false;
    setLoading(true);
    void ensureProfile(nodeId, anchor ?? 'output')
      .then((res) => {
        if (cancelled || !res) {
          if (!cancelled) setRemote(null);
          return;
        }
        setRemote({
          total: res.total,
          profs: res.columns.map((c) => ({
            name: c.name,
            type: c.type as DType,
            count: c.count,
            nulls: c.nulls,
            empties: c.empties,
            distinct: c.distinct,
            ...(c.min !== null ? { min: c.min } : {}),
            ...(c.max !== null ? { max: c.max } : {}),
            ...(c.mean !== null ? { mean: c.mean } : {}),
            top: c.top,
            hist: c.hist,
          })),
        });
      })
      .catch(() => {
        if (!cancelled) setRemote(null);
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [backendReady, sig]);

  const localProfiles = useMemo<Prof[]>(() => {
    const cap = Math.min(table.rows.length, 5000);
    return table.schema.map((s) => {
      const vals: Cell[] = [];
      for (let i = 0; i < cap; i++) vals.push(table.rows[i]![s.name] ?? null);
      const nulls = vals.filter((v) => v === null || v === undefined).length;
      const empties = vals.filter((v) => v !== null && v !== undefined && String(v).trim() === '').length;
      const nonNull = vals.filter((v) => v !== null && v !== '');
      const counts = new Map<string, number>();
      for (const v of nonNull) counts.set(String(v), (counts.get(String(v)) ?? 0) + 1);
      const top = [...counts.entries()].sort((a, b) => b[1] - a[1]).slice(0, 5).map(([value, count]) => ({ value, count }));
      const numeric = s.type === 'int' || s.type === 'float' || s.type === 'decimal';
      let min: number | undefined;
      let max: number | undefined;
      let mean: number | undefined;
      let hist: number[] = [];
      if (numeric) {
        const nums = nonNull.map(Number).filter((n) => !Number.isNaN(n));
        if (nums.length) {
          min = nums[0]!;
          max = nums[0]!;
          for (let k = 1; k < nums.length; k++) {
            if (nums[k]! < min) min = nums[k]!;
            if (nums[k]! > max) max = nums[k]!;
          }
          mean = nums.reduce((a, b) => a + b, 0) / nums.length;
          const bins = 16;
          hist = new Array(bins).fill(0);
          const span = max - min || 1;
          for (const n of nums) {
            const idx = Math.min(bins - 1, Math.floor(((n - min) / span) * bins));
            hist[idx]!++;
          }
        }
      }
      return {
        name: s.name,
        type: s.type,
        count: cap,
        nulls,
        empties,
        distinct: counts.size,
        ...(min !== undefined ? { min } : {}),
        ...(max !== undefined ? { max } : {}),
        ...(mean !== undefined ? { mean } : {}),
        top,
        hist,
      };
    });
  }, [table]);

  const profiles = remote?.profs ?? localProfiles;
  const sampled = !remote;
  const scopeRows = remote?.total ?? Math.min(table.rows.length, 5000);

  if (profiles.length === 0) {
    return (
      <div className="v-grid-empty">
        <Icon name="ChartBar" size={26} />
        <p>No data to profile yet.</p>
      </div>
    );
  }

  return (
    <div className="v-profile">
      <div className={`v-prof-scope ${sampled ? 'sampled' : 'full'}`}>
        {loading ? (
          <><Icon name="LoaderCircle" size={12} className="v-src-spin" /> Profiling full dataset…</>
        ) : sampled ? (
          <><Icon name="TriangleAlert" size={12} /> Stats from a {scopeRows.toLocaleString()}-row sample (engine offline)</>
        ) : (
          <><Icon name="CheckCircle2" size={12} /> Full dataset · {scopeRows.toLocaleString()} rows — real distinct &amp; totals</>
        )}
      </div>
      {profiles.map((p) => {
        const nullPct = p.count ? Math.round((p.nulls / p.count) * 100) : 0;
        const maxHist = Math.max(1, ...p.hist);
        const maxTop = Math.max(1, ...p.top.map((t) => t.count));
        const numeric = p.hist.length > 0;
        return (
          <div className="v-prof-card" key={p.name}>
            <div className="v-prof-head">
              <span className={`v-type-badge t-${p.type}`}>{p.type}</span>
              <span className="v-prof-name" title={p.name}>
                {p.name}
              </span>
            </div>
            {(() => {
              const okPct = p.count ? Math.max(0, 100 - (p.nulls + p.empties) / p.count * 100) : 100;
              const emptyPct = p.count ? (p.empties / p.count) * 100 : 0;
              const nPct = p.count ? (p.nulls / p.count) * 100 : 0;
              return (
                <div className="v-prof-quality" title={`${okPct.toFixed(0)}% ok · ${emptyPct.toFixed(0)}% empty · ${nPct.toFixed(0)}% null`}>
                  <span className="ok" style={{ width: `${okPct}%` }} />
                  <span className="empty" style={{ width: `${emptyPct}%` }} />
                  <span className="null" style={{ width: `${nPct}%` }} />
                </div>
              );
            })()}
            <div className="v-prof-stats">
              <span>
                <b className="num">{p.distinct}</b> distinct
              </span>
              <span className={nullPct > 0 ? 'warn' : ''}>
                <b className="num">{nullPct}%</b> null
              </span>
            </div>
            {numeric ? (
              <>
                <div className="v-prof-hist">
                  {p.hist.map((h, i) => (
                    <span key={i} style={{ height: `${(h / maxHist) * 100}%` }} title={`${h}`} />
                  ))}
                </div>
                <div className="v-prof-range num">
                  <span>{fmtNum(p.min)}</span>
                  <span className="mid">μ {fmtNum(p.mean)}</span>
                  <span>{fmtNum(p.max)}</span>
                </div>
              </>
            ) : (
              <div className="v-prof-top">
                {p.top.map((t) => (
                  <div className="v-prof-top-row" key={t.value} title={`${t.value}: ${t.count}`}>
                    <span className="v-prof-top-label">{t.value || '∅'}</span>
                    <span className="v-prof-top-bar">
                      <span style={{ width: `${(t.count / maxTop) * 100}%` }} />
                    </span>
                    <span className="v-prof-top-count num">{t.count}</span>
                  </div>
                ))}
              </div>
            )}
          </div>
        );
      })}
    </div>
  );
}

function fmtNum(n?: number): string {
  if (n === undefined) return '–';
  if (Math.abs(n) >= 1000) return n.toLocaleString(undefined, { maximumFractionDigits: 0 });
  return n.toLocaleString(undefined, { maximumFractionDigits: 2 });
}
