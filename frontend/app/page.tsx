"use client";

import { useEffect, useRef, useState } from "react";
import { Search, Command, Activity, Sparkles, ArrowRight, Square, History } from "lucide-react";
import { motion, AnimatePresence } from "framer-motion";
import { streamResearch, getProviderStatus, getSession, ProgressEvent, StreamHandle } from "@/lib/api";

import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";

import PipelineTimeline from "@/components/PipelineTimeline";
import AgentLogs from "@/components/AgentLogs";
import ReportViewer from "@/components/ReportViewer";
import FindingsView from "@/components/FindingsView";
import SourceExplorer from "@/components/SourceExplorer";
import ETAEstimator from "@/components/ETAEstimator";
import FollowUpChat from "@/components/FollowUpChat";
import HypothesesView from "@/components/HypothesesView";
import EvidenceGraphCanvas from "@/components/EvidenceGraphCanvas";
import SessionHistoryDrawer from "@/components/SessionHistoryDrawer";

const ACTIVE_STAGE_STATES = new Set([
  "INITIALIZING",
  "RUNNING",
  "PLANNING",
  "SEARCHING",
  "EXTRACTING",
  "FACT_CHECKING",
  "CLAIM_EXTRACTION",
  "CLAIM_VERIFICATION",
  "ANALYZING",
  "VALIDATING",
  "WRITING",
]);

