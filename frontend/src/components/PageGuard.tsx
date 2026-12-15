// 作者: Niles Yang，商用必究
import { Component, type ErrorInfo, type ReactNode } from "react";

/** 挡在每一页外面：哪一页画错了，只在这一页里说一声，不整个白屏。
 *
 * 左边栏还在，换到别的页面照常能用；点“再试一次”把这一页重新画。 */
export default class PageGuard extends Component<
  { children: ReactNode },
  { failed: string | null }
> {
  state: { failed: string | null } = { failed: null };

  static getDerivedStateFromError(error: unknown) {
    return {
      failed: error instanceof Error ? error.message : String(error),
    };
  }

  componentDidCatch(error: unknown, info: ErrorInfo) {
    // 出错的那一块画在哪一行：留在控制台里，对着代码好找。
    console.error("这一页没画出来", error, info.componentStack);
  }

  render() {
    if (this.state.failed === null) return this.props.children;
    return (
      <section className="card">
        <h2>这一页出了错，没能画出来</h2>
        <p className="muted">
          别的页面不受影响。刷新一下还这样的话，把下面这一句记下来。
        </p>
        <p className="small">{this.state.failed}</p>
        <button
          type="button"
          className="button primary"
          onClick={() => this.setState({ failed: null })}
        >
          再试一次
        </button>
      </section>
    );
  }
}
