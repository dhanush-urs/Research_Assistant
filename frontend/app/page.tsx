"use client";

import { useState } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Search } from "lucide-react";
import ProgressTracker from "@/components/ProgressTracker";
import AgentLogs from "@/components/AgentLogs";
import ReportViewer from "@/components/ReportViewer";
import { streamResearch, ProgressEvent } from "@/lib/api";

export default function Home() {
  const [query, setQuery] = useState("");
  const [isGenerating, setIsGenerating] = useState(false);
  const [events, setEvents] = useState<ProgressEvent[]>([]);
  const [logs, setLogs] = useState<string[]>([]);
  const [report, setReport] = useState("");
  const [extractionStats, setExtractionStats] = useState<{ sources: number; words: number; time: number } | null>(null);
  const [reportData, setReportData] = useState<{ factCheck?: any; analysis?: any; duration?: number } | null>(null);

  const handleResearch = () => {
    if (!query.trim() || query.length < 3) return;
    
    setIsGenerating(true);
    setEvents([]);
    setLogs([]);
    setReport("");
    setExtractionStats(null);
    setReportData(null);
    
    const start = Date.now();
    
    streamResearch(
      query,
      (event) => {
        if (event.type === "progress" || event.type === "error") {
          setEvents(prev => [...prev, event]);
          
          if (event.agent === "extractor" && event.status === "complete") {
            const match = event.message.match(/— (\d+)\/\d+ pages successful, ([\d,]+) words extracted, (\d+)s time/);
            if (match) {
              setExtractionStats({
                sources: parseInt(match[1]),
                words: parseInt(match[2].replace(/,/g, "")),
                time: parseInt(match[3])
              });
            }
          }
        }
        if (event.type === "log" || event.type === "progress" || event.type === "error") {
          setLogs(prev => [...prev, `[${event.timestamp}] ${event.agent}: ${event.message}`]);
        }
        if (event.type === "report") {
          setReport(event.message);
          setReportData({
            factCheck: event.fact_check_stats,
            analysis: event.analysis_stats,
            evidence: event.evidence_stats,
            claims: event.claim_stats,
            duration: Math.floor((Date.now() - start) / 1000)
          });
        }
      },
      () => {
        setIsGenerating(false);
      }
    );
  };

  return (
    <main className="min-h-screen bg-gray-100 p-4 md:p-8">
      <div className="max-w-7xl mx-auto space-y-8">
        <header className="text-center space-y-4 pt-8">
          <h1 className="text-4xl font-bold tracking-tight text-gray-900">Multi-Agent Research Assistant</h1>
          <p className="text-lg text-gray-600 max-w-2xl mx-auto">
            Enter a research topic and watch four AI agents (Planner, Search, Analyst, Writer) collaborate in real-time to generate a comprehensive report.
          </p>
        </header>

        <div className="flex max-w-3xl mx-auto space-x-3 bg-white p-2 rounded-xl shadow-sm border">
          <Input 
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Enter your research topic..."
            className="text-lg border-0 focus-visible:ring-0 shadow-none px-4"
            onKeyDown={(e) => e.key === "Enter" && handleResearch()}
            disabled={isGenerating}
          />
          <Button 
            onClick={handleResearch} 
            disabled={isGenerating || query.length < 3}
            className="px-8 text-md rounded-lg"
          >
            <Search className="w-4 h-4 mr-2" />
            Research
          </Button>
        </div>

        <div className="grid grid-cols-1 xl:grid-cols-12 gap-8 h-[calc(100vh-280px)] min-h-[600px]">
          <div className="xl:col-span-4 flex flex-col space-y-6 h-full">
            <ProgressTracker events={events} />
            <AgentLogs logs={logs} />
          </div>
          <div className="xl:col-span-8 h-full">
            <ReportViewer report={report} isGenerating={isGenerating} extractionStats={extractionStats} reportData={reportData} />
          </div>
        </div>
      </div>
    </main>
  );
}
