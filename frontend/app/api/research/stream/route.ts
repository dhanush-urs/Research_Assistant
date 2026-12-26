import { NextRequest } from "next/server";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

const BACKEND_URL = process.env.BACKEND_URL || "http://127.0.0.1:8000";

export async function POST(req: NextRequest) {
  try {
    const body = await req.json();

    const backendRes = await fetch(`${BACKEND_URL}/api/research/stream`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Accept: "text/event-stream",
      },
      body: JSON.stringify(body),
      signal: req.signal,
      // @ts-expect-error - Node.js fetch supports duplex
      duplex: "half",
    });

    if (!backendRes.ok) {
      return new Response(
        JSON.stringify({ error: `Backend error: ${backendRes.status}` }),
        { status: backendRes.status, headers: { "Content-Type": "application/json" } }
      );
    }

    const sessionId = backendRes.headers.get("X-Session-ID") || "";
    return new Response(backendRes.body, {
      status: 200,
      headers: {
        "Content-Type": "text/event-stream",
        "Cache-Control": "no-cache, no-transform",
        Connection: "keep-alive",
        "X-Accel-Buffering": "no",
        ...(sessionId ? { "X-Session-ID": sessionId } : {}),
      },
    });
  } catch (err: unknown) {
    const message = err instanceof Error ? err.message : String(err);
    console.error("[/api/research/stream] proxy error:", message);
    return new Response(
      JSON.stringify({ error: "Failed to connect to backend", details: message }),
      { status: 500, headers: { "Content-Type": "application/json" } }
    );
  }
}
