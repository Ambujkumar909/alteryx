/* Workflow Configuration — what Designer shows when no tool is selected. */
import { useState } from 'react';
import { Icon } from '../../shared/ui/Icon';
import { useStore } from '../../shared/store';
import type { WorkflowConstant } from '../../shared/types';

type Tab = 'workflow' | 'runtime' | 'meta';

// Engine constants are built in (read-only), like Designer's Workflow tab.
const ENGINE_CONSTANTS = ['Engine.GuiInteraction', 'Engine.IterationNumber', 'Engine.ModuleName',
  'Engine.TempFilePath', 'Engine.Version', 'Engine.WorkflowDirectory', 'Engine.WorkflowFileName'];

export function WorkflowConfig({ onHide }: { onHide: () => void }) {
  const wf = useStore((s) => s.workflow);
  const update = useStore((s) => s.updateSettings);
  const rename = useStore((s) => s.renameWorkflow);
  const [tab, setTab] = useState<Tab>('workflow');
  const st = wf.settings ?? {};
  const consts = st.constants ?? [];
  const setConst = (i: number, patch: Partial<WorkflowConstant>) =>
    update({ constants: consts.map((c, k) => (k === i ? { ...c, ...patch } : c)) });

  const sw = (on: boolean | undefined, flip: () => void) => (
    <button role="switch" aria-checked={Boolean(on)} className={`v-switch ${on ? 'on' : ''}`} onClick={flip}>
      <span className="v-switch-knob" />
    </button>
  );

  return (
    <aside className="v-config">
      <div className="v-config-head">
        <span className="v-config-eyebrow">Workflow - Configuration</span>
        <button className="v-btn icon ghost" onClick={onHide} title="Hide panel">
          <Icon name="PanelRightClose" size={15} />
        </button>
      </div>
      <div className="v-wfc-tabs" role="tablist">
        {(['workflow', 'runtime', 'meta'] as Tab[]).map((t) => (
          <button key={t} role="tab" aria-selected={tab === t} className={tab === t ? 'on' : ''} onClick={() => setTab(t)}>
            {t === 'meta' ? 'Meta Info' : t[0]!.toUpperCase() + t.slice(1)}
          </button>
        ))}
      </div>
      <div className="v-config-form">
        {tab === 'workflow' && (
          <>
            <p className="v-config-hint">
              Use a constant as <code>[User.Name]</code> in a formula or <code>%User.Name%</code> in any text setting.
            </p>
            {consts.map((c, i) => (
              <div className="v-wfc-const" key={i}>
                <input className="v-input" value={c.name.replace(/^User\./i, '')} placeholder="Name"
                  onChange={(e) => setConst(i, { name: `User.${e.target.value}` })} />
                <input className="v-input" value={c.value} placeholder="Value" onChange={(e) => setConst(i, { value: e.target.value })} />
                <label title="Is numeric">
                  <input type="checkbox" checked={Boolean(c.numeric)} onChange={(e) => setConst(i, { numeric: e.target.checked })} /> #
                </label>
                <button className="v-btn icon ghost" title="Remove" onClick={() => update({ constants: consts.filter((_, k) => k !== i) })}>
                  <Icon name="Trash2" size={13} />
                </button>
              </div>
            ))}
            <button className="v-btn sm ghost" onClick={() => update({ constants: [...consts, { name: 'User.', value: '' }] })}>
              <Icon name="Plus" size={13} /> Add user constant
            </button>
            <div className="v-field">
              <span className="v-field-label">Engine constants</span>
              <span className="v-field-help">{ENGINE_CONSTANTS.join(' · ')}</span>
            </div>
          </>
        )}
        {tab === 'runtime' && (
          <>
            <div className="v-field">
              <label className="v-field-label" htmlFor="wfc-limit">Limit records for each input (0 = all)</label>
              <input id="wfc-limit" className="v-input num" type="number" min={0} value={st.recordLimit ?? 0}
                onChange={(e) => update({ recordLimit: Math.max(0, Number(e.target.value) || 0) })} />
            </div>
            <div className="v-field inline">
              <span className="v-field-label">Disable all Browse tools</span>
              {sw(st.disableBrowse, () => update({ disableBrowse: !st.disableBrowse }))}
            </div>
            <div className="v-field inline">
              <span className="v-field-label">Disable all tools that write output</span>
              {sw(st.disableOutput, () => update({ disableOutput: !st.disableOutput }))}
            </div>
            <div className="v-field inline">
              <span className="v-field-label">Cancel running workflow on error</span>
              {sw(st.cancelOnError, () => update({ cancelOnError: !st.cancelOnError }))}
            </div>
          </>
        )}
        {tab === 'meta' && (
          <>
            <div className="v-field">
              <label className="v-field-label" htmlFor="wfc-name">Workflow name</label>
              <input id="wfc-name" className="v-input" value={wf.name} onChange={(e) => rename(e.target.value)} />
            </div>
            {(['description', 'author', 'company', 'copyright'] as const).map((k) => (
              <div className="v-field" key={k}>
                <label className="v-field-label" htmlFor={`wfc-${k}`}>{k[0]!.toUpperCase() + k.slice(1)}</label>
                {k === 'description' ? (
                  <textarea id={`wfc-${k}`} className="v-input v-textarea" value={st.meta?.[k] ?? ''}
                    onChange={(e) => update({ meta: { ...st.meta, [k]: e.target.value } })} />
                ) : (
                  <input id={`wfc-${k}`} className="v-input" value={st.meta?.[k] ?? ''}
                    onChange={(e) => update({ meta: { ...st.meta, [k]: e.target.value } })} />
                )}
              </div>
            ))}
          </>
        )}
      </div>
    </aside>
  );
}
