export interface SessionRecord {
  id: string;
  query: string;
  title?: string;
  created_at: string;
  report: string;
  metadata?: Record<string, unknown>;
}

export interface ProviderStatusResponse {
  overall: "healthy" | "degraded" | "unconfigured" | "offline";
  providers: Record<
    string,
    {
      model: string;
      circuit_state: string;
      cooldown_remaining_s: number;
      total_requests: number;
      total_successes: number;
      total_failures: number;
      total_tokens: number;
      avg_latency_ms: number;
    }
  >;
  tavily_configured?: boolean;
  academic_search_enabled?: boolean;
}

export interface ProgressEvent {
  event_id?: number;
  session_id?: string;
  type: "progress" | "log" | "report" | "error" | "state" | "heartbeat" | "stream_end" | "stream_cancelled";
  agent?: string;
  status:
    | "running"
    | "complete"
    | "error"
    | "warning"
    | "success"
    | "info"
    | "waiting"
    | "INITIALIZING"
    | "PLANNING"
    | "SEARCHING"
    | "EXTRACTING"
    | "FACT_CHECKING"
    | "CLAIM_EXTRACTION"
    | "CLAIM_VERIFICATION"
    | "ANALYZING"
    | "VALIDATING"
    | "WRITING"
    | "RUNNING"
    | "COMPLETED"
    | "FAILED"
    | "PARTIAL_SUCCESS"
    | "CANCELLED";
  message: string;
  timestamp: string;
  current?: number;
  total?: number;
  health?: Record<string, unknown>;
  fact_check_stats?: Record<string, unknown>;
  analysis_stats?: Record<string, unknown>;
  evidence_stats?: Record<string, unknown>;
  claim_stats?: Record<string, unknown>;
  consensus_stats?: Record<string, unknown>;
  sources_stats?: Record<string, unknown>;
  extraction_stats?: Record<string, unknown>;
  metrics?: {
    duration?: number;
    sources_found?: number;
    sources_extracted?: number;
    documents_attempted?: number;
    sources_filtered?: number;
    sources_accepted?: number;
    sources_rejected?: number;
    words_extracted?: number;
    claims_extracted?: number;
    claims_verified?: number;
    evidence_nodes?: number;
    evidence_edges?: number;
    findings?: number;
    confidence?: number;
    docs_compressed?: number;
    bibliography_entries?: number;
    unique_cited_sources?: number;
    citation_occurrences?: number;
  };
  terminal_reason?: string;
  run_started_at?: string;
}

export function safeUrl(url?: string): string {
  if (!url || typeof url !== "string") return "";
  try {
    const parsed = new URL(url);
    if (parsed.protocol === "http:" || parsed.protocol === "https:") {
      return url;
    }
  } catch {
    return "";
  }
  return "";
}

export function safeDomain(url?: string): string {
  if (!url) return "unknown";
  try {
    return new URL(url).hostname.replace(/^www\./, "");
  } catch {
    return url.replace(/^www\./, "");
  }
}

export interface StreamHandle {
  cancel: () => void;
  getSessionId: () => string | null;
}

const HEARTBEAT_TIMEOUT_MS = 180000; // 3 minutes without any SSE event (15s expected heartbeat)

