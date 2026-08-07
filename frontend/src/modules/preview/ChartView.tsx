import { useEffect, useState } from 'react';
import { Icon } from '../../shared/ui/Icon';
import { useStore } from '../../shared/store';
import { chartSvg } from '../../shared/api';
import type { Table } from '../../shared/types';
import { DataGrid } from './DataGrid';

interface Cfg {
  type?: string;
  x?: string;
  y?: string;
  title?: string;
}

/** Chart preview — fetches the SVG from the SAME server engine that renders
 *  reports (23 chart types), so the preview always matches the report output. */
export function ChartView({ table, cfg, nodeId, anchor }: { table: Table; cfg: Cfg; nodeId?: string; anchor?: string }) {
  const workflow = useStore((s) => s.workflow);
  const backendReady = useStore((s) => s.backendReady);
  const [showData, setShowData] = useState(false);
  const [svg, setSvg] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  const sig = JSON.stringify(workflow.nodes) + JSON.stringify(workflow.edges) + (nodeId ?? '');
  useEffect(() => {
    if (!backendReady || !nodeId) {
      setSvg(null);
      return;
    }
    let cancelled = false;
    setLoading(true);
    setError(null);
    chartSvg(workflow, nodeId)
      .then((r) => {
        if (!cancelled) setSvg(r.svg);
      })
      .catch((e) => {
        if (!cancelled) {
          setSvg(null);
          setError(e instanceof Error ? e.message : 'Chart failed');
        }
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [backendReady, sig]);

  if (showData) {
    return (
      <div className="v-chartview">
        <Bar onToggle={() => setShowData(false)} showing="data" title={cfg.title} />
        <div className="v-chartview-grid"><DataGrid table={table} nodeId={nodeId} anchor={anchor} /></div>
      </div>
    );
  }

  return (
    <div className="v-chartview">
      <Bar
        onToggle={() => setShowData(true)}
        showing="chart"
        title={cfg.title}
        meta={`${cfg.type ?? 'bar'}${cfg.x ? ` · ${cfg.x}` : ''}${cfg.y ? ` × ${cfg.y}` : ''}`}
      />
      {loading && (
        <div className="v-grid-empty">
          <Icon name="LoaderCircle" size={24} className="spin" />
          <p>Drawing chart…</p>
        </div>
      )}
      {!loading && error && (
        <div className="v-grid-empty">
          <Icon name="CircleAlert" size={24} />
          <p>{error}</p>
        </div>
      )}
      {!loading && !error && svg && (
        // SVG comes from our own backend chart engine (trusted, self-generated)
        <div className="v-chartview-svg" dangerouslySetInnerHTML={{ __html: svg }} />
      )}
      {!loading && !error && !svg && (
        <div className="v-grid-empty">
          <Icon name="ChartColumn" size={26} />
          <p>Connect an input and pick X / Y columns in the Chart configuration.</p>
        </div>
      )}
    </div>
  );
}

function Bar({ onToggle, showing, title, meta }: { onToggle: () => void; showing: 'chart' | 'data'; title?: string; meta?: string }) {
  return (
    <div className="v-chartview-bar">
      <span className="v-chartview-title">
        <Icon name="ChartColumn" size={13} /> {title || 'Chart preview'}
        {meta && <span className="v-chartview-meta"> · {meta}</span>}
      </span>
      <button className="v-btn sm ghost" onClick={onToggle}>
        <Icon name={showing === 'chart' ? 'Table' : 'ChartColumn'} size={13} /> {showing === 'chart' ? 'View data' : 'View chart'}
      </button>
    </div>
  );
}
