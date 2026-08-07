import { Icon } from '../../shared/ui/Icon';
import type { RunMessage } from '../../shared/types';

const meta = {
  info: { icon: 'Info', cls: 'info' },
  ok: { icon: 'CircleCheck', cls: 'ok' },
  warn: { icon: 'TriangleAlert', cls: 'warn' },
  error: { icon: 'CircleX', cls: 'error' },
} as const;

export function MessagesView({ messages }: { messages: RunMessage[] }) {
  if (!messages.length) {
    return (
      <div className="v-grid-empty">
        <Icon name="ScrollText" size={26} />
        <p>Run the workflow to see execution messages, timings, and warnings.</p>
      </div>
    );
  }
  return (
    <div className="v-messages">
      {messages.map((m) => {
        const mm = meta[m.level];
        return (
          <div className={`v-msg ${mm.cls}`} key={m.id}>
            <Icon name={mm.icon} size={13} className="v-msg-ico" />
            {m.tool && <span className="v-msg-tool">{m.tool}</span>}
            <span className="v-msg-text">{m.text}</span>
            <span className="v-msg-time num">{m.t.toFixed(0)}ms</span>
          </div>
        );
      })}
    </div>
  );
}
