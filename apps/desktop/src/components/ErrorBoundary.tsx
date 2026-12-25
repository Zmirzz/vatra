import { Component, type ReactNode } from "react";
import { copy } from "../copy";

/** One page that breaks shows what happened and a way on, instead of leaving an empty window. */
export class ErrorBoundary extends Component<{ children: ReactNode; resetKey?: string }, { error: Error | null }> {
  state: { error: Error | null } = { error: null };
  static getDerivedStateFromError(error: Error) { return { error }; }
  componentDidUpdate(before: { resetKey?: string }) {
    if (this.state.error && before.resetKey !== this.props.resetKey) this.setState({ error: null });
  }
  render() {
    if (!this.state.error) return this.props.children;
    return (
      <div className="page-broken" role="alert">
        <h2>{copy.pageBroken.title}</h2>
        <p>{copy.pageBroken.help}</p>
        <button type="button" className="primary" onClick={() => this.setState({ error: null })}>{copy.retry}</button>
        <details><summary>{copy.details}</summary><pre>{this.state.error.message}</pre></details>
      </div>
    );
  }
}
