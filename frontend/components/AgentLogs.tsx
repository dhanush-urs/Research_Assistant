import { useEffect, useRef } from "react";
import { Terminal } from "lucide-react";
import { cn } from "@/lib/utils";

import { ProgressEvent } from "@/lib/api";

interface AgentLogsProps {
  logs: ProgressEvent[];
}

export default function AgentLogs({ logs }: AgentLogsProps) {
  const scrollRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (scrollRef.current) {
      scrollRef.current.scrollTop = scrollRef.current.scrollHeight;
    }
  }, [logs]);

  const getStatusColor = (statusLabel: string) => {
    switch (statusLabel) {
      case "running": case "progress": case "started": return "text-red-600";
      case "complete": case "success": case "completed": return "text-white/40";
      case "error": case "failed": return "text-red-600";
      case "warning": return "text-red-800";
      default: return "text-white/20";
    }
  };

  const formatEvent = (log: ProgressEvent) => {
    const time = log.timestamp ? log.timestamp.split("T")[1]?.split(".")[0] || log.timestamp : "";
    let label: string = log.status;
    let msg = log.message;

    // Map internal macro states
    if (msg.endsWith("_STARTED")) {
      label = "started";
      msg = "Agent execution initialized.";
    } else if (msg.endsWith("_COMPLETED")) {
      label = "completed";
      msg = "Agent execution finalized.";
    } else if (label === "running") {
      label = "progress";
    } else if (label === "complete") {
      label = "completed";
    } else if (label === "error") {
      label = "failed";
    }

    return { time, agent: log.agent, label, msg };
  };

  return (
    <div className="flex flex-col h-full bg-[#09090B] relative">
      <div className="flex items-center space-x-2 px-4 py-2 border-b border-white/5 bg-[#111113]">
        <Terminal className="w-3.5 h-3.5 text-white/30" />
        <h3 className="font-mono text-[10px] font-semibold text-white/40 uppercase tracking-widest">Execution Logs</h3>
        <div className="flex-1" />
        <div className="flex space-x-1.5 opacity-40 hover:opacity-100 transition-opacity">
          <div className="w-2 h-2 rounded-full bg-red-500" />
          <div className="w-2 h-2 rounded-full bg-yellow-500" />
          <div className="w-2 h-2 rounded-full bg-green-500" />
        </div>
      </div>
      
      <div 
        ref={scrollRef}
        className="flex-1 p-3 overflow-y-auto space-y-1 font-mono text-[11px] leading-relaxed custom-scrollbar"
      >
        {logs.length === 0 ? (
          <div className="text-white/20 italic h-full flex items-center justify-center">
            Awaiting process execution...
          </div>
        ) : (
          logs.map((log, index) => {
            const { time, agent, label, msg } = formatEvent(log);
            return (
              <div key={index} className="flex space-x-3 items-start break-words hover:bg-white/5 px-2 py-0.5 rounded-sm transition-colors -mx-2 group">
                <span className="text-white/20 shrink-0 select-none group-hover:text-white/30 transition-colors w-[60px]">[{time}]</span>
                <span className="text-white/40 font-medium shrink-0 w-[100px] truncate">{agent}</span>
                <span className={cn("font-medium shrink-0 w-[80px]", getStatusColor(label))}>
                  {label}
                </span>
                <span className="text-white/60 flex-1 group-hover:text-white/80 transition-colors">{msg}</span>
              </div>
            );
          })
        )}
      </div>
    </div>
  );
}
