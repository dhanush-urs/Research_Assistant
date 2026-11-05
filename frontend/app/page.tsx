"use client";

import { useState } from "react";
import { Search, Command, Activity, Sparkles, ArrowRight } from "lucide-react";
import { motion, AnimatePresence } from "framer-motion";
import { streamResearch, ProgressEvent } from "@/lib/api";

import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Badge } from "@/components/ui/badge";

import PipelineTimeline from "@/components/PipelineTimeline";
import AgentLogs from "@/components/AgentLogs";
import ReportViewer from "@/components/ReportViewer";

import FindingsView from "@/components/FindingsView";
import SourceExplorer from "@/components/SourceExplorer";
import ETAEstimator from "@/components/ETAEstimator";

export default function Home() {
  const [query, setQuery] = useState("");
  const [pipelineState, setPipelineState] = useState<"IDLE" | "INITIALIZING" | "RUNNING" | "COMPLETED" | "FAILED" | "PARTIAL_SUCCESS" | "CANCELLED">("IDLE");
  const [hasError, setHasError] = useState(false);
  const [startTime, setStartTime] = useState<number | null>(null);
  const [liveMetrics, setLiveMetrics] = useState({ sources: 0, words: 0, claims: 0, confidence: 0 });
  
  const [events, setEvents] = useState<ProgressEvent[]>([]);
  const [logs, setLogs] = useState<ProgressEvent[]>([]);
  const [report, setReport] = useState("");
  const [extractionStats, setExtractionStats] = useState<{ sources: number; words: number; time: number } | null>(null);
  const [reportData, setReportData] = useState<{ factCheck?: any; analysis?: any; evidence?: any; claims?: any; consensus?: any; sources?: any; extraction?: any; duration?: number } | null>(null);
  const [statusMessage, setStatusMessage] = useState("");

  // Helper to enforce terminal state monotonicity
  const setPipelineStateMonotonic = (newState: typeof pipelineState) => {
    setPipelineState(prev => {
      // Terminal states are final - cannot transition out of them
      if (prev === "COMPLETED" || prev === "FAILED" || prev === "CANCELLED") {
        return prev;
      }
      // Only allow COMPLETED from RUNNING or INITIALIZING
      if (newState === "COMPLETED" && prev !== "RUNNING" && prev !== "INITIALIZING") {
        return prev;
      }
      // Only allow FAILED from RUNNING or INITIALIZING
      if (newState === "FAILED" && prev !== "RUNNING" && prev !== "INITIALIZING") {
        return prev;
      }
      // Only allow CANCELLED from RUNNING or INITIALIZING
      if (newState === "CANCELLED" && prev !== "RUNNING" && prev !== "INITIALIZING") {
        return prev;
      }
      return newState;
    });
  };

  const handleResearch = (overrideQuery?: string) => {
    const q = overrideQuery || query;
    if (!q.trim() || q.length < 3) return;
    
    if (!overrideQuery) setQuery(q);
    setPipelineStateMonotonic("INITIALIZING");
    setEvents([]);
    setLogs([]);
    setReport("");
    setExtractionStats(null);
    setReportData(null);
    setHasError(false);
    setLiveMetrics({ sources: 0, words: 0, claims: 0, confidence: 0 });
    setStatusMessage("Initializing Agent OS...");
    
    const start = Date.now();
    setStartTime(start);
    
    streamResearch(
      q,
      (event) => {
        if (event.type === "state") {
          // Only transition if not already terminal
          setPipelineState(prev => {
            if (prev === "FAILED" || prev === "COMPLETED" || prev === "CANCELLED") return prev;
            return event.status as any;
          });
          if (event.status === "FAILED") {
            setHasError(true);
          }
          // Add state events to events array for ETAEstimator to track run_started_at
          setEvents(prev => [...prev, event]);
        }
        else if (event.type === "progress" || event.type === "error") {
          setEvents(prev => [...prev, event]);
          if (event.status === "error" || event.type === "error") {
            setReport(event.message); // Temporarily store error message in report for ReportViewer to pick up if it halts.
            setHasError(true);
            setPipelineStateMonotonic("FAILED");
          }
          setStatusMessage(event.message || "Processing...");
          
          if (event.metrics) {
            console.log(`[${new Date().toISOString()}] system: METRIC_UPDATE_RECEIVED`, event.metrics);
            setLiveMetrics(prev => ({
              ...prev,
              sources: event.metrics?.sources_found ?? prev.sources,
              words: event.metrics?.words_extracted ?? prev.words,
              claims: event.metrics?.claims_extracted ?? prev.claims,
              confidence: (event.metrics as any)?.confidence ?? prev.confidence,
            }));
          }
          
          if (event.agent === "extractor" && event.status === "complete") {
            const match = event.message?.match(/— (\d+)\/\d+ pages successful, ([\d,]+) words extracted, (\d+)s time/);
            if (match) {
              setExtractionStats({
                sources: parseInt(match[1]),
                words: parseInt(match[2].replace(/,/g, "")),
                time: parseInt(match[3])
              });
            }
          }
        }
        // Handle heartbeat events to keep connection alive
        else if (event.type === "heartbeat") {
          // Silently ignore heartbeats, they just keep the connection alive
          console.log(`[${new Date().toISOString()}] Heartbeat received`);
        }
        // Handle stream end event
        else if (event.type === "stream_end") {
          console.log(`[${new Date().toISOString()}] Stream ended normally`);
        }
        // Handle stream cancellation with terminal reason
        else if (event.type === "stream_cancelled") {
          console.warn(`[${new Date().toISOString()}] Stream was cancelled:`, event.terminal_reason);
          setPipelineStateMonotonic("CANCELLED");
          setHasError(true);
        }
        if (event.type === "log" || event.type === "progress" || event.type === "error") {
          setLogs(prev => {
            const next = [...prev, event];
            return next.length > 500 ? next.slice(next.length - 500) : next;
          });
        }
        if (event.type === "report") {
          setReport(event.message);
          const e = event as any;
          setReportData({
            factCheck: e.fact_check_stats,
            analysis: e.analysis_stats,
            evidence: e.evidence_stats,
            consensus: e.consensus_stats,
            claims: e.claim_stats,
            sources: e.sources_stats,
            extraction: e.extraction_stats,
            duration: Math.floor((Date.now() - start) / 1000)
          });
        }
      },
      () => {
        // onComplete callback - only set COMPLETED if not already terminal
        setPipelineState(prev => {
          if (prev === "FAILED" || prev === "CANCELLED") return prev;
          return "COMPLETED";
        });
        setHasError(prevError => {
          if (!prevError) {
            setStatusMessage("Research Complete");
          } else {
            setStatusMessage("Pipeline Halted due to Error");
          }
          return prevError;
        });
      }
    );
  };

  return (
    <div className="flex flex-col h-screen bg-[#09090B] bg-[linear-gradient(to_right,#8080800A_1px,transparent_1px),linear-gradient(to_bottom,#8080800A_1px,transparent_1px)] bg-[size:24px_24px] text-foreground overflow-hidden font-sans selection:bg-white/20 selection:text-white">
      
      {/* Top Navigation - Always present but styled minimally */}
      <header className="flex-none flex items-center justify-between px-6 py-4 border-b border-white/5 bg-background/80 backdrop-blur-md z-20">
        <div className="flex items-center space-x-3">
          <div className="w-8 h-8 rounded-md bg-white/10 flex items-center justify-center border border-white/10">
            <Command className="w-4 h-4 text-white" />
          </div>
          <h1 className="font-semibold tracking-tight text-sm text-white/90">Agent OS</h1>
        </div>
        
        <AnimatePresence>
          {pipelineState !== "IDLE" && (
            <motion.div 
              initial={{ opacity: 0, y: -10 }}
              animate={{ opacity: 1, y: 0 }}
              className="flex items-center space-x-6"
            >
              <div className="flex items-center space-x-2 text-xs">
                <span className="text-white/40 uppercase tracking-wider font-semibold">Status</span>
                {pipelineState === "RUNNING" || pipelineState === "INITIALIZING" ? (
                  <div className="flex items-center px-2 py-1 rounded-md bg-red-950/30 text-red-600 border border-red-900/50">
                    <span className="w-1.5 h-1.5 rounded-full bg-red-600 mr-2 animate-pulse shadow-[0_0_8px_rgba(220,38,38,0.8)]" />
                    {pipelineState === "INITIALIZING" ? "Initializing" : "Running"}
                  </div>
                ) : pipelineState === "FAILED" || pipelineState === "CANCELLED" ? (
                  <div className="flex items-center px-2 py-1 rounded-md bg-red-950/30 text-red-600 border border-red-900/50">
                    <span className="w-1.5 h-1.5 rounded-full bg-red-600 mr-2" />
                    Failed
                  </div>
                ) : (
                  <div className="flex items-center px-2 py-1 rounded-md bg-white/5 text-white/40 border border-white/10">
                    <span className="w-1.5 h-1.5 rounded-full bg-white/20 mr-2" />
                    Complete
                  </div>
                )}
              </div>
              
              <div className="flex items-center space-x-2 text-xs">
                <span className="text-white/40 uppercase tracking-wider font-semibold">Provider</span>
                <div className="flex items-center px-2 py-1 rounded-md bg-white/5 text-white/70 border border-white/10">
                  <Activity className="w-3 h-3 mr-1.5 text-white/40" />
                  Healthy
                </div>
              </div>
            </motion.div>
          )}
        </AnimatePresence>
      </header>

      <AnimatePresence mode="wait">
        {pipelineState === "IDLE" ? (
          /* HERO STATE (ONBOARDING) */
          <motion.main 
            key="hero"
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            exit={{ opacity: 0, scale: 0.98, filter: "blur(4px)" }}
            transition={{ duration: 0.4, ease: "easeInOut" }}
            className="flex-1 flex flex-col items-center justify-center p-6 relative overflow-hidden"
          >
            <motion.div 
              initial={{ y: 20, opacity: 0 }}
              animate={{ y: 0, opacity: 1 }}
              transition={{ delay: 0.1, duration: 0.5 }}
              className="text-center max-w-3xl w-full space-y-8 relative z-10"
            >
              <div className="space-y-4">
                <div className="inline-flex items-center justify-center px-3 py-1 rounded-full border border-white/10 bg-white/5 text-xs font-medium text-white/70 backdrop-blur-md mb-4">
                  <Sparkles className="w-3 h-3 mr-2 text-red-600" />
                  Multi-Agent Reasoning Engine
                </div>
                <h2 className="text-5xl md:text-6xl font-bold tracking-tight text-white drop-shadow-sm">
                  Research Anything.
                </h2>
                <p className="text-lg text-white/50 max-w-xl mx-auto font-light leading-relaxed">
                  Generate comprehensive, evidence-backed reports using a pipeline of autonomous AI agents working in tandem.
                </p>
              </div>

              {/* Large Hero Search */}
              <motion.div layoutId="search-container" className="relative group max-w-2xl mx-auto">
                <div className="relative flex items-center bg-[#09090B] border border-white/10 rounded-2xl overflow-hidden shadow-2xl transition-all duration-300 focus-within:border-white/20 focus-within:bg-[#111113]">
                  <Search className="w-6 h-6 text-white/30 ml-6" />
                  <input 
                    type="text"
                    value={query}
                    onChange={(e) => setQuery(e.target.value)}
                    onKeyDown={(e) => e.key === "Enter" && handleResearch()}
                    placeholder="Ask a complex question..."
                    className="w-full bg-transparent border-none py-6 pl-4 pr-32 text-lg text-white placeholder-white/20 focus:outline-none focus:ring-0"
                  />
                  <button 
                    onClick={() => handleResearch()} 
                    disabled={query.length < 3}
                    className="absolute right-3 top-1/2 -translate-y-1/2 p-2.5 bg-white text-black rounded-xl hover:bg-white/90 disabled:opacity-50 disabled:hover:bg-white transition-all duration-200"
                  >
                    <ArrowRight className="w-5 h-5" />
                  </button>
                </div>
              </motion.div>
            </motion.div>
          </motion.main>
        ) : (
          /* WORKSPACE STATE */
          <motion.main 
            key="workspace"
            initial={{ opacity: 0, y: 20 }}
            animate={{ opacity: 1, y: 0 }}
            transition={{ duration: 0.5, ease: "easeOut" }}
            className="flex-1 flex overflow-hidden bg-transparent"
          >
            {/* 320px Fixed Sidebar */}
            <div className="w-[320px] flex-none border-r border-white/5 bg-[#111113] flex flex-col overflow-hidden relative z-10">
              <div className="flex-1 overflow-y-auto p-4 space-y-6 custom-scrollbar">
                <div className="space-y-3">
                  <h3 className="text-[11px] font-semibold uppercase tracking-widest text-white/30 px-1">Execution Status</h3>
                  <ETAEstimator events={events} _isGenerating={pipelineState === "RUNNING"} hasStarted={pipelineState !== ("IDLE" as any)} startTime={startTime} pipelineState={pipelineState} />
                </div>

                {/* Metrics */}
                <div className="space-y-3">
                  <h3 className="text-[11px] font-semibold uppercase tracking-widest text-white/30 px-1">Live Metrics</h3>
                </div>
                
                {/* Pipeline */}
                <div className="space-y-3">
                  <h3 className="text-[11px] font-semibold uppercase tracking-widest text-white/30 px-1">Pipeline State</h3>
                  <PipelineTimeline events={events} />
                </div>
              </div>

              {/* Terminal Logs (Fixed Height at Bottom of Sidebar) */}
              <div className="h-[280px] flex-none border-t border-white/5 bg-[#09090B]">
                <AgentLogs logs={logs} />
              </div>
            </div>

            {/* Main Content Area */}
            <div className="flex-1 flex flex-col relative overflow-hidden bg-background">
              
              {/* Workspace Search Header */}
              <div className="flex-none p-4 border-b border-white/5 bg-[#111113]/50 backdrop-blur-sm z-10">
                <motion.div layoutId="search-container" className="relative max-w-4xl mx-auto">
                  <Search className="absolute left-4 top-1/2 -translate-y-1/2 w-4 h-4 text-white/30" />
                  <input 
                    type="text"
                    value={query}
                    onChange={(e) => setQuery(e.target.value)}
                    onKeyDown={(e) => e.key === "Enter" && handleResearch()}
                    disabled={pipelineState === "RUNNING" || pipelineState === "INITIALIZING"}
                    placeholder="Search again..."
                    className="w-full bg-[#18181B] border border-white/10 rounded-xl py-3 pl-11 pr-24 text-sm text-white shadow-inner focus:outline-none focus:border-white/20 transition-colors disabled:opacity-50"
                  />
                  <button 
                    onClick={() => handleResearch()} 
                    disabled={pipelineState === "RUNNING" || pipelineState === "INITIALIZING" || query.length < 3}
                    className="absolute right-2 top-1/2 -translate-y-1/2 px-3 py-1.5 bg-white text-black text-xs font-semibold rounded-lg hover:bg-white/90 disabled:opacity-50 transition-colors"
                  >
                    Run
                  </button>
                </motion.div>
              </div>

              {/* Tabs Content */}
              <div className="flex-1 overflow-hidden p-0 relative">
                
                <Tabs defaultValue="report" className="h-full flex flex-col">
                  <div className="px-6 pt-4 flex-none z-10">
                    <TabsList className="bg-transparent border-b border-white/10 w-full justify-start rounded-none p-0 h-auto space-x-6">
                      <TabsTrigger 
                        value="report" 
                        className="rounded-none border-b-2 border-transparent data-[state=active]:border-white data-[state=active]:bg-transparent data-[state=active]:text-white text-white/50 pb-3 pt-2 px-1"
                      >
                        Final Report
                      </TabsTrigger>
                      <TabsTrigger 
                        value="sources" 
                        className="rounded-none border-b-2 border-transparent data-[state=active]:border-white data-[state=active]:bg-transparent data-[state=active]:text-white text-white/50 pb-3 pt-2 px-1"
                      >
                        Sources Explorer
                      </TabsTrigger>
                      <TabsTrigger 
                        value="findings" 
                        className="rounded-none border-b-2 border-transparent data-[state=active]:border-white data-[state=active]:bg-transparent data-[state=active]:text-white text-white/50 pb-3 pt-2 px-1"
                      >
                        Analysis Findings
                      </TabsTrigger>
                    </TabsList>
                  </div>
                  
                  <div className="flex-1 min-h-0 overflow-hidden relative z-10">
                    <TabsContent value="report" className="h-full m-0 border-0 p-0 outline-none data-[state=active]:flex flex-col flex-1 min-h-0">
                      <ReportViewer report={report} isGenerating={pipelineState === "RUNNING"} statusMessage={statusMessage} hasError={hasError} reportData={reportData} />
                    </TabsContent>
                    
                    <TabsContent value="sources" className="h-full m-0 border-0 p-0 outline-none data-[state=active]:flex flex-col flex-1 min-h-0">
                      <SourceExplorer reportData={reportData} extractionStats={extractionStats} />
                    </TabsContent>

                    <TabsContent value="findings" className="h-full m-0 border-0 p-0 outline-none data-[state=active]:flex flex-col flex-1 min-h-0">
                      <FindingsView reportData={reportData} />
                    </TabsContent>
                  </div>
                </Tabs>
              </div>

            </div>
          </motion.main>
        )}
      </AnimatePresence>
    </div>
  );
}
