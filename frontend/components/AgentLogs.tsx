import { useEffect, useRef } from "react";
import { ScrollArea } from "./ui/scroll-area";

interface AgentLogsProps {
  logs: string[];
}

export default function AgentLogs({ logs }: AgentLogsProps) {
  const scrollRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (scrollRef.current) {
      const scrollContainer = scrollRef.current.querySelector('[data-radix-scroll-area-viewport]');
      if (scrollContainer) {
        scrollContainer.scrollTop = scrollContainer.scrollHeight;
      }
    }
  }, [logs]);

  const getAgentColor = (agent: string) => {
    switch (agent.toLowerCase()) {
      case "planner": return "text-purple-600";
      case "search": return "text-blue-600";
      case "extractor": return "text-teal-600";
      case "analyst": return "text-orange-600";
      case "writer": return "text-green-600";
      case "system": return "text-red-600";
      default: return "text-gray-700";
    }
  };

  return (
    <div className="flex flex-col space-y-2 p-4 border rounded-lg bg-gray-50 h-[300px]">
      <h3 className="font-semibold text-lg">Agent Logs</h3>
      <ScrollArea className="flex-1 rounded-md border bg-white p-4" ref={scrollRef}>
        {logs.length === 0 ? (
          <p className="text-gray-400 text-sm">No logs yet...</p>
        ) : (
          <div className="space-y-1">
            {logs.map((log, index) => {
              const match = log.match(/\[(.*?)\] (.*?): (.*)/);
              if (!match) return <div key={index} className="text-sm font-mono">{log}</div>;
              
              const [, timestamp, agent, message] = match;
              const date = new Date(timestamp);
              const timeStr = date.toLocaleTimeString([], { hour12: false });
              
              let msgColor = "";
              if (agent === "extractor") {
                if (message.includes("Extracted ") && !message.includes("Processing")) msgColor = "text-green-600";
                else if (message.includes("✗") || message.includes("Failed")) msgColor = "text-red-600";
                else if (message.includes("Processing URL")) msgColor = "text-gray-500";
              }
              
              return (
                <div key={index} className="text-sm font-mono break-words">
                  <span className="text-gray-400">[{timeStr}]</span>{" "}
                  <span className={`font-semibold capitalize ${getAgentColor(agent)}`}>{agent}</span>:{" "}
                  <span className={msgColor}>{message}</span>
                </div>
              );
            })}
          </div>
        )}
      </ScrollArea>
    </div>
  );
}