export default function Home() {
  const [query, setQuery] = useState("");
  const [pipelineState, setPipelineState] = useState<"IDLE" | "INITIALIZING" | "RUNNING" | "COMPLETED" | "FAILED" | "PARTIAL_SUCCESS" | "CANCELLED">("IDLE");
  const [hasError, setHasError] = useState(false);
  const [startTime, setStartTime] = useState<number | null>(null);
  const [sessionId, setSessionId] = useState<string | null>(null);
  const [providerHealth, setProviderHealth] = useState<string>("checking");
  const [historyOpen, setHistoryOpen] = useState(false);
  const [liveMetrics, setLiveMetrics] = useState({ sources: 0, extracted: 0, words: 0, claims: 0, verified: 0, findings: 0 });

  const [events, setEvents] = useState<ProgressEvent[]>([]);
  const [logs, setLogs] = useState<ProgressEvent[]>([]);
  const [report, setReport] = useState("");
  const [extractionStats, setExtractionStats] = useState<{ sources: number; words: number; time: number } | null>(null);
  const [reportData, setReportData] = useState<{
    factCheck?: any;
    analysis?: any;
    evidence?: any;
    claims?: any;
    consensus?: any;
    sources?: any;
    extraction?: any;
    health?: any;
    metrics?: any;
    duration?: number;
  } | null>(null);
  const [statusMessage, setStatusMessage] = useState("");

  const activeStreamRef = useRef<StreamHandle | null>(null);

  useEffect(() => {
    let mounted = true;
    const poll = () => {
      getProviderStatus().then((res) => {
        if (mounted) setProviderHealth(res.overall || "offline");
      });
    };
    poll();
    const id = setInterval(poll, 30000);
    return () => {
      mounted = false;
      clearInterval(id);
    };
  }, []);

  const setPipelineStateMonotonic = (newState: typeof pipelineState) => {
    setPipelineState((prev) => {
      if (prev === "COMPLETED" || prev === "FAILED" || prev === "CANCELLED") return prev;
      return newState;
    });
  };

  const handleCancel = () => {
    if (activeStreamRef.current) {
      activeStreamRef.current.cancel();
      activeStreamRef.current = null;
    }
    setPipelineStateMonotonic("CANCELLED");
    setStatusMessage("Research cancelled by user.");
  };

  const handleOpenSavedSession = async (id: string) => {
    try {
      const data = await getSession(id);
      const arts = (data.artifacts || {}) as Record<string, any>;
      const m = (arts.metrics || (data.metadata as any)?.metrics || {}) as Record<string, any>;
      setQuery(data.query || "");
      setSessionId(data.id);
      setReport(data.report || "");
      setHasError(false);
      setEvents([]);
      setLogs([]);
      setStartTime(null);
      setPipelineState("COMPLETED");
      setStatusMessage("Loaded saved session");
      setLiveMetrics({
        sources: Number(m.sources_found ?? arts.sources?.sources?.length ?? 0),
        extracted: Number(m.documents_extracted ?? arts.extraction?.total_successful ?? 0),
        words: Number(m.words_extracted ?? arts.extraction?.total_words_extracted ?? 0),
        claims: Number(m.claims_extracted ?? arts.extracted_claims?.total_extracted ?? 0),
        verified: Number(m.claims_verified ?? arts.claims?.verified_claims?.length ?? 0),
        findings: Number(m.findings ?? arts.consensus?.total_findings ?? 0),
      });
      setReportData({
        factCheck: arts.fact_check,
        analysis: arts.analysis,
        evidence: arts.evidence_graph,
        consensus: arts.consensus,
        claims: arts.claims,
        sources: arts.sources,
        extraction: arts.extraction,
        health: (data.metadata as any)?.health || {},
        metrics: m,
      });
    } catch (err: unknown) {
      setStatusMessage(err instanceof Error ? err.message : String(err));
    }
  };

  const handleResearch = (overrideQuery?: string) => {
    const q = overrideQuery || query;
    if (!q.trim() || q.trim().length < 3) return;
    if (pipelineState === "RUNNING" || pipelineState === "INITIALIZING") return;

    if (!overrideQuery) setQuery(q);
    setPipelineState("INITIALIZING");
    setEvents([]);
    setLogs([]);
    setReport("");
    setSessionId(null);
    setExtractionStats(null);
    setReportData(null);
    setHasError(false);
    setLiveMetrics({ sources: 0, extracted: 0, words: 0, claims: 0, verified: 0, findings: 0 });
    setStatusMessage("Initializing Research OS...");

    const start = Date.now();
    setStartTime(start);

    const handle = streamResearch(
      q,
      (event) => {
        if (event.session_id) setSessionId(event.session_id);

        if (event.type === "state") {
          const incoming = String(event.status || "");
          setPipelineState((prev) => {
            if (prev === "FAILED" || prev === "COMPLETED" || prev === "CANCELLED") return prev;
            if (incoming === "INITIALIZING") return "INITIALIZING";
            if (ACTIVE_STAGE_STATES.has(incoming)) return "RUNNING";
            if (incoming === "COMPLETED" || incoming === "FAILED" || incoming === "CANCELLED" || incoming === "PARTIAL_SUCCESS") {
              return incoming as typeof pipelineState;
            }
            return prev;
          });
          if (incoming === "FAILED") {
            setHasError(true);
          }
          setEvents((prev) => [...prev, event]);
        } else if (event.type === "progress" || event.type === "error") {
          setEvents((prev) => [...prev, event]);
          if (event.type === "error" && event.agent === "system") {
            setReport(event.message);
            setHasError(true);
            setPipelineStateMonotonic("FAILED");
          }
          if (event.message) setStatusMessage(event.message);

          if (event.metrics) {
            setLiveMetrics((prev) => ({
              sources: event.metrics?.sources_found ?? prev.sources,
              extracted: event.metrics?.sources_extracted ?? prev.extracted,
              words: event.metrics?.words_extracted ?? prev.words,
              claims: event.metrics?.claims_extracted ?? prev.claims,
              verified: event.metrics?.claims_verified ?? prev.verified,
              findings: event.metrics?.findings ?? prev.findings,
            }));
            if (event.agent === "extractor" && (event.status === "complete" || event.status === "warning")) {
              setExtractionStats({
                sources: event.metrics.sources_extracted ?? 0,
                words: event.metrics.words_extracted ?? 0,
                time: event.metrics.duration ?? 0,
              });
            }
          }
        } else if (event.type === "stream_cancelled") {
          setPipelineStateMonotonic("CANCELLED");
          setStatusMessage("Research stream cancelled.");
        }

        if (event.type === "log" || event.type === "progress" || event.type === "error") {
          setLogs((prev) => {
            const next = [...prev, event];
            return next.length > 500 ? next.slice(next.length - 500) : next;
          });
        }

        if (event.type === "report") {
          setReport(event.message);
          const m = event.metrics;
          if (m) {
            setLiveMetrics({
              sources: m.sources_found ?? 0,
              extracted: m.sources_extracted ?? 0,
              words: m.words_extracted ?? 0,
              claims: m.claims_extracted ?? 0,
              verified: m.claims_verified ?? 0,
              findings: m.findings ?? 0,
            });
          }
          setReportData({
            factCheck: event.fact_check_stats,
            analysis: event.analysis_stats,
            evidence: event.evidence_stats,
            consensus: event.consensus_stats,
            claims: event.claim_stats,
            sources: event.sources_stats,
            extraction: event.extraction_stats,
            health: event.health,
            metrics: event.metrics,
            duration: Math.floor((Date.now() - start) / 1000),
          });
        }
      },
      () => {
        activeStreamRef.current = null;
        setPipelineState((prev) => {
          if (prev === "FAILED" || prev === "CANCELLED") return prev;
          return "COMPLETED";
        });
        setHasError((prevError) => {
          if (!prevError) setStatusMessage("Research Complete");
          return prevError;
        });
      }
    );
    activeStreamRef.current = handle;
  };

  const providerBadgeLabel =
    providerHealth === "healthy" ? "Healthy" :
    providerHealth === "degraded" ? "Degraded" :
    providerHealth === "offline" ? "Offline" :
    providerHealth === "unconfigured" ? "Unconfigured" : "Checking...";

  return (
    <div className="flex flex-col h-screen bg-[#09090B] bg-[linear-gradient(to_right,#8080800A_1px,transparent_1px),linear-gradient(to_bottom,#8080800A_1px,transparent_1px)] bg-[size:24px_24px] text-foreground overflow-hidden font-sans selection:bg-white/20 selection:text-white">
      <header className="flex-none flex items-center justify-between px-6 py-4 border-b border-white/5 bg-background/80 backdrop-blur-md z-20">
        <div className="flex items-center space-x-3">
          <div className="w-8 h-8 rounded-md bg-white/10 flex items-center justify-center border border-white/10">
            <Command className="w-4 h-4 text-white" />
          </div>
          <h1 className="font-semibold tracking-tight text-sm text-white/90">Research OS</h1>
        </div>

        <div className="flex items-center space-x-4">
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
                  <div className="flex items-center px-2 py-1 rounded-md bg-red-950/30 text-red-500 border border-red-900/50">
                    <span className="w-1.5 h-1.5 rounded-full bg-red-600 mr-2 animate-pulse" />
                    {pipelineState === "INITIALIZING" ? "Initializing" : "Running"}
                  </div>
                ) : pipelineState === "CANCELLED" ? (
                  <div className="flex items-center px-2 py-1 rounded-md bg-yellow-950/30 text-yellow-500 border border-yellow-900/50">
                    <span className="w-1.5 h-1.5 rounded-full bg-yellow-500 mr-2" />
                    Cancelled
                  </div>
                ) : pipelineState === "FAILED" ? (
                  <div className="flex items-center px-2 py-1 rounded-md bg-red-950/30 text-red-500 border border-red-900/50">
                    <span className="w-1.5 h-1.5 rounded-full bg-red-600 mr-2" />
                    Failed
                  </div>
                ) : (
                  <div className="flex items-center px-2 py-1 rounded-md bg-white/5 text-white/60 border border-white/10">
                    <span className="w-1.5 h-1.5 rounded-full bg-green-500 mr-2" />
                    Complete
                  </div>
                )}
              </div>

              <div className="flex items-center space-x-2 text-xs">
                <span className="text-white/40 uppercase tracking-wider font-semibold">Provider</span>
                <div className="flex items-center px-2 py-1 rounded-md bg-white/5 text-white/70 border border-white/10">
                  <Activity className="w-3 h-3 mr-1.5 text-white/40" />
                  {providerBadgeLabel}
                </div>
              </div>
            </motion.div>
          )}
        </AnimatePresence>
        <button
          onClick={() => setHistoryOpen(true)}
          data-testid="open-history-btn"
          className="flex items-center px-2.5 py-1.5 rounded-md bg-white/5 hover:bg-white/10 text-white/70 hover:text-white border border-white/10 text-xs font-medium transition-colors"
        >
          <History className="w-3.5 h-3.5 mr-1.5" />
          History
        </button>
        </div>
      </header>
      <SessionHistoryDrawer
        open={historyOpen}
        onOpenChange={setHistoryOpen}
        onOpenSession={handleOpenSavedSession}
        activeSessionId={sessionId}
      />

      <AnimatePresence mode="wait">
        {pipelineState === "IDLE" ? (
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
                    disabled={query.trim().length < 3}
                    className="absolute right-3 top-1/2 -translate-y-1/2 p-2.5 bg-white text-black rounded-xl hover:bg-white/90 disabled:opacity-50 transition-all duration-200"
                  >
                    <ArrowRight className="w-5 h-5" />
                  </button>
                </div>
              </motion.div>
            </motion.div>
          </motion.main>
        ) : (
          <motion.main
            key="workspace"
            initial={{ opacity: 0, y: 20 }}
            animate={{ opacity: 1, y: 0 }}
            transition={{ duration: 0.5, ease: "easeOut" }}
            className="flex-1 flex overflow-hidden bg-transparent"
          >
            <div className="w-[320px] flex-none border-r border-white/5 bg-[#111113] flex flex-col overflow-hidden relative z-10">
              <div className="flex-1 overflow-y-auto p-4 space-y-6 custom-scrollbar">
                <div className="space-y-3">
                  <h3 className="text-[11px] font-semibold uppercase tracking-widest text-white/30 px-1">Execution Status</h3>
                  <ETAEstimator events={events} _isGenerating={pipelineState === "RUNNING"} hasStarted={pipelineState !== ("IDLE" as any)} startTime={startTime} pipelineState={pipelineState} />
                </div>

                <div className="space-y-2">
                  <h3 className="text-[11px] font-semibold uppercase tracking-widest text-white/30 px-1">Live Metrics</h3>
                  <div className="grid grid-cols-2 gap-2 text-xs">
                    <div className="p-2 rounded-lg bg-[#18181B] border border-white/5">
                      <div className="text-[10px] text-white/40 uppercase">Sources</div>
                      <div className="text-sm font-semibold text-white/90 font-mono">{liveMetrics.sources}</div>
                    </div>
                    <div className="p-2 rounded-lg bg-[#18181B] border border-white/5">
                      <div className="text-[10px] text-white/40 uppercase">Words</div>
                      <div className="text-sm font-semibold text-white/90 font-mono">{liveMetrics.words.toLocaleString()}</div>
                    </div>
                    <div className="p-2 rounded-lg bg-[#18181B] border border-white/5">
                      <div className="text-[10px] text-white/40 uppercase">Claims</div>
                      <div className="text-sm font-semibold text-white/90 font-mono">{liveMetrics.claims}</div>
                    </div>
                    <div className="p-2 rounded-lg bg-[#18181B] border border-white/5">
                      <div className="text-[10px] text-white/40 uppercase">Findings</div>
                      <div className="text-sm font-semibold text-white/90 font-mono">{liveMetrics.findings}</div>
                    </div>
                  </div>
                </div>

                <div className="space-y-3">
                  <h3 className="text-[11px] font-semibold uppercase tracking-widest text-white/30 px-1">Pipeline State</h3>
                  <PipelineTimeline events={events} />
                </div>
              </div>

              <div className="h-[260px] flex-none border-t border-white/5 bg-[#09090B]">
                <AgentLogs logs={logs} />
              </div>
            </div>

            <div className="flex-1 flex flex-col relative overflow-hidden bg-background">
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
                    className="w-full bg-[#18181B] border border-white/10 rounded-xl py-3 pl-11 pr-28 text-sm text-white shadow-inner focus:outline-none focus:border-white/20 transition-colors disabled:opacity-50"
                  />
                  {pipelineState === "RUNNING" || pipelineState === "INITIALIZING" ? (
                    <button
                      onClick={handleCancel}
                      className="absolute right-2 top-1/2 -translate-y-1/2 flex items-center px-3 py-1.5 bg-red-600/20 text-red-400 border border-red-600/40 text-xs font-semibold rounded-lg hover:bg-red-600/30 transition-colors"
                    >
                      <Square className="w-3 h-3 mr-1.5 fill-current" />
                      Stop
                    </button>
                  ) : (
                    <button
                      onClick={() => handleResearch()}
                      disabled={query.trim().length < 3}
                      className="absolute right-2 top-1/2 -translate-y-1/2 px-3 py-1.5 bg-white text-black text-xs font-semibold rounded-lg hover:bg-white/90 disabled:opacity-50 transition-colors"
                    >
                      Run
                    </button>
                  )}
                </motion.div>
              </div>

              <div className="flex-1 overflow-hidden p-0 relative">
                <Tabs defaultValue="report" className="h-full flex flex-col">
                  <div className="px-6 pt-4 flex-none z-10">
                    <TabsList className="bg-transparent border-b border-white/10 w-full justify-start rounded-none p-0 h-auto space-x-6">
                      <TabsTrigger value="report" className="rounded-none border-b-2 border-transparent data-active:border-white data-active:bg-transparent data-active:text-white data-[state=active]:border-white data-[state=active]:text-white text-white/50 pb-3 pt-2 px-1">
                        Final Report
                      </TabsTrigger>
                      <TabsTrigger value="sources" className="rounded-none border-b-2 border-transparent data-active:border-white data-active:bg-transparent data-active:text-white data-[state=active]:border-white data-[state=active]:text-white text-white/50 pb-3 pt-2 px-1">
                        Sources Explorer
                      </TabsTrigger>
                      <TabsTrigger value="findings" className="rounded-none border-b-2 border-transparent data-active:border-white data-active:bg-transparent data-active:text-white data-[state=active]:border-white data-[state=active]:text-white text-white/50 pb-3 pt-2 px-1">
                        Analysis Findings
                      </TabsTrigger>
                      <TabsTrigger value="graph" className="rounded-none border-b-2 border-transparent data-active:border-white data-active:bg-transparent data-active:text-white data-[state=active]:border-white data-[state=active]:text-white text-white/50 pb-3 pt-2 px-1">
                        Evidence Graph
                      </TabsTrigger>
                      <TabsTrigger value="chat" className="rounded-none border-b-2 border-transparent data-active:border-white data-active:bg-transparent data-active:text-white data-[state=active]:border-white data-[state=active]:text-white text-white/50 pb-3 pt-2 px-1">
                        Follow-up Chat
                      </TabsTrigger>
                      <TabsTrigger value="hypotheses" className="rounded-none border-b-2 border-transparent data-active:border-white data-active:bg-transparent data-active:text-white data-[state=active]:border-white data-[state=active]:text-white text-white/50 pb-3 pt-2 px-1">
                        Hypotheses
                      </TabsTrigger>
                    </TabsList>
                  </div>

                  <div className="flex-1 min-h-0 overflow-hidden relative z-10">
                    <TabsContent value="report" className="h-full m-0 border-0 p-0 outline-none flex flex-col flex-1 min-h-0 [&[hidden]]:hidden">
                      <ReportViewer report={report} isGenerating={pipelineState === "RUNNING"} statusMessage={statusMessage} hasError={hasError} reportData={reportData} sessionId={sessionId} />
                    </TabsContent>

                    <TabsContent value="sources" className="h-full m-0 border-0 p-0 outline-none flex flex-col flex-1 min-h-0 [&[hidden]]:hidden">
                      <SourceExplorer reportData={reportData} extractionStats={extractionStats} />
                    </TabsContent>

                    <TabsContent value="findings" className="h-full m-0 border-0 p-0 outline-none flex flex-col flex-1 min-h-0 [&[hidden]]:hidden">
                      <FindingsView reportData={reportData} />
                    </TabsContent>

                    <TabsContent value="graph" className="h-full m-0 border-0 p-0 outline-none flex flex-col flex-1 min-h-0 [&[hidden]]:hidden">
                      <EvidenceGraphCanvas reportData={reportData} />
                    </TabsContent>

                    <TabsContent value="chat" className="h-full m-0 border-0 p-0 outline-none flex flex-col flex-1 min-h-0 [&[hidden]]:hidden">
                      <FollowUpChat sessionId={sessionId} hasReport={Boolean(report) && !hasError} />
                    </TabsContent>

                    <TabsContent value="hypotheses" className="h-full m-0 border-0 p-0 outline-none flex flex-col flex-1 min-h-0 [&[hidden]]:hidden">
                      <HypothesesView sessionId={sessionId} hasReport={Boolean(report) && !hasError} />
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
