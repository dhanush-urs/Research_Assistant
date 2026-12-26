import { useState } from "react";
import { FlaskConical, Sparkles, AlertTriangle, Loader2, Database, Award } from "lucide-react";
import { generateHypotheses, HypothesesResponse } from "@/lib/api";
import { Badge } from "./ui/badge";

interface HypothesesViewProps {
  sessionId: string | null;
  hasReport: boolean;
}

export default function HypothesesView({ sessionId, hasReport }: HypothesesViewProps) {
  const [data, setData] = useState<HypothesesResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const handleGenerate = async () => {
    if (!sessionId || loading) return;
    setLoading(true);
    setError(null);
    try {
      const res = await generateHypotheses(sessionId);
      setData(res);
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setLoading(false);
    }
  };

  if (!sessionId || !hasReport) {
    return (
      <div className="flex flex-col items-center justify-center h-full p-8 text-white/30 bg-[#09090B]">
        <FlaskConical className="w-10 h-10 mb-3 opacity-30" />
        <p className="text-sm text-center max-w-md">
          Complete a research run first to generate proposed follow-up hypotheses and experiment designs.
        </p>
      </div>
    );
  }

  return (
    <div className="flex flex-col h-full bg-[#09090B]">
      <div className="flex items-center justify-between p-4 border-b border-white/5 bg-[#111113] flex-none">
        <div className="flex items-center space-x-2">
          <FlaskConical className="w-4 h-4 text-red-600" />
          <h3 className="font-semibold text-sm text-white/80">Proposed Hypotheses &amp; Experiment Plans</h3>
        </div>
        <button
          onClick={handleGenerate}
          disabled={loading}
          data-testid="generate-hypotheses-btn"
          className="flex items-center px-3 py-1.5 bg-white text-black text-xs font-semibold rounded-lg hover:bg-white/90 disabled:opacity-50 transition-colors"
        >
          {loading ? <Loader2 className="w-3.5 h-3.5 mr-1.5 animate-spin" /> : <Sparkles className="w-3.5 h-3.5 mr-1.5" />}
          {data ? "Regenerate" : "Generate Proposals"}
        </button>
      </div>

      <div className="flex-1 overflow-y-auto p-6 custom-scrollbar">
        <div className="max-w-4xl mx-auto space-y-6 pb-12">
          <div className="flex items-start space-x-3 p-4 rounded-xl bg-yellow-950/20 border border-yellow-900/40 text-xs text-yellow-200/80">
            <AlertTriangle className="w-4 h-4 text-yellow-500 shrink-0 mt-0.5" />
            <p>
              {data?.disclaimer ||
                "All hypotheses and experiment designs generated here are AI proposals derived from identified research gaps — NOT verified facts or completed experiments."}
            </p>
          </div>

          {error && (
            <div className="p-4 rounded-xl bg-red-950/30 border border-red-900/50 text-sm text-red-400">
              {error}
            </div>
          )}

          {!data && !loading && !error && (
            <div className="flex flex-col items-center justify-center py-16 text-white/30 space-y-3">
              <FlaskConical className="w-10 h-10 opacity-20" />
              <p className="text-sm">Click &ldquo;Generate Proposals&rdquo; to derive testable hypotheses from this session&apos;s research gaps.</p>
            </div>
          )}

          {data && (
            <>
              <section className="space-y-3">
                <h4 className="text-xs font-semibold uppercase tracking-widest text-white/50">
                  Proposed Hypotheses ({data.hypotheses.length})
                </h4>
                {data.hypotheses.length === 0 ? (
                  <p className="text-xs text-white/40">No hypotheses proposed.</p>
                ) : (
                  <div className="space-y-3">
                    {data.hypotheses.map((h, i) => (
                      <div key={i} className="p-4 rounded-xl bg-[#18181B] border border-white/10 space-y-2">
                        <div className="flex items-center justify-between gap-2">
                          <Badge variant="outline" className="text-[10px] uppercase tracking-wider text-yellow-400 border-yellow-500/30 bg-yellow-500/10">
                            Proposed Hypothesis
                          </Badge>
                        </div>
                        <p className="text-sm text-white/90 font-medium">{h.statement}</p>
                        {h.rationale && <p className="text-xs text-white/50 leading-relaxed">{h.rationale}</p>}
                      </div>
                    ))}
                  </div>
                )}
              </section>

              <section className="space-y-3">
                <h4 className="text-xs font-semibold uppercase tracking-widest text-white/50">
                  Proposed Experiments ({data.proposed_experiments.length})
                </h4>
                {data.proposed_experiments.length === 0 ? (
                  <p className="text-xs text-white/40">No experiments proposed.</p>
                ) : (
                  <div className="space-y-3">
                    {data.proposed_experiments.map((e, i) => (
                      <div key={i} className="p-4 rounded-xl bg-[#18181B] border border-white/10 space-y-2">
                        <div className="flex items-center justify-between gap-2">
                          <h5 className="text-sm font-semibold text-white/90">{e.title}</h5>
                          <Badge variant="outline" className="text-[10px] uppercase tracking-wider text-blue-400 border-blue-500/30 bg-blue-500/10">
                            Proposed Experiment
                          </Badge>
                        </div>
                        <p className="text-xs text-white/60 leading-relaxed">{e.design}</p>
                        {e.metrics && e.metrics.length > 0 && (
                          <div className="flex flex-wrap gap-1.5 pt-1">
                            {e.metrics.map((metric, mIdx) => (
                              <span key={mIdx} className="px-2 py-0.5 rounded bg-white/5 border border-white/10 text-[11px] text-white/60">
                                {metric}
                              </span>
                            ))}
                          </div>
                        )}
                      </div>
                    ))}
                  </div>
                )}
              </section>

              <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                <div className="p-4 rounded-xl bg-[#111113] border border-white/5 space-y-2">
                  <h4 className="text-xs font-semibold uppercase tracking-wider text-white/50 flex items-center">
                    <Database className="w-3.5 h-3.5 mr-1.5" /> Recommended Datasets
                  </h4>
                  {data.recommended_datasets.length > 0 ? (
                    <ul className="space-y-1 text-xs text-white/70 list-disc list-inside">
                      {data.recommended_datasets.map((d, i) => <li key={i}>{d}</li>)}
                    </ul>
                  ) : (
                    <p className="text-xs text-white/30">None listed.</p>
                  )}
                </div>

                <div className="p-4 rounded-xl bg-[#111113] border border-white/5 space-y-2">
                  <h4 className="text-xs font-semibold uppercase tracking-wider text-white/50 flex items-center">
                    <Award className="w-3.5 h-3.5 mr-1.5" /> Recommended Benchmarks
                  </h4>
                  {data.recommended_benchmarks.length > 0 ? (
                    <ul className="space-y-1 text-xs text-white/70 list-disc list-inside">
                      {data.recommended_benchmarks.map((b, i) => <li key={i}>{b}</li>)}
                    </ul>
                  ) : (
                    <p className="text-xs text-white/30">None listed.</p>
                  )}
                </div>
              </div>
            </>
          )}
        </div>
      </div>
    </div>
  );
}
