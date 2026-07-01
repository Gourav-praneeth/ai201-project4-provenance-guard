import json
import os

LOG_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "audit_log.jsonl")


def log_entry(entry):
    os.makedirs(os.path.dirname(LOG_PATH), exist_ok=True)
    with open(LOG_PATH, "a") as f:
        f.write(json.dumps(entry) + "\n")


def get_log(limit=50):
    if not os.path.exists(LOG_PATH):
        return []
    with open(LOG_PATH) as f:
        lines = [line for line in f if line.strip()]
    entries = [json.loads(line) for line in lines[-limit:]]
    return list(reversed(entries))
