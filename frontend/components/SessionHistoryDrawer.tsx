import { useEffect, useState } from "react";
import { History, Search, Trash2, Pencil, Check, X, Download, FolderOpen, Loader2 } from "lucide-react";
import { Sheet, SheetContent, SheetTitle } from "./ui/sheet";
import { deleteSession, getExportUrl, getSessions, renameSession, SessionRecord } from "@/lib/api";

interface SessionHistoryDrawerProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onOpenSession: (sessionId: string) => void;
  activeSessionId?: string | null;
}

export default function SessionHistoryDrawer({
  open,
  onOpenChange,
  onOpenSession,
  activeSessionId,
}: SessionHistoryDrawerProps) {
  const [sessions, setSessions] = useState<SessionRecord[]>([]);
  const [query, setQuery] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [editingId, setEditingId] = useState<string | null>(null);
  const [draftTitle, setDraftTitle] = useState("");
  const [confirmDeleteId, setConfirmDeleteId] = useState<string | null>(null);

  const load = async (q?: string) => {
    setLoading(true);
    setError(null);
    try {
      const list = await getSessions(q?.trim() || undefined);
      setSessions(list);
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    if (open) {
      const timer = setTimeout(() => {
        load(query);
      }, query ? 200 : 0);
      return () => clearTimeout(timer);
    }
  }, [open, query]);

  const handleRename = async (id: string) => {
    const trimmed = draftTitle.trim();
    if (!trimmed) return;
    try {
      const updated = await renameSession(id, trimmed);
      setSessions((prev) => prev.map((s) => (s.id === id ? { ...s, title: updated.title } : s)));
      setEditingId(null);
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : String(err));
    }
  };

  const handleDelete = async (id: string) => {
    try {
      await deleteSession(id);
      setSessions((prev) => prev.filter((s) => s.id !== id));
      setConfirmDeleteId(null);
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : String(err));
    }
  };

  return (
    <Sheet open={open} onOpenChange={onOpenChange}>
      <SheetContent side="right" className="w-[440px] sm:max-w-[480px] bg-[#09090B] border-l border-white/10 p-0 flex flex-col">
        <div className="p-5 border-b border-white/10 bg-[#111113] space-y-3">
          <div className="flex items-center space-x-2">
            <History className="w-4 h-4 text-red-600" />
            <SheetTitle className="text-base text-white/90">Session History</SheetTitle>
          </div>
          <div className="relative">
            <Search className="w-3.5 h-3.5 text-white/30 absolute left-3 top-1/2 -translate-y-1/2" />
            <input
              type="text"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="Search past research sessions..."
              data-testid="session-search-input"
              className="w-full bg-[#18181B] border border-white/10 rounded-lg py-2 pl-9 pr-3 text-xs text-white placeholder-white/30 focus:outline-none focus:border-white/25"
            />
          </div>
        </div>

        <div className="flex-1 overflow-y-auto p-4 space-y-2.5 custom-scrollbar">
          {error && (
            <div className="p-3 rounded-lg bg-red-950/30 border border-red-900/50 text-xs text-red-400">
              {error}
            </div>
          )}

          {loading ? (
            <div className="flex items-center justify-center py-12 text-white/40 text-xs space-x-2">
              <Loader2 className="w-4 h-4 animate-spin" />
              <span>Loading sessions...</span>
            </div>
          ) : sessions.length === 0 ? (
            <div className="text-center py-12 text-white/30 text-xs">
              {query ? "No matching sessions found." : "No saved research sessions yet."}
            </div>
          ) : (
            sessions.map((s) => {
              const displayTitle = s.title || s.query;
              const isCurrent = activeSessionId === s.id;
              return (
                <div
                  key={s.id}
                  className={`p-3 rounded-xl border transition-colors space-y-2 ${
                    isCurrent ? "bg-white/[0.06] border-white/25" : "bg-[#18181B] border-white/5 hover:border-white/15"
                  }`}
                >
                  {editingId === s.id ? (
                    <div className="flex items-center gap-1.5">
                      <input
                        type="text"
                        value={draftTitle}
                        onChange={(e) => setDraftTitle(e.target.value)}
                        onKeyDown={(e) => e.key === "Enter" && handleRename(s.id)}
                        className="flex-1 bg-[#09090B] border border-white/20 rounded px-2 py-1 text-xs text-white focus:outline-none"
                        autoFocus
                      />
                      <button onClick={() => handleRename(s.id)} className="p-1 text-green-400 hover:bg-white/10 rounded" aria-label="Save title">
                        <Check className="w-3.5 h-3.5" />
                      </button>
                      <button onClick={() => setEditingId(null)} className="p-1 text-white/40 hover:bg-white/10 rounded" aria-label="Cancel rename">
                        <X className="w-3.5 h-3.5" />
                      </button>
                    </div>
                  ) : (
                    <div>
                      <div className="text-xs font-medium text-white/90 line-clamp-2">{displayTitle}</div>
                      <div className="text-[10px] text-white/35 mt-0.5 font-mono">
                        {s.created_at ? new Date(s.created_at).toLocaleString() : "Unknown date"} · {s.id.slice(0, 8)}
                      </div>
                    </div>
                  )}

                  <div className="flex flex-wrap items-center gap-1.5 pt-1 border-t border-white/5">
                    <button
                      onClick={() => {
                        onOpenSession(s.id);
                        onOpenChange(false);
                      }}
                      className="flex items-center px-2 py-1 rounded bg-white text-black text-[11px] font-semibold hover:bg-white/90"
                    >
                      <FolderOpen className="w-3 h-3 mr-1" /> Open
                    </button>

                    <button
                      onClick={() => {
                        setEditingId(s.id);
                        setDraftTitle(displayTitle);
                      }}
                      className="flex items-center px-2 py-1 rounded bg-white/5 hover:bg-white/10 text-white/60 text-[11px]"
                      aria-label="Rename session"
                    >
                      <Pencil className="w-3 h-3 mr-1" /> Rename
                    </button>

                    <a
                      href={getExportUrl(s.id, "pdf")}
                      download={`${s.id.slice(0, 8)}-research-report.pdf`}
                      className="flex items-center px-2 py-1 rounded bg-white/5 hover:bg-white/10 text-white/60 text-[11px]"
                    >
                      <Download className="w-3 h-3 mr-1" /> PDF
                    </a>
                    <a
                      href={getExportUrl(s.id, "md")}
                      download={`${s.id.slice(0, 8)}-research-report.md`}
                      className="flex items-center px-2 py-1 rounded bg-white/5 hover:bg-white/10 text-white/60 text-[11px]"
                    >
                      MD
                    </a>

                    {confirmDeleteId === s.id ? (
                      <div className="ml-auto flex items-center gap-1">
                        <button onClick={() => handleDelete(s.id)} className="px-2 py-1 rounded bg-red-600 text-white text-[10px] font-semibold">
                          Confirm
                        </button>
                        <button onClick={() => setConfirmDeleteId(null)} className="px-1.5 py-1 rounded bg-white/10 text-white/60 text-[10px]">
                          Cancel
                        </button>
                      </div>
                    ) : (
                      <button
                        onClick={() => setConfirmDeleteId(s.id)}
                        className="ml-auto p-1 rounded hover:bg-red-500/20 text-white/35 hover:text-red-400"
                        aria-label="Delete session"
                      >
                        <Trash2 className="w-3.5 h-3.5" />
                      </button>
                    )}
                  </div>
                </div>
              );
            })
          )}
        </div>
      </SheetContent>
    </Sheet>
  );
}
