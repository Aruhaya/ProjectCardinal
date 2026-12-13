import { Component, type ErrorInfo, type ReactNode } from "react";

interface ErrorBoundaryProps {
  children: ReactNode;
  title?: string;
}

interface ErrorBoundaryState {
  hasError: boolean;
  message: string;
}

export class ErrorBoundary extends Component<ErrorBoundaryProps, ErrorBoundaryState> {
  state: ErrorBoundaryState = { hasError: false, message: "" };

  static getDerivedStateFromError(error: Error): ErrorBoundaryState {
    return {
      hasError: true,
      message: error?.message || "Unexpected rendering error",
    };
  }

  componentDidCatch(error: Error, info: ErrorInfo) {
    console.error("[ProjectYui UI ErrorBoundary]", error, info.componentStack);
  }

  render() {
    if (this.state.hasError) {
      return (
        <div
          className="min-h-screen w-full flex items-center justify-center p-6"
          style={{ backgroundColor: "#0b0d17", color: "#e6ecff" }}
        >
          <div className="max-w-md w-full rounded-2xl bg-[#121526] border border-rose-400/40 p-5 space-y-3 shadow-[0_0_32px_rgba(244,63,94,0.2)]">
            <h2
              className="text-sm font-bold tracking-wider text-rose-200"
              style={{ fontFamily: "var(--font-heading)" }}
            >
              {this.props.title || "UI RECOVERY MODE"}
            </h2>
            <p className="text-xs text-slate-300 font-mono break-words bg-[#0b0d17] p-3 rounded-xl border border-white/10">
              {this.state.message}
            </p>
            <button
              type="button"
              onClick={() => window.location.reload()}
              className="px-4 py-2 rounded-xl bg-cyan-500/20 hover:bg-cyan-500/30 border border-cyan-400/40 text-xs font-semibold text-cyan-100 cursor-pointer"
            >
              Reload View
            </button>
          </div>
        </div>
      );
    }
    return this.props.children;
  }
}
