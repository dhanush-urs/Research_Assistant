import json
import time

def log_event(stage, event, data):
    try:
        with open("data/diagnostic_logs.txt", "a") as f:
            entry = {
                "timestamp": time.time(),
                "stage": stage,
                "event": event,
                "data": data
            }
            f.write(json.dumps(entry) + "\n")
    except Exception:
        pass
