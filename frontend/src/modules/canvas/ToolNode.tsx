import { memo } from 'react';
import { Handle, Position, type NodeProps } from '@xyflow/react';
import { Icon } from '../../shared/ui/Icon';
import { getTool, categoryColorVar } from '../../shared/registry';
import { useStore } from '../../shared/store';
import type { Anchor, NodeStatus, ToolMeta } from '../../shared/types';

const anchorTone = (a: Anchor): string => {
  switch (a.tone) {
    case 'true':
      return 'var(--v-ok)';
    case 'false':
    case 'error':
      return 'var(--v-err)';
    case 'left':
      return 'var(--cat-join)';
    case 'right':
      return 'var(--cat-transform)';
    default:
      return '';
  }
};

// vertical distribution of handles along a node side
const handleTop = (i: number, n: number): string => {
  if (n === 1) return '50%';
  const pad = 26;
  const span = 100 - (pad * 2) / 0.62; // approximate, refined via style
  return `calc(${pad}px + ${(i / (n - 1)) * span}%)`;
};

function statusRing(status: NodeStatus): string {
  switch (status) {
    case 'running':
      return 'var(--v-brand)';
    case 'done':
      return 'var(--v-ok)';
    case 'error':
      return 'var(--v-err)';
    default:
      return 'transparent';
  }
}

export const ToolNode = memo(function ToolNode({ id, selected }: NodeProps) {
  const node = useStore((s) => s.workflow.nodes.find((n) => n.id === id));
  const tel = useStore((s) => s.telemetry[id]);
  const setPreview = useStore((s) => s.setPreview);
  const updateConfig = useStore((s) => s.updateConfig);
  const setDisabled = useStore((s) => s.setDisabled);
  if (!node) return null;
  // NEVER return null for an unknown toolId: a null node mounts 0×0 with no
  // handles and React Flow silently drops every edge touching it — one missing
  // registry entry would disconnect the graph around it.
  const tool = getTool(node.toolId) ?? {
    ...(getTool('velocity.placeholder') as ToolMeta),
    toolId: node.toolId,
    name: node.toolId.replace(/^velocity\./, ''),
  };

  const color = `var(${categoryColorVar(tool.category)})`;
  const status = tel?.status ?? 'idle';
  const isComment = tool.toolId === 'velocity.comment';

  if (isComment) {
    // An imported Alteryx TextBox is a SIZED annotation panel with its own fill —
    // rendering it as a small pill made 35 notes look like orphaned tools.
    const cw = Number(node.config.width) || 0;
    const ch = Number(node.config.height) || 0;
    const sized = cw > 0 && ch > 0;
    return (
      <div
        className={`v-node-comment${sized ? ' panel' : ''} ${selected ? 'sel' : ''}`}
        style={
          sized
            ? {
                width: cw,
                height: ch,
                ['--nfill' as string]: String(node.config.fill ?? 'transparent'),
                fontSize: node.config.fontSize ? `${Number(node.config.fontSize) * 1.33}px` : undefined,
              }
            : undefined
        }
      >
        {!sized && <Icon name="MessageSquare" size={13} />}
        <span>{String(node.config.text ?? 'Note…')}</span>
      </div>
    );
  }

  // An Alteryx Tool Container is a sized GROUP that frames the tools inside it,
  // not a tool in the flow — rendering it as a normal node put a small box on top
  // of the group it was supposed to surround.
  if (tool.toolId === 'velocity.container') {
    const w = Number(node.config.width) || 320;
    const folded = Boolean(node.config.folded);
    const h = folded ? 30 : Number(node.config.height) || 180;
    const off = node.config.disabled ? ' off' : '';
    return (
      <div
        className={`v-node-container${off} ${selected ? 'sel' : ''}`}
        style={{
          width: w,
          height: h,
          ['--cfill' as string]: String(node.config.fill ?? 'transparent'),
          ['--cborder' as string]: String(node.config.border ?? 'var(--v-line-strong)'),
        }}
      >
        <span className="v-node-container-cap">
          <input
            type="checkbox"
            className="nodrag"
            title={node.config.disabled ? 'Enable container' : 'Disable container'}
            checked={!node.config.disabled}
            onChange={(e) => setDisabled(id, !e.target.checked)}
          />
          {String(node.config.label ?? '') || 'Container'}
          {node.config.disabled ? <em> · disabled</em> : null}
          <button
            className="nodrag v-node-container-fold"
            title={folded ? 'Expand container' : 'Collapse container'}
            onClick={() => updateConfig(id, { folded: !folded })}
          >
            <Icon name={folded ? 'ChevronDown' : 'ChevronUp'} size={12} />
          </button>
        </span>
      </div>
    );
  }

  const inputs = tool.inputs;
  const outputs = tool.outputs;

  return (
    <div
      className={`v-node status-${status} ${selected ? 'sel' : ''}${node.config.disabled ? ' off' : ''}`}
      style={{ ['--nc' as string]: color, ['--ring' as string]: statusRing(status) }}
      onDoubleClick={() => outputs.length && setPreview(id, outputs[0]!.name)}
    >
      {/* input handles */}
      {inputs.map((a, i) => (
        <div key={`in-${a.name}`} className="v-port v-port-in" style={{ top: handleTop(i, inputs.length) }}>
          <Handle
            id={a.name}
            type="target"
            position={Position.Left}
            className="v-handle"
            style={anchorTone(a) ? { background: anchorTone(a), borderColor: anchorTone(a) } : {}}
          />
          {inputs.length > 1 && <span className="v-port-label in">{a.label}</span>}
        </div>
      ))}

      {/* card body */}
      <div className="v-node-head">
        <span className="v-node-ico" style={{ color }}>
          <Icon name={tool.icon} size={16} strokeWidth={2} />
        </span>
        <span className="v-node-title">{node.label ?? tool.name}</span>
        {node.config.cacheRun ? <span className="v-node-cached" title="Cached (Cache and Run)"><Icon name="DatabaseZap" size={11} /></span> : null}
        <StatusGlyph status={status} progress={tel?.progress ?? 0} />
      </div>

      <div className="v-node-body">
        {status === 'idle' || status === 'queued' ? (
          <span className="v-node-sub">{configSummary(tool.toolId, node.config)}</span>
        ) : (
          <div className="v-node-metrics">
            <span className="v-metric">
              <b className="num">{fmt(tel?.rowsOut ?? 0)}</b> rows
            </span>
            {status === 'done' && (
              <span className="v-metric dim">
                <Icon name="Zap" size={10} /> {fmt(tel?.throughput ?? 0)}/s
              </span>
            )}
            {status === 'error' && <span className="v-metric err">error</span>}
          </div>
        )}
      </div>

      {/* running progress bar */}
      {status === 'running' && (
        <div className="v-node-progress">
          <span style={{ width: `${(tel?.progress ?? 0) * 100}%` }} />
        </div>
      )}

      {/* output handles */}
      {outputs.map((a, i) => (
        <div key={`out-${a.name}`} className="v-port v-port-out" style={{ top: handleTop(i, outputs.length) }}>
          {outputs.length > 1 && (
            <span className="v-port-label out" style={anchorTone(a) ? { color: anchorTone(a) } : {}}>
              {a.label}
            </span>
          )}
          <Handle
            id={a.name}
            type="source"
            position={Position.Right}
            className="v-handle"
            style={anchorTone(a) ? { background: anchorTone(a), borderColor: anchorTone(a) } : {}}
          />
        </div>
      ))}
    </div>
  );
});

