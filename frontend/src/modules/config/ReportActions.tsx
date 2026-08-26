import { useState } from 'react';
import { Icon } from '../../shared/ui/Icon';
import { useStore } from '../../shared/store';
import { renderReport, renderReportBinary, emailReport, type EmailResult } from '../../shared/api';

/** Render tool action: compose the report and open/download it.
 *  With a groupBy set, produces one document per group (preview opens the first,
 *  download fetches all of them as a zip). */
export function ReportRender({ nodeId }: { nodeId: string }) {
  const workflow = useStore((s) => s.workflow);
  const node = useStore((s) => s.workflow.nodes.find((n) => n.id === nodeId));
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const grouped = Boolean(node?.config.groupBy);

  const openBlob = (blob: Blob, download?: string) => {
    const url = URL.createObjectURL(blob);
    if (download) {
      const a = document.createElement('a');
      a.href = url;
      a.download = download;
      a.click();
    } else {
      window.open(url, '_blank');
    }
    setTimeout(() => URL.revokeObjectURL(url), 60_000);
  };

  const generate = async (kind: 'preview' | 'html' | 'pdf') => {
    setBusy(true);
    setError(null);
    setNote(null);
    try {
      const title = String(node?.config.title ?? '');
      const safe = (title || 'report').replace(/[^\w\- ]+/g, '') || 'report';
      if (kind === 'pdf') {
        const blob = await renderReportBinary(workflow, nodeId, title, 'pdf');
        openBlob(blob, grouped ? `${safe}.zip` : `${safe}.pdf`);
        return;
      }
      if (kind === 'html' && grouped) {
        openBlob(await renderReportBinary(workflow, nodeId, title, 'zip'), `${safe}.zip`);
        return;
      }
      // Preview of a grouped report needs ONE document, not all of them.
      const r = await renderReport(workflow, nodeId, title, kind === 'preview' ? { limitDocs: 1 } : {});
      const first = r.documents?.[0];
      if (r.documents && first) {
        openBlob(new Blob([first.html], { type: 'text/html' }));
        const n = r.groupCount ?? r.documents.length;
        setNote(`${n} documents (one per ${r.groupBy}) — previewing "${first.group}". Download gets all.`);
      } else if (r.html) {
        if (kind === 'html') openBlob(new Blob([r.html], { type: 'text/html' }), `${safe}.html`);
        else openBlob(new Blob([r.html], { type: 'text/html' }));
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Render failed');
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="v-src">
      <div className="v-db-btns">
        <button className="v-btn sm ghost" onClick={() => generate('preview')} disabled={busy} style={{ justifyContent: 'center' }}>
          {busy ? <Icon name="LoaderCircle" size={13} className="spin" /> : <Icon name="Eye" size={13} />} Preview
        </button>
        <button className="v-btn sm ghost" onClick={() => generate('html')} disabled={busy} style={{ justifyContent: 'center' }}>
          <Icon name="Download" size={13} /> {grouped ? 'HTML (zip)' : 'HTML'}
        </button>
        <button className="v-btn sm" onClick={() => generate('pdf')} disabled={busy} style={{ justifyContent: 'center' }}>
          <Icon name="FileText" size={13} /> {grouped ? 'PDFs (zip)' : 'PDF'}
        </button>
      </div>
      <span className="v-field-help">PDF renders on the engine — charts, tables and text included.</span>
      {note && (
        <div className="v-src-ok">
          <Icon name="Files" size={12} /> {note}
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

/** Email tool action. Per-group mode is a mail merge: ALWAYS preview the
 *  recipient list (dry run) before the real send is enabled. */
export function ReportEmail({ nodeId }: { nodeId: string }) {
  const workflow = useStore((s) => s.workflow);
  const node = useStore((s) => s.workflow.nodes.find((n) => n.id === nodeId));
  const [busy, setBusy] = useState(false);
  const [preview, setPreview] = useState<EmailResult | null>(null);
  const [ok, setOk] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const perGroup = node?.config.mode === 'perGroup';

  const run = async (dryRun: boolean) => {
    setBusy(true);
    setOk(null);
    setError(null);
    try {
      const r = await emailReport(workflow, nodeId, dryRun);
      if (dryRun) {
        setPreview(r);
      } else {
        setPreview(null);
        const bits = [`Sent ${r.sent ?? 0} email${(r.sent ?? 0) === 1 ? '' : 's'}.`];
        if (r.skipped?.length) bits.push(`${r.skipped.length} skipped.`);
        if (r.errors?.length) bits.push(`${r.errors.length} FAILED.`);
        setOk(bits.join(' '));
        if (r.errors?.length) setError(r.errors.map((e) => `${e.to}: ${e.error}`).slice(0, 3).join(' · '));
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Send failed');
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="v-src">
      {perGroup ? (
        <>
          <button className="v-btn sm ghost" onClick={() => run(true)} disabled={busy} style={{ justifyContent: 'center' }}>
            {busy ? <Icon name="LoaderCircle" size={13} className="spin" /> : <Icon name="Users" size={13} />} Preview recipients
          </button>
          {preview && (
            <div className="v-mailmerge">
              <div className="v-mm-head">
                {preview.wouldSend} email{preview.wouldSend === 1 ? '' : 's'} ready
                {preview.skipped?.length ? ` · ${preview.skipped.length} skipped` : ''}
              </div>
              <div className="v-mm-list">
                {(preview.recipients ?? []).slice(0, 30).map((r, i) => (
                  <div key={i} className="v-mm-row" title={r.subject}>
                    <span className="v-mm-grp">{r.group}</span>
                    <span className="v-mm-to">{r.to}</span>
                    {r.attachment && <Icon name="Paperclip" size={11} />}
                  </div>
                ))}
                {(preview.recipients?.length ?? 0) > 30 && (
                  <div className="v-mm-row muted">… and {(preview.recipients?.length ?? 0) - 30} more</div>
                )}
                {(preview.skipped ?? []).map((s, i) => (
                  <div key={`s${i}`} className="v-mm-row skip" title={s.reason}>
                    <span className="v-mm-grp">{s.group}</span>
                    <span className="v-mm-to">{s.reason}</span>
                  </div>
                ))}
              </div>
              <button className="v-btn sm" onClick={() => run(false)} disabled={busy} style={{ justifyContent: 'center', width: '100%' }}>
                {busy ? <Icon name="LoaderCircle" size={13} className="spin" /> : <Icon name="Send" size={13} />}
                Send {preview.wouldSend} email{preview.wouldSend === 1 ? '' : 's'}
              </button>
            </div>
          )}
        </>
      ) : (
        <button className="v-btn sm" onClick={() => run(false)} disabled={busy} style={{ justifyContent: 'center' }}>
          {busy ? <Icon name="LoaderCircle" size={13} className="spin" /> : <Icon name="Send" size={13} />} Send report email
        </button>
      )}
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