export function streamResearch(
  query: string,
  onEvent: (event: ProgressEvent) => void,
  onComplete: () => void
): StreamHandle {
  onEvent({
    type: "log",
    agent: "system",
    status: "info",
    message: "SEARCH_SUBMITTED",
    timestamp: new Date().toISOString(),
  });

  const controller = new AbortController();
  let abortReason: "user" | "heartbeat" | "timeout" | "unknown" = "unknown";
  let activeSessionId: string | null = null;
  let completedCalled = false;

  const finishOnce = () => {
    if (!completedCalled) {
      completedCalled = true;
      onComplete();
    }
  };

  const connectTimeoutId = setTimeout(() => {
    abortReason = "timeout";
    controller.abort();
  }, 300000);

  fetch("/api/research/stream", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ query }),
    signal: controller.signal,
  })
    .then(async (response) => {
      clearTimeout(connectTimeoutId);

      const headerSid = response.headers.get("X-Session-ID");
      if (headerSid) activeSessionId = headerSid;

      if (!response.ok) {
        throw new Error(`HTTP error! status: ${response.status}`);
      }
      if (!response.body) {
        throw new Error("Empty response body from research stream");
      }

      const reader = response.body.getReader();
      const decoder = new TextDecoder();
      let buffer = "";
      let lastHeartbeat = Date.now();

      const heartbeatCheck = setInterval(() => {
        if (Date.now() - lastHeartbeat > HEARTBEAT_TIMEOUT_MS) {
          abortReason = "heartbeat";
          controller.abort();
        }
      }, 30000);

      try {
        while (true) {
          const { done, value } = await reader.read();
          if (done) break;

          buffer += decoder.decode(value, { stream: true });
          const lines = buffer.split("\n");
          buffer = lines.pop() || "";

          for (const line of lines) {
            if (!line.startsWith("data:")) continue;
            const data = line.slice(5).trim();
            if (!data) continue;
            try {
              const event: ProgressEvent = JSON.parse(data);
              lastHeartbeat = Date.now();
              if (event.session_id) activeSessionId = event.session_id;
              onEvent(event);
            } catch (parseErr) {
              console.error("Failed to parse SSE event:", parseErr);
            }
          }
        }
      } finally {
        clearInterval(heartbeatCheck);
      }

      finishOnce();
    })
    .catch((e) => {
      clearTimeout(connectTimeoutId);

      const msg = e?.message || "Stream failed";
      let errorType = "STREAM_ERROR";
      let errorMsg = msg;

      if (e?.name === "AbortError") {
        switch (abortReason) {
          case "user":
            errorType = "USER_CANCELLED";
            errorMsg = "Research cancelled by user.";
            break;
          case "heartbeat":
            errorType = "HEARTBEAT_TIMEOUT";
            errorMsg = "Connection lost: no server updates for 3 minutes. Check session history shortly.";
            break;
          case "timeout":
            errorType = "CLIENT_TIMEOUT";
            errorMsg = "Request timed out before receiving stream headers.";
            break;
          default:
            errorType = "CLIENT_DISCONNECTED";
            errorMsg = "Connection was closed.";
        }
      } else if (msg.includes("Load failed") || msg.includes("Failed to fetch") || msg.includes("NetworkError")) {
        errorType = "NETWORK_ERROR";
        errorMsg = "Network connection to the backend was interrupted.";
      } else if (msg.includes("HTTP error")) {
        errorType = "BACKEND_ERROR";
      }

      if (abortReason === "user") {
        onEvent({
          type: "state",
          agent: "system",
          status: "CANCELLED",
          message: errorMsg,
          terminal_reason: "USER_CANCELLED",
          timestamp: new Date().toISOString(),
        });
      } else {
        onEvent({
          type: "error",
          agent: "system",
          status: "error",
          message: `${errorType}: ${errorMsg}`,
          terminal_reason: errorType,
          timestamp: new Date().toISOString(),
        });
      }
      finishOnce();
    });

  return {
    cancel: () => {
      abortReason = "user";
      if (activeSessionId) {
        fetch(`/api/research/${encodeURIComponent(activeSessionId)}/cancel`, { method: "POST" }).catch(() => {});
      }
      controller.abort();
    },
    getSessionId: () => activeSessionId,
  };
}

export async function getProviderStatus(): Promise<ProviderStatusResponse> {
  try {
    const res = await fetch("/api/providers", { cache: "no-store" });
    if (!res.ok) return { overall: "offline", providers: {} };
    return await res.json();
  } catch {
    return { overall: "offline", providers: {} };
  }
}

export async function getSessions(query?: string): Promise<SessionRecord[]> {
  const qs = query ? `?q=${encodeURIComponent(query)}` : "";
  const res = await fetch(`/api/sessions${qs}`);
  if (!res.ok) throw new Error(`Failed to fetch sessions: ${res.status}`);
  return res.json();
}

export async function getSession(id: string): Promise<SessionRecord & { artifacts?: Record<string, unknown> }> {
  const res = await fetch(`/api/sessions/${encodeURIComponent(id)}`, { cache: "no-store" });
  if (!res.ok) throw new Error(`Failed to fetch session: ${res.status}`);
  return res.json();
}

export async function renameSession(id: string, title: string, projectId?: string): Promise<SessionRecord> {
  const res = await fetch(`/api/sessions/${encodeURIComponent(id)}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ title, ...(projectId !== undefined ? { project_id: projectId } : {}) }),
  });
  const data = await res.json();
  if (!res.ok) throw new Error(data?.detail || data?.error || `Failed to rename session: ${res.status}`);
  return data;
}

export async function deleteSession(id: string): Promise<void> {
  const res = await fetch(`/api/sessions/${encodeURIComponent(id)}`, { method: "DELETE" });
  if (!res.ok) throw new Error(`Failed to delete session: ${res.status}`);
}

export function getExportUrl(sessionId: string, format: "md" | "json" | "csv" | "bibtex" | "pdf" | "docx"): string {
  return `/api/sessions/${encodeURIComponent(sessionId)}/export?format=${encodeURIComponent(format)}`;
}

export interface FollowUpResponse {
  session_id: string;
  answer: string;
  citations_valid: boolean;
  invalid_citations_stripped: string[];
  unique_cited_sources: number;
}

export interface HypothesesResponse {
  session_id: string;
  disclaimer: string;
  hypotheses: { statement: string; rationale: string; status: string }[];
  proposed_experiments: { title: string; design: string; metrics: string[]; status: string }[];
  recommended_datasets: string[];
  recommended_benchmarks: string[];
}

export async function askFollowUp(sessionId: string, question: string): Promise<FollowUpResponse> {
  const res = await fetch(`/api/sessions/${encodeURIComponent(sessionId)}/chat`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ question }),
  });
  const data = await res.json();
  if (!res.ok) {
    throw new Error(data?.detail || data?.error || `Follow-up failed: ${res.status}`);
  }
  return data;
}

export async function generateHypotheses(sessionId: string): Promise<HypothesesResponse> {
  const res = await fetch(`/api/sessions/${encodeURIComponent(sessionId)}/hypotheses`, {
    method: "POST",
  });
  const data = await res.json();
  if (!res.ok) {
    throw new Error(data?.detail || data?.error || `Hypothesis generation failed: ${res.status}`);
  }
  return data;
}
