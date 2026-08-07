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
  selected,
}: EdgeProps) {
  const status = useStore((s) => s.telemetry[source]?.status ?? 'idle');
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

  return (
    <>
      <BaseEdge
        id={id}
        path={path}
        style={{
          stroke: selected ? 'var(--v-brand-hi)' : done ? 'color-mix(in srgb, var(--v-ok) 55%, var(--v-line-strong))' : 'var(--v-line-strong)',
          strokeWidth: selected ? 2.2 : 1.6,
          transition: 'stroke 200ms',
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
