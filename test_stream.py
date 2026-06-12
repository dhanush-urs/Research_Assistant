import asyncio
from fastapi import FastAPI
from sse_starlette.sse import EventSourceResponse
import uvicorn

app = FastAPI()

@app.get("/api/test_stream")
async def test_stream():
    async def event_generator():
        yield "Message 1"
        await asyncio.sleep(2)
        yield "Message 2"
        await asyncio.sleep(2)
        yield "Message 3"
    return EventSourceResponse(event_generator(), headers={"X-Accel-Buffering": "no", "Cache-Control": "no-cache, no-transform"})

if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=8005)
