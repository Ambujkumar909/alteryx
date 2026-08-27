import { useEffect, useRef, useState } from 'react';
import { Icon } from '../../shared/ui/Icon';
import { useStore } from '../../shared/store';
import {
  renderReport, renderReportBinary, emailReport, getBundle, uploadBundle, bundleFromRender,
  type EmailResult, type BundleInfo,
} from '../../shared/api';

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

/** Letters folder picker for the Email tool's "file named in a column" mode:
 *  upload a folder / zip once (chunked for big folders), or build the bundle
 *  from this workflow's Render tool — no download + re-upload round trip. */
function LettersBundle({ nodeId }: { nodeId: string }) {
  const workflow = useStore((s) => s.workflow);
  const node = useStore((s) => s.workflow.nodes.find((n) => n.id === nodeId));
  const updateConfig = useStore((s) => s.updateConfig);
  const [info, setInfo] = useState<BundleInfo | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const folderRef = useRef<HTMLInputElement>(null);
  const zipRef = useRef<HTMLInputElement>(null);
  const bid = String(node?.config.bundleId ?? '');
  const renders = workflow.nodes.filter((n) => n.toolId === 'velocity.render');

  useEffect(() => {
    if (!bid) {
      setInfo(null);
      return;
    }
    let dead = false;
    getBundle(bid).then((b) => !dead && setInfo(b)).catch(() => !dead && setInfo(null));
    return () => {
      dead = true;
    };
  }, [bid]);

  const onFiles = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const files = Array.from(e.target.files ?? []);
    e.target.value = '';
    if (!files.length) return;
    setError(null);
    setBusy(`Uploading 0 / ${files.length}…`);
    try {
      const b = await uploadBundle(files, (done, total) => setBusy(`Uploading ${done} / ${total}…`));
      updateConfig(nodeId, { bundleId: b.id });
      setInfo(b);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Upload failed');
    } finally {
      setBusy(null);
    }
  };

  const fromRender = async (renderId: string) => {
    setError(null);
    setBusy('Rendering every letter…');
    try {
      const rn = workflow.nodes.find((n) => n.id === renderId);
      const b = await bundleFromRender(workflow, renderId, String(rn?.config.title ?? ''));
      updateConfig(nodeId, { bundleId: b.id });
      setInfo(b);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Render failed');
    } finally {
      setBusy(null);
    }
  };

  const mb = (n: number) => (n >= 1e9 ? `${(n / 1e9).toFixed(2)} GB` : `${(n / 1e6).toFixed(1)} MB`);

  return (
    <div className="v-bundle">
      <div className="v-field-label">Letters folder</div>
      {info ? (
        <div className="v-bundle-info">
          <Icon name="FolderCheck" size={14} />
          <div>
            <strong>{info.name}</strong>
            <span>
              {info.files.toLocaleString()} files · {mb(info.bytes)}
              {info.sample?.[0] ? ` · e.g. ${info.sample[0]}` : ''}
            </span>
          </div>
        </div>
      ) : (
        <span className="v-field-help">
          {bid ? 'That folder is no longer available — pick it again.' : 'The files the Attachment column names. Upload the folder once; it stays on the engine.'}
        </span>
      )}
      <div className="v-db-btns">
        <button className="v-btn sm ghost" disabled={!!busy} onClick={() => folderRef.current?.click()} style={{ justifyContent: 'center' }}>
          <Icon name="FolderOpen" size={13} /> {info ? 'Add folder…' : 'Upload folder…'}
        </button>
        <button className="v-btn sm ghost" disabled={!!busy} onClick={() => zipRef.current?.click()} style={{ justifyContent: 'center' }}>
          <Icon name="FileArchive" size={13} /> Upload zip…
        </button>
        {renders.map((rn) => (
          <button key={rn.id} className="v-btn sm ghost" disabled={!!busy} onClick={() => fromRender(rn.id)} style={{ justifyContent: 'center' }}
            title="Render every letter of this workflow's Render tool into the folder (no download / re-upload)">
            <Icon name="Sparkles" size={13} /> From Render{renders.length > 1 ? ` (${rn.label ?? rn.id})` : ''}
          </button>
        ))}
      </div>
      {busy && (
        <div className="v-src-ok">
          <Icon name="LoaderCircle" size={12} className="spin" /> {busy}
        </div>
      )}
      {error && (
        <div className="v-src-err">
          <Icon name="CircleAlert" size={12} /> {error}
        </div>
      )}
      {/* webkitdirectory lets the browser hand over a whole folder as files */}
      <input ref={folderRef} type="file" multiple style={{ display: 'none' }} onChange={onFiles}
        {...({ webkitdirectory: '', directory: '' } as Record<string, string>)} />
      <input ref={zipRef} type="file" accept=".zip" style={{ display: 'none' }} onChange={onFiles} />
    </div>
  );
}

