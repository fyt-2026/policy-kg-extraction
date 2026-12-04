"""用设置里的云端向量模型重建全库向量索引（命令行版；设置页的"重建索引"按钮走同一个函数）。
先打印 token / 花费估算；加 --yes 才真的开始。可中断，再次运行会从断点继续。
用法：.venv\\Scripts\\python tools\\reindex.py [--yes] [--limit N]
"""
import argparse
import asyncio
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from kb import settings as S  # noqa: E402
from kb.vindex import build_remote, estimate  # noqa: E402


class Corpus:
    def __init__(self):
        self.docs = {}
        for line in open(ROOT / "data/processed/docs.jsonl", encoding="utf-8"):
            d = json.loads(line)
            self.docs[d["doc_id"]] = d
        self.chunks = [json.loads(l) for l in open(ROOT / "data/processed/chunks.jsonl", encoding="utf-8")]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--yes", action="store_true")
    ap.add_argument("--limit", type=int, default=None)
    a = ap.parse_args()
    cfg = S.load()
    ok, why = S.section_ready(cfg, "embedding")
    if not ok:
        print("向量模型未就绪：", why)
        return 1
    kb = Corpus()
    est = estimate(kb, cfg["embedding"]["model"])
    print("估算：", json.dumps(est, ensure_ascii=False))
    if not a.yes:
        print("加 --yes 开始")
        return 0
    t = time.time()
    last = [0.0]

    def prog(done):
        if time.time() - last[0] > 30:
            last[0] = time.time()
            print(f"{done}/{len(kb.chunks)}  {time.time() - t:.0f}s", flush=True)

    meta = asyncio.run(build_remote(kb, cfg, progress=prog, limit=a.limit))
    print("完成：", json.dumps(meta, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
