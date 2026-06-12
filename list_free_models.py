import urllib.request
import json

req = urllib.request.Request("https://openrouter.ai/api/v1/models")
with urllib.request.urlopen(req) as response:
    data = json.loads(response.read().decode())

free_models = []
for model in data.get("data", []):
    pricing = model.get("pricing", {})
    if pricing.get("prompt") == "0" and pricing.get("completion") == "0":
        free_models.append(model["id"])

print("Found free models:")
for m in free_models:
    print(m)
