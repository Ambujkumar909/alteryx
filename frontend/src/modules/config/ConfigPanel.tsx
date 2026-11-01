import { useEffect, useState } from 'react';
import { WorkflowConfig } from './WorkflowConfig';
import { Icon } from '../../shared/ui/Icon';
import { useStore } from '../../shared/store';
import { getTool, categoryColorVar, CATEGORIES } from '../../shared/registry';
import { previewTable } from '../../shared/engine';
import { downloadBlob, exportTable } from '../../shared/download';
import { exportFile, runWorkflow } from '../../shared/api';
import type { ConfigField, Schema } from '../../shared/types';
import { ExpressionEditor } from './ExpressionEditor';
import { AggListEditor } from './AggListEditor';
import { ColumnPicker } from './ColumnPicker';
import { InputSourcePicker } from './InputSourcePicker';
import { DatabaseOutput } from './DatabaseOutput';
import { ConnectorImport } from './ConnectorImport';
import { ConnectorExport } from './ConnectorExport';
import { SelectGridEditor, type SelectValue } from './SelectGridEditor';
import { FormulaListEditor } from './FormulaListEditor';
import { SortListEditor } from './SortListEditor';
import { InputReadOptions } from './InputReadOptions';
import { DirectoryBrowse } from './DirectoryBrowse';
import { DynamicInputFiles } from './DynamicInputFiles';
import { InDbSource } from './InDbSource';
import { InDbWrite } from './InDbWrite';
import { ReportRender, ReportEmail } from './ReportActions';
import './config.css';

// For the Input Data tool these read-options are driven by InputReadOptions
// (which re-parses the source file), not the generic per-field controls.
const INPUT_READOPT_FIELDS = new Set(['sheet', 'firstRowHeader', 'startLine']);

// Tools that render a bespoke config panel (so the generic "No configuration" hint is wrong).
const CUSTOM_PANEL_TOOLS = new Set([
  'velocity.directory', 'velocity.dboutput', 'velocity.s3input', 'velocity.restinput',
  'velocity.deltaread', 'velocity.s3output', 'velocity.deltawrite',
  'velocity.indb.connect', 'velocity.indb.streamin', 'velocity.indb.write',
  'velocity.dynamicinput',
]);

