import React from 'react';

type State = { error: Error | null };

export default class AppErrorBoundary extends React.Component<React.PropsWithChildren, State> {
  state: State = { error: null };

  static getDerivedStateFromError(error: Error): State {
    return { error };
  }

  componentDidCatch(error: Error) {
    console.error('Research Diary render failed', error);
  }

  render() {
    if (!this.state.error) return this.props.children;

    return (
      <main className="app-error-fallback" role="alert">
        <h1>页面渲染遇到问题</h1>
        <p>当前数据仍保存在浏览器中。刷新页面后可继续使用。</p>
        <button type="button" onClick={() => window.location.reload()}>刷新页面</button>
      </main>
    );
  }
}
