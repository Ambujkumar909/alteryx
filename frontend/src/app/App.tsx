import { useEffect } from 'react';
import { ReactFlowProvider } from '@xyflow/react';
import { TopBar } from './TopBar';
import { ToolRibbon } from '../modules/ribbon/ToolRibbon';
import { CanvasView } from '../modules/canvas/CanvasView';
import { ConfigPanel } from '../modules/config/ConfigPanel';
import { BottomDock } from '../modules/preview/BottomDock';
import { CommandPalette } from './CommandPalette';
import { FindReplace, useFind } from './FindReplace';
import { AdminPanel } from './AdminPanel';
import { MustChangeGate } from './MustChangeGate';
import { ErrorBoundary } from '../shared/ui/ErrorBoundary';
import { useStore } from '../shared/store';

export function App() {
  const configOpen = useStore((s) => s.configOpen);
  const setPalette = useStore((s) => s.setPalette);
  const run = useStore((s) => s.run);
  const selectedNodeId = useStore((s) => s.selectedNodeId);
  const removeNode = useStore((s) => s.removeNode);

  // global keyboard shortcuts
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const mod = e.metaKey || e.ctrlKey;
      const tag = (e.target as HTMLElement)?.tagName;
      const typing = tag === 'INPUT' || tag === 'TEXTAREA' || (e.target as HTMLElement)?.isContentEditable;
      if (mod && e.key.toLowerCase() === 'k') {
        e.preventDefault();
        setPalette(true);
      } else if (mod && !typing && (e.key.toLowerCase() === 'f' || e.key.toLowerCase() === 'h')) {
        e.preventDefault();
        useFind.getState().open(e.key.toLowerCase() === 'f' ? 'find' : 'replace');
      } else if (mod && e.key === 'Enter') {
        e.preventDefault();
        void run();
      } else if (!typing && (e.key === 'Delete' || e.key === 'Backspace') && selectedNodeId) {
        e.preventDefault();
        removeNode(selectedNodeId);
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [setPalette, run, selectedNodeId, removeNode]);

  return (
    <ReactFlowProvider>
      <div className="v-app">
        <TopBar />
        <ToolRibbon />
        <div className="v-workbench">
          <div className="v-canvas-col">
            <ErrorBoundary where="canvas" resetKey={selectedNodeId ?? ''}>
              <CanvasView />
            </ErrorBoundary>
            <ErrorBoundary where="preview" resetKey={selectedNodeId ?? ''}>
              <BottomDock />
            </ErrorBoundary>
          </div>
          {configOpen && (
            <ErrorBoundary where="configuration" resetKey={selectedNodeId ?? ''}>
              <ConfigPanel />
            </ErrorBoundary>
          )}
        </div>
        <CommandPalette />
        <FindReplace />
        <AdminPanel />
        <MustChangeGate />
      </div>
    </ReactFlowProvider>
  );
}