/** Email tool action. Per-group / per-record modes are a mail merge: ALWAYS
 *  preview the recipient list (dry run) before the real send is enabled. */
export function ReportEmail({ nodeId }: { nodeId: string }) {
  const workflow = useStore((s) => s.workflow);
  const node = useStore((s) => s.workflow.nodes.find((n) => n.id === nodeId));
  const [busy, setBusy] = useState(false);
  const [preview, setPreview] = useState<EmailResult | null>(null);
  const [ok, setOk] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [showBody, setShowBody] = useState(false);
  const columnMode = node?.config.attachMode === 'column';
  const perGroup = node?.config.mode === 'perGroup' || columnMode;
  const missing = preview?.counts?.missing ?? 0;
  const skipMissing = node?.config.onMissing === 'skip';
  const blocked = columnMode && missing > 0 && !skipMissing;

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

  const counts = preview?.counts;

  return (
    <div className="v-src">
      {columnMode && <LettersBundle nodeId={nodeId} />}
      {columnMode && preview?.counts && (
        <div className={`v-mm-counts${missing ? ' warn' : ''}`}>
          <span><strong>{counts!.records.toLocaleString()}</strong> records</span>
          <span className="ok"><strong>{counts!.ready.toLocaleString()}</strong> ready</span>
          <span className={missing ? 'bad' : ''}><strong>{counts!.missing.toLocaleString()}</strong> file missing</span>
          <span className={counts!.invalid ? 'bad' : ''}><strong>{counts!.invalid.toLocaleString()}</strong> bad address</span>
        </div>
      )}
      {columnMode && preview?.records && (
        <div className="v-mm-list v-mm-table">
          {preview.records.slice(0, 200).map((r) => (
            <div key={r.row} className={`v-mm-row st-${r.status}`} title={r.subject}>
              <span className="v-mm-grp">#{r.row}</span>
              <span className="v-mm-to">{r.to || '—'}</span>
              <span className="v-mm-file">{r.attachment}</span>
              <span className={`v-mm-st ${r.status}`}>{r.status === 'ready' ? 'FOUND' : r.status === 'missing' ? 'MISSING' : 'BAD ADDRESS'}</span>
            </div>
          ))}
          {preview.records.length > 200 && <div className="v-mm-row muted">… {preview.records.length - 200} more (all counted above)</div>}
        </div>
      )}
      {columnMode && preview?.bodyPreview && (
        <details className="v-config-sql" open={showBody} onToggle={(e) => setShowBody((e.target as HTMLDetailsElement).open)}>
          <summary><Icon name="Mail" size={12} /> Body of the first email</summary>
          <iframe className="v-mm-body" title="email body" sandbox="" srcDoc={preview.bodyPreview} />
        </details>
      )}
      {perGroup ? (
        <>
          <button className="v-btn sm ghost" onClick={() => run(true)} disabled={busy} style={{ justifyContent: 'center' }}>
            {busy ? <Icon name="LoaderCircle" size={13} className="spin" /> : <Icon name="Users" size={13} />}
            {columnMode ? 'Preview (match files & recipients)' : 'Preview recipients'}
          </button>
          {preview && (
            <div className="v-mailmerge">
              <div className="v-mm-head">
                {preview.wouldSend} email{preview.wouldSend === 1 ? '' : 's'} ready
                {preview.skipped?.length ? ` · ${preview.skipped.length} skipped` : ''}
                {preview.emailDisabled ? ' · sending is switched off on this server' : ''}
              </div>
              {!columnMode && (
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
              )}
              {blocked && (
                <div className="v-src-err">
                  <Icon name="CircleAlert" size={12} /> {missing} record{missing === 1 ? '' : 's'} have no matching file. Fix the names, or set
                  “If a file is missing” to skip them.
                </div>
              )}
              <button
                className="v-btn sm"
                onClick={() => run(false)}
                disabled={busy || blocked || (preview.wouldSend ?? 0) === 0}
                style={{ justifyContent: 'center', width: '100%' }}
                title={blocked ? 'Resolve the missing files first' : undefined}
              >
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
