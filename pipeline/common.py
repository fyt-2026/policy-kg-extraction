"""路径与通用小工具。"""
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
RAW = DATA / "raw"
PROC = DATA / "processed"
INDEX = DATA / "index"
GRAPH = DATA / "graph"
EVAL = DATA / "eval"
REPORTS = ROOT / "reports"

sys.path.insert(0, str(ROOT))  # 让 pipeline 脚本能 import kb 包


def ensure_dirs():
    for p in (RAW, PROC, INDEX, GRAPH, EVAL, REPORTS):
        p.mkdir(parents=True, exist_ok=True)


def write_json(path, obj):
    Path(path).write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding="utf-8")


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def read_jsonl(path):
    with open(path, encoding="utf-8") as f:
        return [json.loads(l) for l in f if l.strip()]


def write_jsonl(path, rows):
    with open(path, "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
