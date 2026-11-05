export interface SessionRecord {
  id: string;
  query: string;
  created_at: string;
  report: string;
}

export interface ProgressEvent {
  type: "progress" | "log" | "report" | "error" | "state" | "heartbeat" | "stream_end" | "stream_cancelled";
  agent?: string;
  status: "running" | "complete" | "error" | "success" | "info" | "waiting" | "INITIALIZING" | "RUNNING" | "COMPLETED" | "FAILED" | "PARTIAL_SUCCESS" | "CANCELLED";
  message: string;
  timestamp: string;
  current?: number;
  total?: number;
  fact_check_stats?: Record<string, unknown>;
  analysis_stats?: Record<string, unknown>;
  evidence_stats?: Record<string, unknown>;
  claim_stats?: Record<string, unknown>;
  metrics?: {
    duration?: number;
    sources_found?: number;
    sources_filtered?: number;
    words_extracted?: number;
    claims_extracted?: number;
    claims_verified?: number;
    docs_compressed?: number;
  };
  terminal_reason?: string;
  run_started_at?: string;
}

export function streamResearch(query: string, onEvent: (event: ProgressEvent) => void, onComplete: () => void) {
  const t0_fetch = performance.now();
  console.log(`[${new Date().toISOString()}] ENTER fetch()`);
  
  console.log(`[${new Date().toISOString()}] system: SEARCH_SUBMITTED for query: ${query}`);
  onEvent({ type: "log", agent: "system", status: "info", message: "SEARCH_SUBMITTED", timestamp: new Date().toISOString() });
  console.log("Frontend API: Fetching /api/research/stream with query:", query);
  
  const controller = new AbortController();
  // Track the reason for abort to distinguish USER_CANCELLED from HEARTBEAT_TIMEOUT
  let abortReason: "user" | "heartbeat" | "timeout" | "unknown" = "unknown";
  
  const timeoutId = setTimeout(() => {
    abortReason = "timeout";
    controller.abort();
    console.error("Frontend API: Request timeout after 5 minutes");
  }, 300000); // 5 minute timeout
  
  fetch("/api/research/stream", {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
    },
    body: JSON.stringify({ query }),
    signal: controller.signal
  }).then(async (response) => {
    clearTimeout(timeoutId);
    console.log("Frontend API: Received response headers, status:", response.status);
    
    if (!response.ok) {
      throw new Error(`HTTP error! status: ${response.status}`);
    }
    
    if (!response.body) {
      console.error("Frontend API: Response body is null");
      return;
    }
    
    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    
    let buffer = "";
    let lastHeartbeat = Date.now();
    const heartbeatCheck = setInterval(() => {
      // Check for heartbeat every 60 seconds (increased from 30 to account for Next.js buffering)
      if (Date.now() - lastHeartbeat > 300000) {
        console.warn("Frontend API: No heartbeat received for 5 minutes, connection may be dead");
        abortReason = "heartbeat";
        controller.abort();
      }
    }, 60000);
    
    try {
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
                  console.log(`[${new Date().toISOString()}] ENTER First SSE event received`);
                  const event: ProgressEvent = JSON.parse(data);
                  
                  // Update heartbeat timestamp for ALL events (including heartbeats)
                  lastHeartbeat = Date.now();
                  
                  console.log(`[${new Date().toISOString()}] Parsed event:`, event);
                  onEvent(event);
                  console.log(`[${new Date().toISOString()}] EXIT First SSE event received - Time: ${performance.now() - t0_fetch}ms`);
                } catch (e) {
              console.error("Failed to parse event", data, e);
            }
          }
        }
      }
    } finally {
      clearInterval(heartbeatCheck);
    }
    
    console.log(`[${new Date().toISOString()}] EXIT fetch() - Stream completed normally`);
    onComplete();
  }).catch(e => {
    clearTimeout(timeoutId);
    console.error(`[${new Date().toISOString()}] EXCEPTION fetch() failed`, e);
    
    let errorMsg = e.message || "Stream failed";
    let errorType = "UNKNOWN_ERROR";
    
    if (e.name === "AbortError") {
      // Discriminate abort reason
      switch (abortReason) {
        case "user":
          errorType = "USER_CANCELLED";
          errorMsg = "Research cancelled by user.";
          break;
        case "heartbeat":
          errorType = "HEARTBEAT_TIMEOUT";
          errorMsg = "Connection lost: no server updates for 45 seconds. The research may still be running on the server.";
          break;
        case "timeout":
          errorType = "CLIENT_TIMEOUT";
          errorMsg = "Request timed out after 5 minutes.";
          break;
        default:
          errorType = "CLIENT_DISCONNECTED";
          errorMsg = "Connection was closed.";
      }
    } else if (errorMsg.includes("Load failed") || errorMsg.includes("Failed to fetch") || errorMsg.includes("NetworkError")) {
      errorType = "NETWORK_ERROR";
      errorMsg = "Connection to the backend was lost. The server may have restarted or crashed.";
    } else if (errorMsg.includes("HTTP error")) {
      errorType = "BACKEND_ERROR";
    } else {
      errorType = "STREAM_ERROR";
    }
    
    onEvent({ 
      type: "error", 
      agent: "system", 
      status: "error", 
      message: `${errorType}: ${errorMsg}`, 
      timestamp: new Date().toISOString() 
    });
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