export function ConfigPanel() {
  const selectedId = useStore((s) => s.selectedNodeId);
  const node = useStore((s) => s.workflow.nodes.find((n) => n.id === s.selectedNodeId));
  const workflow = useStore((s) => s.workflow);
  const updateConfig = useStore((s) => s.updateConfig);
  const setDisabled = useStore((s) => s.setDisabled);
  const tel = useStore((s) => (selectedId ? s.telemetry[selectedId] : undefined));
  const setPreview = useStore((s) => s.setPreview);
  const toggleConfig = useStore((s) => s.toggleConfig);
  const ensureSchema = useStore((s) => s.ensureSchema);
  const backendReady = useStore((s) => s.backendReady);
  const sql = useStore((s) => (selectedId ? s.nodeSql[selectedId] : undefined));

  const [schema, setSchema] = useState<Schema>([]);
  const wfSig = JSON.stringify(workflow.nodes) + JSON.stringify(workflow.edges);
  useEffect(() => {
    if (!node) {
      setSchema([]);
      return;
    }
    let cancelled = false;
    void ensureSchema(node.id).then((sc) => {
      if (!cancelled) setSchema(sc);
    });
    return () => {
      cancelled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [node?.id, wfSig, ensureSchema]);

  if (!node) return <WorkflowConfig onHide={toggleConfig} />;

  const tool = getTool(node.toolId)!;
  const color = `var(${categoryColorVar(tool.category)})`;
  const catLabel = CATEGORIES.find((c) => c.id === tool.category)?.label ?? '';

  const isFileInput = node.toolId === 'velocity.input';
  const visibleFields = tool.config.filter(
    (cf) => (!cf.visibleWhen || cf.visibleWhen(node.config)) && !(isFileInput && INPUT_READOPT_FIELDS.has(cf.key)),
  );

  return (
    <aside className="v-config">
      <div className="v-config-head">
        <span className="v-config-eyebrow">Configuration</span>
        <div style={{ display: 'flex', gap: 4 }}>
          <button
            className={`v-btn icon ghost${node.config.disabled ? ' danger' : ''}`}
            title={
              node.toolId === 'velocity.container'
                ? node.config.disabled ? 'Enable container (and tools inside)' : 'Disable container (and tools inside)'
                : node.config.disabled ? 'Enable tool' : 'Disable tool'
            }
            onClick={() => setDisabled(node.id, !node.config.disabled)}
          >
            <Icon name={node.config.disabled ? 'PlayCircle' : 'PauseCircle'} size={15} />
          </button>
          {tool.outputs.length > 0 && (
            <button
              className={`v-btn icon ghost${node.config.cacheRun ? ' on' : ''}`}
              title={node.config.cacheRun ? 'Clear cache (run this tool fresh)' : 'Cache and Run Workflow — later runs reuse this output'}
              onClick={() => {
                const on = !node.config.cacheRun;
                updateConfig(node.id, { cacheRun: on });
                if (on) void useStore.getState().run();
              }}
            >
              <Icon name={node.config.cacheRun ? 'DatabaseZap' : 'Database'} size={15} />
            </button>
          )}
          {workflow.edges.some((e) => e.source === node.id) && (
            <button
              className="v-btn icon ghost"
              title="Make outgoing connections wireless / wired"
              onClick={() => {
                const on = !workflow.edges.some((e) => e.source === node.id && e.wireless);
                useStore.setState((s) => ({
                  workflow: {
                    ...s.workflow,
                    edges: s.workflow.edges.map((e) => (e.source === node.id ? { ...e, wireless: on } : e)),
                  },
                }));
              }}
            >
              <Icon name="Wifi" size={15} />
            </button>
          )}
          {tool.outputs[0] && (
            <button className="v-btn icon ghost" title="Preview output" onClick={() => setPreview(node.id, tool.outputs[0]!.name)}>
              <Icon name="Eye" size={15} />
            </button>
          )}
          <button className="v-btn icon ghost" onClick={toggleConfig} title="Hide panel">
            <Icon name="PanelRightClose" size={15} />
          </button>
        </div>
      </div>

      <div className="v-config-title" style={{ ['--nc' as string]: color }}>
        <span className="v-config-ico">
          <Icon name={tool.icon} size={18} />
        </span>
        <div className="v-config-title-txt">
          <h3>{node.label ?? tool.name}</h3>
          <span className="v-config-cat">
            <span className="dot" style={{ background: color }} /> {catLabel}
          </span>
        </div>
      </div>

      <p className="v-config-blurb">{tool.blurb}</p>

      {Array.isArray(node.config.importNotes) && node.config.importNotes.length > 0 && (
        // Left by the .yxmd importer when a tool carried a path from the author's
        // machine (C:\Users\…): says what Velocity does instead, right on the tool.
        <div className="v-config-note">
          <Icon name="Info" size={13} />
          <div>
            {(node.config.importNotes as string[]).map((m, i) => (
              <p key={i}>{m}</p>
            ))}
          </div>
        </div>
      )}

      {tel && tel.status !== 'idle' && (
        <div className={`v-config-tel status-${tel.status}`}>
          <div>
            <span className="k">Rows out</span>
            <span className="val num">{tel.rowsOut.toLocaleString()}</span>
          </div>
          <div>
            <span className="k">Throughput</span>
            <span className="val num">{tel.throughput.toLocaleString()}/s</span>
          </div>
          <div>
            <span className="k">Time</span>
            <span className="val num">{tel.ms}ms</span>
          </div>
          <div>
            <span className="k">Memory</span>
            <span className="val num">{tel.memMB}MB</span>
          </div>
        </div>
      )}

      <div className="v-config-form">
        {visibleFields.length === 0 && !CUSTOM_PANEL_TOOLS.has(node.toolId) && (
          <p className="v-config-hint">No configuration for this tool.</p>
        )}
        {visibleFields.map((cf) => (
          <Field key={cf.key} field={cf} value={node.config[cf.key]} schema={schema} onChange={(v) => updateConfig(node.id, { [cf.key]: v })} />
        ))}

        {isFileInput && node.config.source ? <InputReadOptions node={node} /> : null}

        {sql && (
          <details className="v-config-sql">
            <summary>
              <Icon name="Code2" size={12} /> Generated SQL
            </summary>
            <pre className="mono">{sql}</pre>
          </details>
        )}

        {tool.toolId === 'velocity.dboutput' && <DatabaseOutput nodeId={node.id} />}
        {tool.toolId === 'velocity.s3input' && <ConnectorImport nodeId={node.id} kind="s3" />}
        {tool.toolId === 'velocity.restinput' && <ConnectorImport nodeId={node.id} kind="rest" />}
        {tool.toolId === 'velocity.deltaread' && <ConnectorImport nodeId={node.id} kind="delta" />}
        {tool.toolId === 'velocity.directory' && <DirectoryBrowse nodeId={node.id} />}
        {tool.toolId === 'velocity.indb.connect' && <InDbSource nodeId={node.id} />}
        {tool.toolId === 'velocity.indb.streamin' && <InDbSource nodeId={node.id} connOnly />}
        {tool.toolId === 'velocity.indb.write' && <InDbWrite nodeId={node.id} />}
        {tool.toolId === 'velocity.dynamicinput' && <DynamicInputFiles nodeId={node.id} />}
        {tool.toolId === 'velocity.render' && <ReportRender nodeId={node.id} />}
        {tool.toolId === 'velocity.emailsend' && <ReportEmail nodeId={node.id} />}
        {tool.toolId === 'velocity.s3output' && <ConnectorExport nodeId={node.id} kind="s3" />}
        {tool.toolId === 'velocity.deltawrite' && <ConnectorExport nodeId={node.id} kind="delta" />}

        {tool.toolId === 'velocity.output' && (
          <button
            className="v-btn"
            style={{ justifyContent: 'center' }}
            onClick={async () => {
              const path = String(node.config.path ?? 'output');
              const format = String(node.config.format ?? 'csv');
              const cap = Number(node.config.maxRecords) || 1_000_000;
              if (backendReady && (format === 'yxdb' || format === 'parquet')) {
                try {
                  const blob = await exportFile(workflow, node.id, format, path);
                  const base = (path.split(/[\\/]/).pop() || 'output').replace(/\.[^.]+$/, '') || 'output';
                  downloadBlob(`${base}.${format}`, blob);
                } catch {
                  /* ignore */
                }
              } else if (backendReady) {
                try {
                  const res = await runWorkflow(workflow, node.id, 'output', 0, cap);
                  if (res.schema.length) exportTable({ schema: res.schema, rows: res.rows }, path, format);
                } catch {
                  /* ignore */
                }
              } else {
                const tb = previewTable(workflow, node.id, 'output');
                if (tb.schema.length) exportTable({ schema: tb.schema, rows: node.config.maxRecords ? tb.rows.slice(0, cap) : tb.rows }, path, format);
              }
            }}
          >
            <Icon name="Download" size={14} /> Download output
          </button>
        )}
      </div>
    </aside>
  );
}

function Field({
  field,
  value,
  schema,
  onChange,
}: {
  field: ConfigField;
  value: unknown;
  schema: Schema;
  onChange: (v: unknown) => void;
}) {
  const label = (
    <label className="v-field-label" htmlFor={field.key}>
      {field.label}
    </label>
  );

  let control: React.ReactNode;
  switch (field.type) {
    case 'text':
      control = (
        <input
          id={field.key}
          className="v-input"
          // credentials (SMTP password etc.) are masked and never autofilled
          type={/pass|secret|token/i.test(field.key) ? 'password' : 'text'}
          autoComplete={/pass|secret|token/i.test(field.key) ? 'new-password' : undefined}
          value={String(value ?? '')}
          placeholder={field.placeholder}
          onChange={(e) => onChange(e.target.value)}
        />
      );
      break;
    case 'image': {
      // A picture picked from disk, stored inline as a data URL so the PDF engine
      // (which cannot fetch browser URLs) embeds it exactly as previewed.
      const src = typeof value === 'string' ? value : '';
      control = (
        <div className="v-imgpick">
          {src ? <img className="v-imgpick-thumb" src={src} alt="" /> : <span className="v-imgpick-empty">No image</span>}
          <label className="v-btn sm ghost" style={{ cursor: 'pointer' }}>
            <Icon name="FolderOpen" size={13} /> {src ? 'Replace…' : 'Browse…'}
            <input
              type="file"
              accept=".png,.jpg,.jpeg,.gif,.webp,.bmp,.svg"
              style={{ display: 'none' }}
              onChange={(e) => {
                const file = e.target.files?.[0];
                e.target.value = '';
                if (!file) return;
                const r = new FileReader();
                r.onload = () => onChange(String(r.result));
                r.readAsDataURL(file);
              }}
            />
          </label>
          {src && (
            <button className="v-btn sm ghost" type="button" onClick={() => onChange('')} title="Remove image">
              <Icon name="X" size={13} />
            </button>
          )}
        </div>
      );
      break;
    }
    case 'number':
      control = (
        <input
          id={field.key}
          className="v-input num"
          type="number"
          value={value === undefined || value === null ? '' : Number(value)}
          min={field.min}
          max={field.max}
          step={field.step ?? 1}
          onChange={(e) => onChange(e.target.value === '' ? 0 : Number(e.target.value))}
        />
      );
      break;
    case 'bool':
      control = (
        <button
          role="switch"
          aria-checked={Boolean(value)}
          className={`v-switch ${value ? 'on' : ''}`}
          onClick={() => onChange(!value)}
        >
          <span className="v-switch-knob" />
        </button>
      );
      break;
    case 'textarea':
      control = (
        <textarea
          id={field.key}
          className="v-input v-textarea"
          rows={4}
          value={String(value ?? '')}
          placeholder={field.placeholder}
          onChange={(e) => onChange(e.target.value)}
        />
      );
      break;
    case 'code':
      control = (
        <textarea
          id={field.key}
          className="v-input v-textarea mono"
          rows={6}
          spellCheck={false}
          value={String(value ?? '')}
          onChange={(e) => onChange(e.target.value)}
        />
      );
      break;
    case 'select':
      control = (
        <div className="v-select-wrap">
          <select id={field.key} className="v-input v-select" value={String(value ?? '')} onChange={(e) => onChange(e.target.value)}>
            {field.options?.map((o) => (
              <option key={o.value} value={o.value}>
                {o.label}
              </option>
            ))}
          </select>
          <Icon name="ChevronDown" size={14} className="v-select-caret" />
        </div>
      );
      break;
    case 'column':
      control = <ColumnPicker schema={schema} multi={false} value={value as string} onChange={onChange} />;
      break;
    case 'columns':
      control = <ColumnPicker schema={schema} multi value={(value as string[]) ?? []} onChange={onChange} />;
      break;
    case 'expression':
      control = <ExpressionEditor schema={schema} value={String(value ?? '')} onChange={onChange} />;
      break;
    case 'aggList':
      control = <AggListEditor schema={schema} value={(value as never[]) ?? []} onChange={onChange} />;
      break;
    case 'source':
      control = <InputSourcePicker value={String(value ?? '')} onChange={onChange} />;
      break;
    case 'selectGrid':
      control = <SelectGridEditor schema={schema} value={value as SelectValue | undefined} onChange={onChange} />;
      break;
    case 'formulaList':
      control = <FormulaListEditor schema={schema} value={(value as never[]) ?? []} onChange={onChange} />;
      break;
    case 'sortList':
      control = <SortListEditor schema={schema} value={(value as never[]) ?? []} onChange={onChange} />;
      break;
    default:
      control = <input className="v-input" value={String(value ?? '')} onChange={(e) => onChange(e.target.value)} />;
  }

  const inline = field.type === 'bool';

  return (
    <div className={`v-field ${inline ? 'inline' : ''}`}>
      {label}
      {control}
      {field.help && <span className="v-field-help">{field.help}</span>}
    </div>
  );
}
