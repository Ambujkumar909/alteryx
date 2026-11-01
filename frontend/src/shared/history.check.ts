/* Self-check for undo/redo + clipboard. Run:
     npx esbuild src/shared/history.check.ts --bundle --platform=node --outfile=node_modules/.cache/hc.cjs        --define:import.meta.env='{"DEV":false}' --log-level=error && node node_modules/.cache/hc.cjs */
import { useStore } from './store';
import { undo, redo, copyNodes, cutNodes, paste } from './history';

const assert = {
  equal(got: unknown, want: unknown, msg = '') {
    if (got !== want) throw new Error(`${msg} want ${String(want)} got ${String(got)}`);
  },
  deepEqual(got: unknown, want: unknown, msg = '') {
    assert.equal(JSON.stringify(got), JSON.stringify(want), msg);
  },
};
const S = () => useStore.getState();
const tick = () => new Promise((r) => setTimeout(r, 450)); // past the burst window

async function main() {
  S().newWorkflow();
  const a = S().addNode('velocity.filter', 0, 0);
  await tick();
  const b = S().addNode('velocity.sort', 100, 0);
  S().addEdge({ source: a, sourceAnchor: 'true', target: b, targetAnchor: 'input' });
  await tick();
  assert.equal(S().workflow.nodes.length, 2);

  undo(); // add-sort + edge were one burst
  assert.equal(S().workflow.nodes.length, 1);
  assert.equal(S().workflow.edges.length, 0);
  redo();
  assert.equal(S().workflow.nodes.length, 2);
  assert.equal(S().workflow.edges.length, 1);

  copyNodes([a, b]);
  const pasted = paste();
  assert.equal(pasted.length, 2);
  assert.equal(S().workflow.nodes.length, 4);
  assert.equal(S().workflow.edges.length, 2, 'the internal connection is pasted too');
  const p = S().workflow.nodes.find((n) => n.id === pasted[0])!;
  assert.deepEqual([p.x, p.y], [30, 30], 'paste is offset');
  await tick();

  cutNodes([a]);
  assert.equal(S().workflow.nodes.length, 3);
  await tick();
  undo();
  assert.equal(S().workflow.nodes.length, 4, 'undo restores a cut');

  S().newWorkflow();
  undo(); // history does not leak across workflows
  assert.equal(S().workflow.nodes.length, 0);
  console.log('history.check: all assertions passed');
}

void main();
