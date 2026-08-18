import { useCallback, useEffect, useRef, useState } from 'react';
import { Icon } from '../../shared/ui/Icon';
import { useStore } from '../../shared/store';
import { getTool } from '../../shared/registry';
import { EMPTY_TABLE, type Table } from '../../shared/types';
import { DataGrid } from './DataGrid';
import { ChartView } from './ChartView';
import { MessagesView } from './MessagesView';
import { ProfileView } from './ProfileView';
import './preview.css';

/** The dock never shrinks the canvas below this — the canvas is the workspace. */
const MIN_CANVAS = 240;
/** Below this the dock's tabs and grid have no room to be useful. */
const MIN_DOCK = 150;

export function BottomDock() {
  const open = useStore((s) => s.bottomOpen);
  const toggle = useStore((s) => s.toggleBottom);
  const tab = useStore((s) => s.bottomTab);
  const setTab = useStore((s) => s.setBottomTab);
  const preview = useStore((s) => s.preview);
  const setPreview = useStore((s) => s.setPreview);
  const workflow = useStore((s) => s.workflow);
  const messages = useStore((s) => s.messages);
  const runStats = useStore((s) => s.runStats);
  const running = useStore((s) => s.running);
  const previewResult = useStore((s) => s.previewResult);
  const previewLoading = useStore((s) => s.previewLoading);

  // The canvas is the workspace, so the dock is sized RELATIVE to the viewport
  // and may never squeeze the canvas below MIN_CANVAS. A fixed 280px dock left
  // only 154px of canvas on a 609px-tall window — a quarter of the screen for the
  // thing the user actually works in.
  const [height, setHeight] = useState(() =>
    Math.round(Math.min(340, Math.max(MIN_DOCK, window.innerHeight * 0.32))),
  );
  const dragRef = useRef<{ startY: number; startH: number } | null>(null);
  const dockRef = useRef<HTMLDivElement>(null);

  /** Tallest the dock may be without starving the canvas. */
  const maxHeight = useCallback(() => {
    const col = dockRef.current?.parentElement;
    const avail = col?.clientHeight ?? window.innerHeight;
    return Math.max(MIN_DOCK, avail - MIN_CANVAS);
  }, []);

  // Re-clamp whenever the window changes: shrinking it must shrink the dock, not
  // the canvas.
  useEffect(() => {
    const clamp = () => setHeight((h) => Math.min(h, maxHeight()));
    clamp();
    window.addEventListener('resize', clamp);
    return () => window.removeEventListener('resize', clamp);
  }, [maxHeight]);

  const onDragStart = useCallback(
    (e: React.MouseEvent) => {
      dragRef.current = { startY: e.clientY, startH: height };
      const onMove = (ev: MouseEvent) => {
        if (!dragRef.current) return;
        const dy = dragRef.current.startY - ev.clientY;
        setHeight(Math.max(MIN_DOCK, Math.min(maxHeight(), dragRef.current.startH + dy)));
      };
      const onUp = () => {
        dragRef.current = null;
        window.removeEventListener('mousemove', onMove);
        window.removeEventListener('mouseup', onUp);
      };
      window.addEventListener('mousemove', onMove);
      window.addEventListener('mouseup', onUp);
    },
    [height, maxHeight],
  );

  const previewNode = preview ? workflow.nodes.find((n) => n.id === preview.nodeId) : undefined;
  const previewTool = previewNode ? getTool(previewNode.toolId) : undefined;

  const table: Table = previewResult ?? EMPTY_TABLE;
  const totalRows = previewResult?.total ?? table.rows.length;

  // Re-fetch the preview (debounced) whenever the workflow definition changes.
  const wfSig = JSON.stringify(workflow.nodes) + JSON.stringify(workflow.edges);
  useEffect(() => {
    if (!preview) return;
    const t = setTimeout(() => setPreview(preview.nodeId, preview.anchor), 250);
    return () => clearTimeout(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [wfSig]);

  const errorCount = messages.filter((m) => m.level === 'error').length;
  const warnCount = messages.filter((m) => m.level === 'warn').length;

  if (!open) {
    return (
      <div className="v-dock-collapsed" onClick={toggle}>
        <Icon name="PanelBottomOpen" size={14} />
        <span>Results</span>
        {runStats && <span className="v-dock-badge">{runStats.totalRows.toLocaleString()} rows</span>}
        {errorCount > 0 && <span className="v-dock-badge err">{errorCount} errors</span>}
      </div>
    );
  }

  return (
    <div className="v-dock" ref={dockRef} style={{ height }}>
      <div className="v-dock-resize" onMouseDown={onDragStart} />
      <div className="v-dock-bar">
        <div className="v-dock-tabs">
          <button className={`v-dock-tab ${tab === 'results' ? 'active' : ''}`} onClick={() => setTab('results')}>
            <Icon name="Table2" size={13} /> Results
          </button>
          <button className={`v-dock-tab ${tab === 'profile' ? 'active' : ''}`} onClick={() => setTab('profile')}>
            <Icon name="ChartBar" size={13} /> Profile
          </button>
          <button className={`v-dock-tab ${tab === 'messages' ? 'active' : ''}`} onClick={() => setTab('messages')}>
            <Icon name="ScrollText" size={13} /> Messages
            {errorCount > 0 && <span className="v-tab-count err">{errorCount}</span>}
            {errorCount === 0 && warnCount > 0 && <span className="v-tab-count warn">{warnCount}</span>}
          </button>
        </div>

        {tab === 'results' && previewTool && previewNode && (
          <div className="v-dock-target">
            <span className="v-dock-target-name">
              <Icon name={previewTool.icon} size={12} /> {previewNode.label ?? previewTool.name}
            </span>
            {previewTool.outputs.length > 1 && (
              <div className="v-dock-anchors">
                {previewTool.outputs.map((a) => (
                  <button
                    key={a.name}
                    className={`v-anchor-pill ${preview?.anchor === a.name ? 'active' : ''}`}
                    onClick={() => setPreview(previewNode.id, a.name)}
                  >
                    {a.label}
                  </button>
                ))}
              </div>
            )}
            <span className="v-dock-rowcount num">
              {previewLoading ? '…' : totalRows.toLocaleString()} rows × {table.schema.length} cols
            </span>
          </div>
        )}

        <div className="v-dock-actions">
          {runStats && (
            <span className="v-dock-stat" title="Last run">
              <Icon name="Zap" size={12} /> {runStats.peakThroughput.toLocaleString()} rows/s · {runStats.totalMs}ms
            </span>
          )}
          {running && (
            <span className="v-dock-stat running">
              <Icon name="LoaderCircle" size={12} className="spin" /> running
            </span>
          )}
          <button className="v-btn icon ghost" onClick={toggle} title="Collapse">
            <Icon name="PanelBottomClose" size={15} />
          </button>
        </div>
      </div>

      <div className="v-dock-body">
        {tab === 'results' &&
          (preview ? (
            previewLoading && table.rows.length === 0 ? (
              <div className="v-grid-empty">
                <Icon name="LoaderCircle" size={24} className="spin" />
                <p>Streaming from the engine…</p>
              </div>
            ) : previewNode && ['velocity.chart', 'velocity.scatterplot'].includes(previewNode.toolId) ? (
              <ChartView table={table} cfg={previewNode.config} nodeId={preview?.nodeId} anchor={preview?.anchor} />
            ) : (
              <DataGrid table={table} nodeId={preview?.nodeId} anchor={preview?.anchor} />
            )
          ) : (
            <ResultsHint />
          ))}
        {tab === 'profile' && <ProfileView table={table} workflow={workflow} nodeId={preview?.nodeId} anchor={preview?.anchor} />}
        {tab === 'messages' && <MessagesView messages={messages} />}
      </div>
    </div>
  );
}

function ResultsHint() {
  const run = useStore((s) => s.run);
  const addNode = useStore((s) => s.addNode);
  const hasNodes = useStore((s) => s.workflow.nodes.length > 0);
  return (
    <div className="v-grid-empty">
      <Icon name="MousePointerClick" size={26} />
      <p>Double-click any node (or its preview icon) to inspect its output here.</p>
      <div style={{ display: 'flex', gap: 8, marginTop: 6 }}>
        {hasNodes ? (
          <button className="v-btn" onClick={() => void run()}>
            <Icon name="Play" size={13} /> Run workflow
          </button>
        ) : (
          <button className="v-btn" onClick={() => addNode('velocity.input', 320, 240)}>
            <Icon name="Database" size={13} /> Add Input Data
          </button>
        )}
      </div>
    </div>
  );
}
