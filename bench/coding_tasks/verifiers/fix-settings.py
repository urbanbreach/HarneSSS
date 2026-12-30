import json

with open("settings.json", encoding="utf-8") as handle:
    data = json.load(handle)

assert isinstance(data, dict), "settings.json must contain an object"
assert data.get("name") == "worker"
assert data.get("endpoint") == "http://127.0.0.1:8080"
assert type(data.get("timeout")) is int and data.get("timeout") == 30
assert type(data.get("retries")) is int and data.get("retries") == 3
print("PASS")