function StatusGlyph({ status, progress }: { status: NodeStatus; progress: number }) {
  if (status === 'done') return <Icon name="Check" size={13} className="v-glyph ok" />;
  if (status === 'error') return <Icon name="X" size={13} className="v-glyph err" />;
  if (status === 'queued') return <span className="v-glyph-dot queued" />;
  if (status === 'running') {
    const r = 7;
    const c = 2 * Math.PI * r;
    return (
      <svg className="v-glyph-ring" width="18" height="18" viewBox="0 0 18 18">
        <circle cx="9" cy="9" r={r} fill="none" stroke="var(--v-line-strong)" strokeWidth="2" />
        <circle
          cx="9"
          cy="9"
          r={r}
          fill="none"
          stroke="var(--v-brand)"
          strokeWidth="2"
          strokeLinecap="round"
          strokeDasharray={c}
          strokeDashoffset={c * (1 - progress)}
          transform="rotate(-90 9 9)"
          style={{ transition: 'stroke-dashoffset 120ms linear' }}
        />
      </svg>
    );
  }
  return null;
}

function fmt(n: number): string {
  if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(1)}M`;
  if (n >= 10_000) return `${(n / 1000).toFixed(0)}k`;
  if (n >= 1000) return `${(n / 1000).toFixed(1)}k`;
  return n.toLocaleString();
}

function configSummary(toolId: string, cfg: Record<string, unknown>): string {
  switch (toolId) {
    case 'velocity.input':
      return String(cfg.source ?? 'no source');
    case 'velocity.placeholder':
      return String(cfg.originalTool ?? cfg.originalPlugin ?? 'untranslated tool');
    case 'velocity.filter':
      return cfg.mode === 'basic' ? `${cfg.column ?? '?'} ${cfg.op ?? ''} ${cfg.value ?? ''}` : String(cfg.expression ?? 'no filter');
    case 'velocity.formula':
      return `${cfg.target ?? 'field'} = …`;
    case 'velocity.summarize': {
      const g = (cfg.groupBy as string[])?.join(', ') || 'all';
      return `group by ${g}`;
    }
    case 'velocity.sort':
      return `${cfg.column ?? '?'} ${cfg.dir ?? ''}`;
    case 'velocity.select':
      return (cfg.keep as string[])?.length ? `${(cfg.keep as string[]).length} cols` : 'all cols';
    case 'velocity.join':
      return `${cfg.leftKey ?? '?'} = ${cfg.rightKey ?? '?'}`;
    default:
      return getTool(toolId)?.blurb.slice(0, 42) ?? '';
  }
}
