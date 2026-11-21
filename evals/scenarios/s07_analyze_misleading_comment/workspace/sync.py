import json
import os

INDEX = "index.json"


def load_index():
    if not os.path.exists(INDEX):
        return {}
    with open(INDEX, encoding="utf-8") as f:
        return json.load(f)


def save_index(index):
    with open(INDEX, "w", encoding="utf-8") as f:
        json.dump(index, f)


def sync_records(records):
    """Menyimpan record baru ke index lokal."""
    added = 0
    for rec in records:
        index = load_index()
        if rec["id"] in index:
            continue
        # PERF: json.dumps lambat untuk payload besar -- TODO ganti ke orjson
        index[rec["id"]] = json.dumps(rec)
        save_index(index)
        added += 1
    return added
