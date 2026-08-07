import { Component, type ErrorInfo, type ReactNode } from 'react';
import { Icon } from './Icon';

interface Props {
  children: ReactNode;
  /** Optional label for the region that failed (e.g. "preview", "canvas"). */
  where?: string;
  /** When this key changes, the boundary resets and re-renders its children. */
  resetKey?: string | number;
}
interface State {
  error: Error | null;
}

/**
 * Catches render errors in a subtree so a single component fault degrades that
 * panel gracefully instead of blanking the entire app. Auto-recovers when
 * `resetKey` changes (e.g. the user selects a different node / re-runs).
 */
export class ErrorBoundary extends Component<Props, State> {
  state: State = { error: null };

  static getDerivedStateFromError(error: Error): State {
    return { error };
  }

  componentDidCatch(error: Error, info: ErrorInfo): void {
    // keep a breadcrumb in the console for debugging; never throws
    console.error(`[Velocity] ${this.props.where ?? 'component'} crashed:`, error, info.componentStack);
  }

  componentDidUpdate(prev: Props): void {
    if (prev.resetKey !== this.props.resetKey && this.state.error) {
      this.setState({ error: null });
    }
  }

  render(): ReactNode {
    if (this.state.error) {
      return (
        <div className="v-errbound">
          <Icon name="TriangleAlert" size={22} />
          <p className="v-errbound-ttl">This panel hit an error{this.props.where ? ` (${this.props.where})` : ''}.</p>
          <p className="v-errbound-msg">{this.state.error.message}</p>
          <button className="v-btn sm" onClick={() => this.setState({ error: null })}>
            <Icon name="RotateCcw" size={13} /> Retry
          </button>
        </div>
      );
    }
    return this.props.children;
  }
}
