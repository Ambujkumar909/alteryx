import { useState } from 'react';
import { Icon } from '../../shared/ui/Icon';
import { useStore } from '../../shared/store';
import { indbWrite } from '../../shared/api';

/** In-DB Write action button: runs CREATE TABLE AS on the remote database. */
export function InDbWrite({ nodeId }: { nodeId: string }) {
  const workflow = useStore((s) => s.workflow);
  const node = useStore((s) => s.workflow.nodes.find((n) => n.id === nodeId));
  const [busy, setBusy] = useState(false);
  const [ok, setOk] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const doWrite = async () => {
    setBusy(true);
    setOk(null);
    setError(null);
    try {
      const r = await indbWrite(workflow, nodeId, String(node?.config.table ?? ''), String(node?.config.mode ?? 'create'));
      setOk(`Created ${r.table} — ${r.rows.toLocaleString()} rows (in-database, no data movement).`);
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Write failed');
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="v-src">
      <button className="v-btn sm" onClick={doWrite} disabled={busy} style={{ justifyContent: 'center' }}>
        {busy ? <Icon name="LoaderCircle" size={13} className="spin" /> : <Icon name="HardDriveUpload" size={13} />} Write to database
      </button>
      {ok && (
        <div className="v-src-ok">
          <Icon name="CircleCheck" size={12} /> {ok}
        </div>
      )}
      {error && (
        <div className="v-src-err">
          <Icon name="CircleAlert" size={12} /> {error}
        </div>
      )}
    </div>
  );
}
