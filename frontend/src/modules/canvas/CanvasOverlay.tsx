import { Icon } from '../../shared/ui/Icon';
import { useStore } from '../../shared/store';

export function CanvasOverlay() {
  const addNode = useStore((s) => s.addNode);
  const setPalette = useStore((s) => s.setPalette);
  return (
    <div className="v-canvas-empty">
      <div className="v-empty-mark">
        <Icon name="Workflow" size={30} strokeWidth={1.6} />
      </div>
      <h2>Build at the speed of thought</h2>
      <p>
        Start with an <b>Input Data</b> tool and upload a CSV, drag tools from the ribbon, or press{' '}
        <kbd>⌘K</kbd> to search all 124 tools. Wire them together, then hit <b>Run</b>.
      </p>
      <div className="v-empty-actions">
        <button className="v-btn" onClick={() => addNode('velocity.input', 320, 240)}>
          <Icon name="Database" size={14} /> Add Input Data
        </button>
        <button className="v-btn" onClick={() => setPalette(true)}>
          <Icon name="Search" size={14} /> Browse tools
        </button>
      </div>
    </div>
  );
}
