import { useEffect, useRef, useState } from 'react';
import { useReactFlow } from '@xyflow/react';
import { Icon } from '../shared/ui/Icon';
import { useStore } from '../shared/store';
import { useTheme } from '../shared/theme';
import { parseFile } from '../shared/uploads';
import { exportTable, downloadText } from '../shared/download';
import { previewTable } from '../shared/engine';
import type { Workflow } from '../shared/types';
import { importYxmd, type YxmdImport } from '../shared/api';
import { ImportAlteryx } from './ImportAlteryx';
import { useFind } from './FindReplace';
import { autoRecovered, openCopy, saveAsTemplate, templates } from '../shared/autosave';
import { undo, redo, copyNodes, cutNodes, paste } from '../shared/history';

interface MenuItem {
  label?: string;
  icon?: string;
  action?: () => void;
  shortcut?: string;
  danger?: boolean;
  disabled?: boolean;
  separator?: boolean;
}

export function MenuBar() {
  const [open, setOpen] = useState<string | null>(null);
  const ref = useRef<HTMLDivElement>(null);
  const dataRef = useRef<HTMLInputElement>(null);
  const yxmdRef = useRef<HTMLInputElement>(null);
  const [yxmd, setYxmd] = useState<YxmdImport | null>(null);
  const [yxmdErr, setYxmdErr] = useState<string | null>(null);
  const wfRef = useRef<HTMLInputElement>(null);

  const store = useStore;
  const newWorkflow = useStore((x) => x.newWorkflow);
  const loadWorkflow = useStore((x) => x.loadWorkflow);
  const duplicateNode = useStore((x) => x.duplicateNode);
  const addNode = useStore((x) => x.addNode);
  const updateConfig = useStore((x) => x.updateConfig);
  const removeNode = useStore((x) => x.removeNode);
  const registerUpload = useStore((x) => x.registerUpload);
  const run = useStore((x) => x.run);
  const runToNode = useStore((x) => x.runToNode);
  const clearRun = useStore((x) => x.clearRun);
  const toggleConfig = useStore((x) => x.toggleConfig);
  const toggleBottom = useStore((x) => x.toggleBottom);
  const setPalette = useStore((x) => x.setPalette);
  const toggleTheme = useTheme((x) => x.toggle);
  const { fitView, zoomIn, zoomOut, setViewport, setNodes, getNodes } = useReactFlow();

  useEffect(() => {
    if (!open) return;
    const onDoc = (e: MouseEvent) => {
      if (ref.current && !ref.current.contains(e.target as Node)) setOpen(null);
    };
    const onEsc = (e: KeyboardEvent) => e.key === 'Escape' && setOpen(null);
    document.addEventListener('mousedown', onDoc);
    document.addEventListener('keydown', onEsc);
    return () => {
      document.removeEventListener('mousedown', onDoc);
      document.removeEventListener('keydown', onEsc);
    };
  }, [open]);

  /* ----- file handlers ----- */
  const importData = () => dataRef.current?.click();
  const onDataFile = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    e.target.value = '';
    if (!file) return;
    try {
      const table = await parseFile(file);
      if (!table.schema.length) return;
      const id = registerUpload(file.name, table);
      const nodeId = addNode('velocity.input', 200, 220);
      updateConfig(nodeId, { source: id });
    } catch {
      /* ignore */
    }
  };

  const importAlteryx = () => yxmdRef.current?.click();
  const onYxmdFile = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const picked = Array.from(e.target.files ?? []);
    e.target.value = '';
    // Select the .yxmd together with any .yxmc it calls — Designer stores only the
    // macro's name in the workflow, so the bodies have to come along to be inlined.
    const file = picked.find((f) => f.name.toLowerCase().endsWith('.yxmd')) ?? picked[0];
    const macroFiles = picked.filter((f) => f !== file && f.name.toLowerCase().endsWith('.yxmc'));
    if (!file) return;
    try {
      setYxmd(await importYxmd(file, macroFiles));
      setYxmdErr(null);
    } catch (err) {
      setYxmdErr(err instanceof Error ? err.message : 'Could not read that workflow.');
    }
  };

  const openWorkflow = () => wfRef.current?.click();
  const onWorkflowFile = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    e.target.value = '';
    if (!file) return;
    try {
      const wf = JSON.parse(await file.text()) as Workflow;
      if (Array.isArray(wf.nodes)) loadWorkflow(wf);
    } catch {
      /* ignore */
    }
  };
  const saveWorkflow = () => {
    const wf = store.getState().workflow;
    downloadText(`${(wf.name || 'workflow').replace(/\s+/g, '-').toLowerCase()}.json`, JSON.stringify(wf, null, 2), 'application/json');
  };

  const exportResults = (fmt: 'csv' | 'json' | 'xlsx') => {
    const st = store.getState();
    const target =
      st.preview ??
      (() => {
        const ids = Object.keys(st.outputs);
        const last = ids[ids.length - 1];
        if (!last) return null;
        const anchor = Object.keys(st.outputs[last] ?? {})[0];
        return anchor ? { nodeId: last, anchor } : null;
      })();
    if (!target) return;
    const tb = previewTable(st.workflow, target.nodeId, target.anchor);
    if (tb.schema.length) exportTable(tb, 'velocity-export', fmt);
  };

  const selectedId = () => store.getState().selectedNodeId;
  const deleteSelected = () => {
    const id = selectedId();
    if (id) removeNode(id);
  };
  const duplicateSelected = () => {
    const id = selectedId();
    if (id) duplicateNode(id);
  };
  const selection = () => {
    const ids = getNodes().filter((n) => n.selected).map((n) => n.id);
    const one = selectedId();
    return ids.length ? ids : one ? [one] : [];
  };
  const setAllSelected = (sel: boolean) => setNodes((nds) => nds.map((n) => ({ ...n, selected: sel })));
  const resetZoom = () => setViewport({ x: 40, y: 20, zoom: 0.9 }, { duration: 300 });
  const runSelected = () => {
    const id = selectedId();
    if (id) void runToNode(id);
    else void run();
  };

  // Designer's Align / Distribute on the selected tools, as one undo step.
  const arrange = (how: 'left' | 'top' | 'hdist' | 'vdist') => {
    const ids = new Set(selection());
    const sel = store.getState().workflow.nodes.filter((n) => ids.has(n.id));
    if (sel.length < 2) return;
    const pos = new Map<string, { x: number; y: number }>();
    if (how === 'left') sel.forEach((n) => pos.set(n.id, { x: Math.min(...sel.map((m) => m.x)), y: n.y }));
    if (how === 'top') sel.forEach((n) => pos.set(n.id, { x: n.x, y: Math.min(...sel.map((m) => m.y)) }));
    if (how === 'hdist' || how === 'vdist') {
      const k = how === 'hdist' ? 'x' : 'y';
      const order = [...sel].sort((a, b) => a[k] - b[k]);
      const step = (order[order.length - 1]![k] - order[0]![k]) / (order.length - 1);
      order.forEach((n, i) => pos.set(n.id, { ...n, [k]: Math.round(order[0]![k] + i * step) }));
    }
    store.setState((st) => ({
      workflow: { ...st.workflow, nodes: st.workflow.nodes.map((n) => (pos.has(n.id) ? { ...n, ...pos.get(n.id)! } : n)) },
    }));
  };
  const recovered = autoRecovered().slice(0, 5);
  const tpls = templates().slice(0, 8);
  const ago = (t: number) => new Date(t).toLocaleString();

  const MENUS: Record<string, MenuItem[]> = {
    File: [
      { label: 'New workflow', icon: 'FilePlus2', action: newWorkflow, shortcut: '⌘N' },
      { label: 'Open workflow…', icon: 'FolderOpen', action: openWorkflow, shortcut: '⌘O' },
      { label: 'Save workflow', icon: 'Save', action: saveWorkflow, shortcut: '⌘S' },
      {
        label: 'Save as template…', icon: 'LayoutTemplate',
        action: () => {
          const name = window.prompt('Template name', store.getState().workflow.name);
          if (name) saveAsTemplate(name);
        },
      },
      ...tpls.map((t) => ({ label: `New from template: ${t.name}`, icon: 'LayoutTemplate', action: () => openCopy(t, true) })),
      ...recovered.map((r) => ({ label: `AutoRecovered: ${r.name} (${ago(r.savedAt)})`, icon: 'History', action: () => openCopy(r, false) })),
      { separator: true },
      { label: 'Add Input Data', icon: 'Database', action: () => addNode('velocity.input', 220, 220) },
      { label: 'Import data (CSV / JSON)…', icon: 'Upload', action: importData },
      { label: 'Import Alteryx workflow (.yxmd + .yxmc)…', icon: 'FileInput', action: importAlteryx },
      { separator: true },
      { label: 'Export results as CSV', icon: 'Download', action: () => exportResults('csv') },
      { label: 'Export results as JSON', icon: 'FileJson', action: () => exportResults('json') },
      { label: 'Export results as Excel (.xlsx)', icon: 'FileSpreadsheet', action: () => exportResults('xlsx') },
    ],
    Edit: [
      { label: 'Undo', icon: 'Undo2', action: undo, shortcut: '⌘Z' },
      { label: 'Redo', icon: 'Redo2', action: redo, shortcut: '⌘Y' },
      { separator: true },
      { label: 'Cut', icon: 'Scissors', action: () => cutNodes(selection()), shortcut: '⌘X' },
      { label: 'Copy', icon: 'Copy', action: () => copyNodes(selection()), shortcut: '⌘C' },
      { label: 'Paste', icon: 'ClipboardPaste', action: () => void paste(), shortcut: '⌘V' },
      { label: 'Duplicate node', icon: 'CopyPlus', action: duplicateSelected, shortcut: '⌘D' },
      { label: 'Align left', icon: 'AlignStartVertical', action: () => arrange('left') },
      { label: 'Align top', icon: 'AlignStartHorizontal', action: () => arrange('top') },
      { label: 'Distribute horizontally', icon: 'AlignHorizontalDistributeCenter', action: () => arrange('hdist') },
      { label: 'Distribute vertically', icon: 'AlignVerticalDistributeCenter', action: () => arrange('vdist') },
      { label: 'Find…', icon: 'Search', action: () => useFind.getState().open('find'), shortcut: '⌘F' },
      { label: 'Replace…', icon: 'Replace', action: () => useFind.getState().open('replace'), shortcut: '⌘H' },
      { label: 'Delete selected', icon: 'Trash2', action: deleteSelected, shortcut: 'Del' },
      { separator: true },
      { label: 'Select all', icon: 'BoxSelect', action: () => setAllSelected(true), shortcut: '⌘A' },
      { label: 'Deselect all', icon: 'Square', action: () => setAllSelected(false) },
      { separator: true },
      { label: 'Clear canvas', icon: 'Eraser', action: newWorkflow, danger: true },
    ],
    View: [
      { label: 'Toggle theme', icon: 'SunMoon', action: toggleTheme },
      { label: 'Toggle config panel', icon: 'PanelRight', action: toggleConfig },
      { label: 'Toggle results panel', icon: 'PanelBottom', action: toggleBottom },
      { separator: true },
      { label: 'Zoom in', icon: 'ZoomIn', action: () => zoomIn({ duration: 200 }), shortcut: '⌘+' },
      { label: 'Zoom out', icon: 'ZoomOut', action: () => zoomOut({ duration: 200 }), shortcut: '⌘-' },
      { label: 'Reset zoom', icon: 'Search', action: resetZoom },
      { label: 'Fit to screen', icon: 'Maximize', action: () => fitView({ padding: 0.3, duration: 300 }) },
    ],
    Insert: [
      { label: 'Search all tools…', icon: 'Search', action: () => setPalette(true), shortcut: '⌘K' },
      { separator: true },
      { label: 'Input Data', icon: 'Database', action: () => addNode('velocity.input', 220, 220) },
      { label: 'Filter', icon: 'Filter', action: () => addNode('velocity.filter', 300, 260) },
      { label: 'Select', icon: 'ListChecks', action: () => addNode('velocity.select', 300, 300) },
      { label: 'Formula', icon: 'FunctionSquare', action: () => addNode('velocity.formula', 380, 220) },
      { label: 'Summarize', icon: 'Sigma', action: () => addNode('velocity.summarize', 460, 260) },
      { label: 'Join', icon: 'GitMerge', action: () => addNode('velocity.join', 460, 320) },
      { label: 'Browse', icon: 'Eye', action: () => addNode('velocity.browse', 540, 220) },
      { separator: true },
      { label: 'Comment', icon: 'MessageSquare', action: () => addNode('velocity.comment', 320, 380) },
    ],
    Run: [
      { label: 'Run workflow', icon: 'Play', action: () => void run(), shortcut: '⌘↵' },
      { label: 'Run to selected node', icon: 'PlayCircle', action: runSelected },
      { separator: true },
      { label: 'Reset run state', icon: 'RotateCcw', action: clearRun },
    ],
    Help: [
      { label: 'Command palette', icon: 'Command', action: () => setPalette(true), shortcut: '⌘K' },
      { label: 'Keyboard: ⌘K search · ⌘↵ run · Del delete', icon: 'Keyboard', disabled: true },
      { label: 'Velocity · D’Decor Data Platform', icon: 'Info', disabled: true },
    ],
  };

  return (
    <nav className="v-menu" ref={ref}>
      <input ref={dataRef} type="file" accept=".csv,.tsv,.txt,.tab,.psv,.json,.ndjson,.xlsx,.xls,.xlsb,.xlsm,.ods" style={{ display: 'none' }} onChange={onDataFile} />
      <input ref={wfRef} type="file" accept=".json" style={{ display: 'none' }} onChange={onWorkflowFile} />
      <input ref={yxmdRef} type="file" accept=".yxmd,.yxmc,.xml" multiple style={{ display: 'none' }} onChange={onYxmdFile} />
      {yxmd && <ImportAlteryx result={yxmd} onClose={() => setYxmd(null)} />}
      {yxmdErr && (
        <div className="v-toast-err" role="alert" onClick={() => setYxmdErr(null)}>
          {yxmdErr}
        </div>
      )}
      {Object.keys(MENUS).map((name) => (
        <div className="v-menu-wrap" key={name}>
          <button
            className={`v-menu-item ${open === name ? 'active' : ''}`}
            onClick={() => setOpen((o) => (o === name ? null : name))}
            onMouseEnter={() => open && setOpen(name)}
          >
            {name}
          </button>
          {open === name && (
            <div className="v-menu-drop">
              {MENUS[name]!.map((it, i) =>
                it.separator ? (
                  <div className="v-menu-sep" key={i} />
                ) : (
                  <button
                    key={i}
                    className={`v-menu-drop-item ${it.danger ? 'danger' : ''}`}
                    disabled={it.disabled}
                    onClick={() => {
                      it.action?.();
                      setOpen(null);
                    }}
                  >
                    {it.icon && <Icon name={it.icon} size={14} />}
                    <span>{it.label}</span>
                    {it.shortcut && <kbd>{it.shortcut}</kbd>}
                  </button>
                ),
              )}
            </div>
          )}
        </div>
      ))}
    </nav>
  );
}
