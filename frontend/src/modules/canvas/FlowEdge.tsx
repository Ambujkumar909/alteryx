import { memo } from 'react';
import { BaseEdge, getBezierPath, type EdgeProps } from '@xyflow/react';
import { useStore } from '../../shared/store';

/** Custom edge: a calm hairline at rest; during a run the SOURCE node's
 *  activity drives an animated gradient "velocity streak" flowing to the target. */
export const FlowEdge = memo(function FlowEdge({
  id,
  sourceX,
  sourceY,
  targetX,
  targetY,
  sourcePosition,
  targetPosition,
  source,
  target,
  selected,
  data,
}: EdgeProps) {
  const status = useStore((s) => s.telemetry[source]?.status ?? 'idle');
  const endSelected = useStore((s) => s.selectedNodeId === source || s.selectedNodeId === target);
  const [path] = getBezierPath({
    sourceX,
    sourceY,
    sourcePosition,
    targetX,
    targetY,
    targetPosition,
    curvature: 0.35,
  });

  const flowing = status === 'running';
  const done = status === 'done';

  // Wireless connection: two short stubs until either end is selected (Designer).
  if (data?.wireless && !selected && !endSelected) {
    const stub = (x: number, y: number, dx: number) => (
      <g>
        <line x1={x} y1={y} x2={x + dx} y2={y} stroke="var(--v-edge)" strokeWidth={2} />
        <circle cx={x + dx} cy={y} r={3} fill="var(--v-edge)" />
      </g>
    );
    return (
      <>
        <BaseEdge id={id} path={path} style={{ stroke: 'transparent', strokeWidth: 8 }} />
        {stub(sourceX, sourceY, 14)}
        {stub(targetX, targetY, -14)}
      </>
    );
  }

  return (
    <>
      <BaseEdge
        id={id}
        path={path}
        style={{
          stroke: selected ? 'var(--v-brand-hi)' : done ? 'color-mix(in srgb, var(--v-ok) 55%, var(--v-edge))' : 'var(--v-edge)',
          strokeWidth: selected ? 2.6 : 2,
          transition: 'stroke 200ms',
          ...(data?.wireless ? { strokeDasharray: '4 4' } : {}),
        }}
      />
      {flowing && (
        <path
          d={path}
          fill="none"
          stroke="url(#v-edge-grad)"
          strokeWidth={2.4}
          strokeLinecap="round"
          strokeDasharray="7 11"
          style={{ animation: 'v-dash-flow 0.55s linear infinite', filter: 'drop-shadow(0 0 3px var(--v-brand-glow))' }}
        />
      )}
      {done && (
        <path d={path} fill="none" stroke="var(--v-ok)" strokeWidth={1.6} opacity={0.25} />
      )}
    </>
  );
});
