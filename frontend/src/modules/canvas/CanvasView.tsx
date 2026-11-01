import { useCallback, useEffect, useRef } from 'react';
import {
  ReactFlow,
  Background,
  BackgroundVariant,
  Controls,
  MiniMap,
  SelectionMode,
  useNodesState,
  useEdgesState,
  useReactFlow,
  type Node as RFNode,
  type Edge as RFEdge,
  type Connection,
  type NodeChange,
  type NodeMouseHandler,
} from '@xyflow/react';
import { ToolNode } from './ToolNode';
import { FlowEdge } from './FlowEdge';
import { CanvasOverlay } from './CanvasOverlay';
import { containedIds, useStore } from '../../shared/store';
import { useTheme } from '../../shared/theme';
import { getTool, categoryColorVar } from '../../shared/registry';
import { undo, redo, copyNodes, cutNodes, paste } from '../../shared/history';
import './canvas.css';

const nodeTypes = { tool: ToolNode };
const edgeTypes = { flow: FlowEdge };

type NData = Record<string, never>;

export function CanvasView() {
  const workflow = useStore((s) => s.workflow);
  const selectedNodeId = useStore((s) => s.selectedNodeId);
  const moveNode = useStore((s) => s.moveNode);
  const addEdge = useStore((s) => s.addEdge);
  const removeEdge = useStore((s) => s.removeEdge);
  const removeNode = useStore((s) => s.removeNode);
  const selectNode = useStore((s) => s.selectNode);
  const addNode = useStore((s) => s.addNode);

  const { screenToFlowPosition, fitView } = useReactFlow();

  const theme = useTheme((s) => s.theme);
  const wrapRef = useRef<HTMLDivElement>(null);

  // theme-dependent canvas colors
  useEffect(() => {
    clearColorCache();
  }, [theme]);
  const dotsColor = theme === 'dark' ? '#221c38' : '#dcdfec';

  const [rfNodes, setRfNodes, onNodesChange] = useNodesState<RFNode<NData>>([]);
  const [rfEdges, setRfEdges, onEdgesChange] = useEdgesState<RFEdge>([]);
  const rfNodesRef = useRef(rfNodes);
  rfNodesRef.current = rfNodes;

  // structural signature: rebuild local RF nodes when the tool set or a committed
  // position changes (undo / paste move tools without changing the id set)
  const nodeSig = workflow.nodes.map((n) => `${n.id}@${n.x},${n.y}${n.config.folded ? 'F' : ''}`).join('|');
  useEffect(() => {
    setRfNodes((prev) => {
      const wasSel = new Set(prev.filter((p) => p.selected).map((p) => p.id));
      // a folded (collapsed) container hides the tools it frames, like Designer
      const folded = new Set(
        workflow.nodes.filter((n) => n.config.folded).flatMap((n) => containedIds(n, workflow.nodes)),
      );
      return workflow.nodes.map((n) => ({
        id: n.id,
        type: 'tool',
        position: { x: n.x, y: n.y },
        data: {} as NData,
        selected: n.id === selectedNodeId || wasSel.has(n.id),
        hidden: folded.has(n.id),
        // A container frames the tools inside it, so it has to sit behind them.
        // Containers and note panels frame/annotate the tools, so they sit behind.
        ...(n.toolId === 'velocity.container' || n.toolId === 'velocity.comment'
          ? { zIndex: -1 }
          : {}),
      }));
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [nodeSig]);

  // keep selection in sync without rebuilding
  useEffect(() => {
    setRfNodes((nodes) => nodes.map((n) => ({ ...n, selected: n.id === selectedNodeId })));
  }, [selectedNodeId, setRfNodes]);

  const edgeSig = workflow.edges
    .map((e) => `${e.id}:${e.source}.${e.sourceAnchor}>${e.target}.${e.targetAnchor}${e.wireless ? 'w' : ''}`)
    .join('|');
  useEffect(() => {
    setRfEdges(
      workflow.edges.map((e) => ({
        id: e.id,
        source: e.source,
        target: e.target,
        sourceHandle: e.sourceAnchor,
        targetHandle: e.targetAnchor,
        type: 'flow',
        data: { wireless: Boolean(e.wireless) },
      })),
    );
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [edgeSig]);

  // An imported workflow arrives with Designer's own coordinates, which sit
  // nowhere near the default viewport — without this you land on blank canvas and
  // assume the import failed. Frame it whenever the workflow identity changes.
  useEffect(() => {
    if (workflow.nodes.length === 0) return;
    const t = setTimeout(() => fitView({ padding: 0.2, maxZoom: 1, duration: 300 }), 80);
    return () => clearTimeout(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [workflow.id]);

  const handleNodesChange = useCallback(
    (changes: NodeChange<RFNode<NData>>[]) => {
      onNodesChange(changes);
      for (const c of changes) {
        if (c.type === 'position' && c.position && c.dragging === false) {
          moveNode(c.id, Math.round(c.position.x), Math.round(c.position.y));
        }
      }
    },
    [onNodesChange, moveNode],
  );

  const onConnect = useCallback(
    (c: Connection) => {
      if (!c.source || !c.target) return;
      addEdge({
        source: c.source,
        sourceAnchor: c.sourceHandle ?? 'output',
        target: c.target,
        targetAnchor: c.targetHandle ?? 'input',
      });
    },
    [addEdge],
  );

  const onNodeClick: NodeMouseHandler<RFNode<NData>> = useCallback((_e, n) => selectNode(n.id), [selectNode]);
  const onPaneClick = useCallback(() => selectNode(null), [selectNode]);

  const onDragOver = useCallback((e: React.DragEvent) => {
    e.preventDefault();
    e.dataTransfer.dropEffect = 'copy';
  }, []);

  const onDrop = useCallback(
    (e: React.DragEvent) => {
      e.preventDefault();
      const toolId = e.dataTransfer.getData('application/velocity-tool');
      if (!toolId) return;
      const pos = screenToFlowPosition({ x: e.clientX, y: e.clientY });
      addNode(toolId, Math.round(pos.x - 80), Math.round(pos.y - 24));
    },
    [screenToFlowPosition, addNode],
  );

  // Edit shortcuts: undo/redo and cut/copy/paste of the selected tools.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const el = e.target as HTMLElement;
      if (!(e.ctrlKey || e.metaKey) || el?.tagName === 'INPUT' || el?.tagName === 'TEXTAREA' || el?.isContentEditable) return;
      const k = e.key.toLowerCase();
      const sel = () => {
        const ids = rfNodesRef.current.filter((n) => n.selected).map((n) => n.id);
        const one = useStore.getState().selectedNodeId;
        return ids.length ? ids : one ? [one] : [];
      };
      if (k === 'z' && !e.shiftKey) undo();
      else if (k === 'y' || (k === 'z' && e.shiftKey)) redo();
      else if (k === 'c') copyNodes(sel());
      else if (k === 'x') cutNodes(sel());
      else if (k === 'v') paste();
      else return;
      e.preventDefault();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, []);

  const onEdgesDelete = useCallback((eds: RFEdge[]) => eds.forEach((e) => removeEdge(e.id)), [removeEdge]);
  const onNodesDelete = useCallback((nds: RFNode<NData>[]) => nds.forEach((n) => removeNode(n.id)), [removeNode]);

  const minimapColor = useCallback((n: RFNode<NData>): string => {
    const wn = useStore.getState().workflow.nodes.find((x) => x.id === n.id);
    const tool = wn && getTool(wn.toolId);
    return tool ? getComputedColor(categoryColorVar(tool.category)) : '#3b352b';
  }, []);

  const isEmpty = workflow.nodes.length === 0;

  return (
    <div className="v-canvas" ref={wrapRef} onDrop={onDrop} onDragOver={onDragOver}>
      <EdgeGradientDefs />
      <ReactFlow
        nodes={rfNodes}
        edges={rfEdges}
        nodeTypes={nodeTypes}
        edgeTypes={edgeTypes}
        onNodesChange={handleNodesChange}
        onEdgesChange={onEdgesChange}
        onConnect={onConnect}
        onNodeClick={onNodeClick}
        onPaneClick={onPaneClick}
        onEdgesDelete={onEdgesDelete}
        onNodesDelete={onNodesDelete}
        defaultViewport={{ x: 40, y: 20, zoom: 0.9 }}
        minZoom={0.2}
        maxZoom={2}
        proOptions={{ hideAttribution: true }}
        selectionOnDrag
        selectionMode={SelectionMode.Partial}
        panOnDrag={[1, 2]}
        panOnScroll
        selectNodesOnDrag={false}
        fitViewOptions={{ padding: 0.3, maxZoom: 1 }}
        deleteKeyCode={['Delete', 'Backspace']}
        multiSelectionKeyCode={['Meta', 'Control', 'Shift']}
        connectionRadius={30}
      >
        <Background variant={BackgroundVariant.Dots} gap={22} size={1.4} color={dotsColor} />
        <Controls className="v-flow-controls" showInteractive={false} />
        {/* A minimap of nothing is just a dark rectangle sitting on the empty
            state — show it once there is something to navigate. */}
        {!isEmpty && (
          <MiniMap
            className="v-flow-minimap"
            nodeColor={minimapColor}
            nodeStrokeWidth={2}
            maskColor={theme === 'dark' ? 'rgba(6,4,12,0.72)' : 'rgba(120,120,150,0.18)'}
            pannable
            zoomable
          />
        )}
      </ReactFlow>
      {isEmpty && <CanvasOverlay />}
    </div>
  );
}

/** SVG gradient used by the animated data-flow edges. */
function EdgeGradientDefs() {
  return (
    <svg width="0" height="0" style={{ position: 'absolute' }}>
      <defs>
        <linearGradient id="v-edge-grad" x1="0%" y1="0%" x2="100%" y2="0%">
          <stop offset="0%" stopColor="#7c3aed" />
          <stop offset="50%" stopColor="#a855f7" />
          <stop offset="100%" stopColor="#d946ef" />
        </linearGradient>
      </defs>
    </svg>
  );
}

// resolve a css var to a concrete color for the minimap (which paints to canvas)
let colorCache: Record<string, string> = {};
function clearColorCache() {
  colorCache = {};
}
function getComputedColor(varName: string): string {
  if (colorCache[varName]) return colorCache[varName]!;
  const v = getComputedStyle(document.documentElement).getPropertyValue(varName).trim() || '#8b5cf6';
  colorCache[varName] = v;
  return v;
}
