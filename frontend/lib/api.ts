export interface SessionRecord {
  id: string;
  query: string;
  created_at: string;
  report: string;
}

export interface ProgressEvent {
  type: "progress" | "log" | "report" | "error" | "state";
  agent?: string;
  status: "running" | "complete" | "error" | "success" | "info" | "waiting" | "INITIALIZING" | "RUNNING" | "COMPLETED" | "FAILED" | "PARTIAL_SUCCESS";
  message: string;
  timestamp: string;
  current?: number;
  total?: number;
  fact_check_stats?: any;
  analysis_stats?: any;
  evidence_stats?: any;
  claim_stats?: any;
  metrics?: {
    duration?: number;
    sources_found?: number;
    sources_filtered?: number;
    words_extracted?: number;
    claims_extracted?: number;
    claims_verified?: number;
    docs_compressed?: number;
  };
}

export function streamResearch(query: string, onEvent: (event: ProgressEvent) => void, onComplete: () => void) {
  console.log(`[${new Date().toISOString()}] system: SEARCH_SUBMITTED for query: ${query}`);
  onEvent({ type: "log", agent: "system", status: "info", message: "SEARCH_SUBMITTED", timestamp: new Date().toISOString() });
  console.log("Frontend API: Fetching /api/research/stream with query:", query);
  fetch("/api/research/stream", {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
    },
    body: JSON.stringify({ query }),
  }).then(async (response) => {
    console.log("Frontend API: Received response headers, status:", response.status);
    if (!response.body) {
      console.error("Frontend API: Response body is null");
      return;
    }
    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    
    let buffer = "";
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      const lines = buffer.split("\n");
      buffer = lines.pop() || "";
      
      for (const line of lines) {
        if (line.startsWith("data: ")) {
          const data = line.slice(6);
          try {
            const event: ProgressEvent = JSON.parse(data);
            onEvent(event);
          } catch (e) {
            console.error("Failed to parse event", data, e);
          }
        }
      }
    }
    onComplete();
  }).catch(e => {
    console.error("Stream failed", e);
    onComplete();
  });
}

export async function getSessions(): Promise<SessionRecord[]> {
  const res = await fetch("/api/sessions");
  return res.json();
}

export async function getSession(id: string): Promise<SessionRecord> {
  const res = await fetch(`/api/sessions/${id}`);
  return res.json();
}

export async function deleteSession(id: string): Promise<void> {
  await fetch(`/api/sessions/${id}`, { method: "DELETE" });
}
