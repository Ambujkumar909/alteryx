import { useEffect, useState } from 'react';
import { Icon } from '../../shared/ui/Icon';
import { useStore } from '../../shared/store';
import { listDatasets, reparseDataset, type DatasetInfo } from '../../shared/api';
import type { WorkflowNode } from '../../shared/types';

interface Props {
  node: WorkflowNode;
}

/**
 * Read options for a file-backed Input Data source (Excel sheet, header row,
 * start line). Changing any of these re-parses the ORIGINAL uploaded file on the
 * backend and refreshes the dataset in place, then mirrors the choice into the
 * node config so the workflow re-runs with fresh schema.
 */
export function InputReadOptions({ node }: Props) {
  const source = String(node.config.source ?? '');
  const backendReady = useStore((s) => s.backendReady);
  const updateConfig = useStore((s) => s.updateConfig);
  const registerBackendDataset = useStore((s) => s.registerBackendDataset);

  const [meta, setMeta] = useState<DatasetInfo | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    if (!backendReady || !source) {
      setMeta(null);
      return;
    }
    void listDatasets()
      .then((ds) => {
        if (!cancelled) setMeta(ds.find((d) => d.id === source) ?? null);
      })
      .catch(() => {
        if (!cancelled) setMeta(null);
      });
    return () => {
      cancelled = true;
    };
  }, [backendReady, source]);

  // read options apply to file-backed sources (Excel + delimited text); DB/connector
  // datasets carry no `raw` file to re-parse, so only show for excel/tabular kinds.
  if (!meta || (meta.kind !== 'excel' && meta.kind !== 'tabular')) return null;
  const isExcel = meta.kind === 'excel';

  const opts = meta.opts ?? {};
  const curSheet = (opts.sheet as string | null) ?? '';
  const curHeader = opts.firstRowHeader == null ? true : Boolean(opts.firstRowHeader);
  const curStart = Number(opts.startLine ?? 1);

  const apply = async (next: { sheet?: string; firstRowHeader?: boolean; startLine?: number }) => {
    setBusy(true);
    setError(null);
    const body = {
      sheet: next.sheet ?? (curSheet || null),
      firstRowHeader: next.firstRowHeader ?? curHeader,
      startLine: next.startLine ?? curStart,
    };
    try {
      const updated = await reparseDataset(source, body);
      setMeta(updated);
      registerBackendDataset(updated.id, updated.name, updated.rows, updated.columns.length);
      // mirror into node config → changes workflow signature → schema/preview refresh
      updateConfig(node.id, {
        sheet: body.sheet ?? '',
        firstRowHeader: body.firstRowHeader,
        startLine: body.startLine,
      });
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not re-read the file.');
    } finally {
      setBusy(false);
    }
  };

  const sheets = meta.sheets ?? [];

  return (
    <div className="v-readopts">
      <div className="v-readopts-head">
        <Icon name={isExcel ? 'FileSpreadsheet' : 'FileText'} size={13} />
        <span>{isExcel ? 'Excel read options' : 'Read options'}</span>
        {busy && <Icon name="LoaderCircle" size={13} className="v-src-spin" />}
      </div>

      {sheets.length > 1 && (
        <div className="v-field">
          <span className="v-field-label">Sheet ({sheets.length} in workbook)</span>
          <div className="v-select-wrap">
            <select
              className="v-input v-select"
              value={curSheet || sheets[0]}
              disabled={busy}
              onChange={(e) => void apply({ sheet: e.target.value })}
            >
              {sheets.map((s) => (
                <option key={s} value={s}>
                  {s}
                </option>
              ))}
            </select>
            <Icon name="ChevronDown" size={14} className="v-select-caret" />
          </div>
        </div>
      )}

      <div className="v-field inline">
        <span className="v-field-label">First row contains field names</span>
        <button
          role="switch"
          aria-checked={curHeader}
          className={`v-switch ${curHeader ? 'on' : ''}`}
          disabled={busy}
          onClick={() => void apply({ firstRowHeader: !curHeader })}
        >
          <span className="v-switch-knob" />
        </button>
      </div>

      <div className="v-field">
        <span className="v-field-label">Start data import on line</span>
        <input
          className="v-input num"
          type="number"
          min={1}
          value={curStart}
          disabled={busy}
          onChange={(e) => void apply({ startLine: Math.max(1, Number(e.target.value) || 1) })}
        />
      </div>

      {error && (
        <div className="v-src-err">
          <Icon name="CircleAlert" size={12} /> {error}
        </div>
      )}
      <span className="v-field-help">
        Changing these re-reads the uploaded {isExcel ? 'workbook' : 'file'} — {meta.rows.toLocaleString()} rows ·{' '}
        {meta.columns.length} cols now.
      </span>
    </div>
  );
}
