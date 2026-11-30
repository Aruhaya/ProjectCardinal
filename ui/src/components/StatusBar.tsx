import { Cpu, HardDrive, Settings, Wallet } from "lucide-react";
import type { Budget, SystemStats } from "../types";

interface StatusBarProps {
  systemStats: SystemStats | null;
  budget: Budget | null;
}

export function StatusBar({ systemStats, budget }: StatusBarProps) {
  const spent = budget?.spent ?? 0;
  const limit = budget?.limit ?? 2000;
  const budgetPct = limit > 0 ? (spent / limit) * 100 : 0;

  const budgetColor =
    budgetPct >= 100
      ? "text-rose-400"
      : budgetPct >= 80
      ? "text-amber-400"
      : "text-emerald-400";

  return (
    <header className="px-4 py-3 border-b border-white/10 bg-[#0d0d16]/90 backdrop-blur-xl flex items-center justify-between">
      <div className="flex items-center gap-2">
        <div className="w-2 h-2 rounded-full bg-cyan-400 shadow-[0_0_8px_#00d4ff]" />
        <h1
          className="text-sm font-bold tracking-wider text-slate-100"
          style={{ fontFamily: "var(--font-heading)" }}
        >
          PROJECT YUI
        </h1>
      </div>

      <div className="flex items-center gap-3 text-[11px] text-slate-400">
        {systemStats && (
          <>
            <span className="flex items-center gap-1" title="CPU Usage">
              <Cpu className="w-3.5 h-3.5 text-cyan-400" />
              {Math.round(systemStats.cpu_percent)}%
            </span>
            <span className="flex items-center gap-1" title="RAM Usage">
              <HardDrive className="w-3.5 h-3.5 text-purple-400" />
              {Math.round(systemStats.ram_percent)}%
            </span>
          </>
        )}

        <span
          className={`flex items-center gap-1 font-medium ${budgetColor}`}
          title="Monthly Cloud API Spend"
        >
          <Wallet className="w-3.5 h-3.5" />₹{spent.toFixed(0)}/{limit.toFixed(0)}
        </span>

        <button
          type="button"
          title="Settings"
          className="p-1 rounded-lg hover:bg-white/10 text-slate-400 hover:text-slate-200 transition-colors cursor-pointer"
        >
          <Settings className="w-3.5 h-3.5" />
        </button>
      </div>
    </header>
  );
}
