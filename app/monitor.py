"""运行监控：最近的问答请求各阶段耗时（滚动窗口）+ 进程资源 + 索引大小。
每次问答结束追加一行到 logs/requests.jsonl（时间、各阶段毫秒数、答案方式；不记问题内容），启动时读回最后 500 行。
"""
import json
import threading
import time
from collections import deque
from datetime import datetime
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
LOG = ROOT / "logs" / "requests.jsonl"
WINDOW = 500
STAGES = ["understand", "recall", "rerank", "validity", "generate", "verify", "total"]
_lock = threading.Lock()
_recent = deque(maxlen=WINDOW)
_proc = None
STARTED = time.time()


def load():
    if LOG.exists():
        for line in LOG.read_text(encoding="utf-8").splitlines()[-WINDOW:]:
            try:
                _recent.append(json.loads(line))
            except json.JSONDecodeError:
                pass


def record(ms, mode, first_token_ms=None):
    row = {"ts": datetime.now().isoformat(timespec="seconds"), "ms": {k: int(v) for k, v in ms.items()},
           "mode": mode, "first_token_ms": first_token_ms}
    with _lock:
        _recent.append(row)
        LOG.parent.mkdir(parents=True, exist_ok=True)
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")


def latency():
    with _lock:
        rows = list(_recent)
    out = {"n": len(rows), "since": rows[0]["ts"] if rows else None, "stages": {}}
    for s in STAGES + ["first_token"]:
        xs = [r["first_token_ms"] for r in rows if r.get("first_token_ms")] if s == "first_token" else \
             [r["ms"][s] for r in rows if s in r["ms"]]
        if xs:
            out["stages"][s] = {"p50": round(float(np.percentile(xs, 50))), "p95": round(float(np.percentile(xs, 95))),
                                "n": len(xs)}
    out["llm_share"] = round(sum(1 for r in rows if r.get("mode") == "llm") / len(rows), 3) if rows else None
    return out


def resources():
    import psutil
    global _proc
    if _proc is None:
        _proc = psutil.Process()
        _proc.cpu_percent(None)  # 第一次调用只是起点
    with _proc.oneshot():
        mem = _proc.memory_info()
        cpu = _proc.cpu_percent(None)
        threads = _proc.num_threads()
    vm = psutil.virtual_memory()
    return {"rss_mb": round(mem.rss / 2 ** 20), "cpu_percent": round(cpu, 1), "threads": threads,
            "cpu_count": psutil.cpu_count(), "system_mem_percent": vm.percent,
            "system_mem_total_gb": round(vm.total / 2 ** 30, 1), "uptime_s": round(time.time() - STARTED)}


def index_files():
    d = ROOT / "data" / "index"
    names = {"bm25.npz": "BM25 稀疏矩阵", "emb.npy": "向量 bge-small-zh · 512d",
             "emb_text-embedding-v4_1024.npy": "向量 text-embedding-v4 · 1024d",
             "hnsw_bge-small-zh_512.faiss": "HNSW · bge-small-zh", "hnsw_text-embedding-v4_1024.faiss": "HNSW · text-embedding-v4"}
    out = []
    for f, label in names.items():
        p = d / f
        if p.exists():
            out.append({"file": f, "label": label, "mb": round(p.stat().st_size / 2 ** 20, 1)})
    g = ROOT / "data" / "graph" / "kg.json"
    if g.exists():
        out.append({"file": "kg.json", "label": "图谱 kg.json", "mb": round(g.stat().st_size / 2 ** 20, 1)})
    return out
