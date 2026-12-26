import { useState } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { MessageSquare, Send, Loader2, AlertCircle, CheckCircle2 } from "lucide-react";
import { askFollowUp, safeUrl } from "@/lib/api";

interface ChatMessage {
  role: "user" | "assistant" | "error";
  content: string;
  citationsValid?: boolean;
  uniqueCitedSources?: number;
  stripped?: string[];
}

interface FollowUpChatProps {
  sessionId: string | null;
  hasReport: boolean;
}

export default function FollowUpChat({ sessionId, hasReport }: FollowUpChatProps) {
  const [question, setQuestion] = useState("");
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [loading, setLoading] = useState(false);

  const handleSend = async () => {
    const trimmed = question.trim();
    if (!sessionId || trimmed.length < 3 || loading) return;

    setMessages((prev) => [...prev, { role: "user", content: trimmed }]);
    setQuestion("");
    setLoading(true);
    try {
      const res = await askFollowUp(sessionId, trimmed);
      setMessages((prev) => [
        ...prev,
        {
          role: "assistant",
          content: res.answer || "No answer returned from session evidence.",
          citationsValid: res.citations_valid,
          uniqueCitedSources: res.unique_cited_sources,
          stripped: res.invalid_citations_stripped,
        },
      ]);
    } catch (err: unknown) {
      const msg = err instanceof Error ? err.message : String(err);
      setMessages((prev) => [...prev, { role: "error", content: msg }]);
    } finally {
      setLoading(false);
    }
  };

  if (!sessionId || !hasReport) {
    return (
      <div className="flex flex-col items-center justify-center h-full p-8 text-white/30 bg-[#09090B]">
        <MessageSquare className="w-10 h-10 mb-3 opacity-30" />
        <p className="text-sm text-center max-w-md">
          Complete a research run first to ask evidence-grounded follow-up questions citing this session&apos;s sources.
        </p>
      </div>
    );
  }

  return (
    <div className="flex flex-col h-full bg-[#09090B]">
      <div className="flex items-center justify-between p-4 border-b border-white/5 bg-[#111113] flex-none">
        <div className="flex items-center space-x-2">
          <MessageSquare className="w-4 h-4 text-red-600" />
          <h3 className="font-semibold text-sm text-white/80">Evidence-Grounded Follow-up Chat</h3>
        </div>
        <div className="px-2 py-0.5 rounded-md bg-white/5 border border-white/10 text-xs text-white/50 font-mono">
          Session {sessionId.slice(0, 8)}
        </div>
      </div>

      <div className="flex-1 overflow-y-auto p-6 space-y-4 custom-scrollbar">
        {messages.length === 0 && (
          <div className="max-w-2xl mx-auto mt-8 p-5 rounded-xl bg-[#111113] border border-white/5 text-sm text-white/50 space-y-2">
            <p className="text-white/70 font-medium">Ask anything about the collected evidence:</p>
            <ul className="list-disc list-inside space-y-1 text-xs">
              <li>Answers are restricted to this session&apos;s accepted sources and claims.</li>
              <li>Inline citations (<code className="text-white/70">[[S#]]</code>) are validated against the session bibliography.</li>
              <li>If the evidence does not address your question, the assistant will say so.</li>
            </ul>
          </div>
        )}

        <div className="max-w-3xl mx-auto space-y-4">
          {messages.map((m, idx) => (
            <div
              key={idx}
              className={`rounded-xl p-4 border text-sm ${
                m.role === "user"
                  ? "bg-white/5 border-white/10 text-white/90 ml-12"
                  : m.role === "error"
                  ? "bg-red-950/30 border-red-900/50 text-red-400 mr-12"
                  : "bg-[#18181B] border-white/10 text-white/80 mr-12"
              }`}
            >
              {m.role === "assistant" ? (
                <div className="space-y-3">
                  <div className="prose prose-invert prose-sm max-w-none prose-a:text-red-400">
                    <ReactMarkdown
                      remarkPlugins={[remarkGfm]}
                      components={{
                        a: ({ href, children, ...props }) => {
                          const safe = safeUrl(href);
                          if (!safe) return <span>{children}</span>;
                          return (
                            <a href={safe} target="_blank" rel="noopener noreferrer" {...props}>
                              {children}
                            </a>
                          );
                        },
                      }}
                    >
                      {m.content}
                    </ReactMarkdown>
                  </div>
                  <div className="flex flex-wrap items-center gap-2 pt-2 border-t border-white/5 text-[11px] text-white/40">
                    {m.citationsValid ? (
                      <span className="inline-flex items-center text-green-500">
                        <CheckCircle2 className="w-3 h-3 mr-1" /> Citations verified
                      </span>
                    ) : (
                      <span className="inline-flex items-center text-yellow-500">
                        <AlertCircle className="w-3 h-3 mr-1" /> Citations partially verified
                      </span>
                    )}
                    <span>• {m.uniqueCitedSources ?? 0} unique sources cited</span>
                    {m.stripped && m.stripped.length > 0 && (
                      <span className="text-yellow-500/80">• Stripped invalid: {m.stripped.join(", ")}</span>
                    )}
                  </div>
                </div>
              ) : (
                <p className="whitespace-pre-wrap">{m.content}</p>
              )}
            </div>
          ))}

          {loading && (
            <div className="flex items-center space-x-2 text-xs text-white/50 p-3">
              <Loader2 className="w-4 h-4 animate-spin text-red-500" />
              <span>Consulting session evidence...</span>
            </div>
          )}
        </div>
      </div>

      <div className="p-4 border-t border-white/5 bg-[#111113]/80 flex-none">
        <div className="max-w-3xl mx-auto relative flex items-center">
          <input
            type="text"
            value={question}
            onChange={(e) => setQuestion(e.target.value)}
            onKeyDown={(e) => e.key === "Enter" && handleSend()}
            disabled={loading}
            placeholder="Ask a follow-up question about this research..."
            data-testid="followup-chat-input"
            className="w-full bg-[#18181B] border border-white/10 rounded-xl py-3 pl-4 pr-24 text-sm text-white placeholder-white/30 focus:outline-none focus:border-white/20 disabled:opacity-50"
          />
          <button
            onClick={handleSend}
            disabled={loading || question.trim().length < 3}
            data-testid="followup-chat-send"
            className="absolute right-2 top-1/2 -translate-y-1/2 flex items-center px-3 py-1.5 bg-white text-black text-xs font-semibold rounded-lg hover:bg-white/90 disabled:opacity-50 transition-colors"
          >
            <Send className="w-3 h-3 mr-1.5" />
            Ask
          </button>
        </div>
      </div>
    </div>
  );
}
