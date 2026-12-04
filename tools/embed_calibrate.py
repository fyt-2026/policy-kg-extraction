"""校准"字数 -> token"系数：随机 30 段（seed=7）真实调用一次向量接口，读 usage.total_tokens。
花费约 30 x 300 token x 0.5 元/百万 ≈ 0.005 元。结果写 reports/embed_calibration.json。
用法：.venv\\Scripts\\python tools\\embed_calibrate.py
"""
import asyncio
import json
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from kb import settings as S  # noqa: E402
from kb.llm import Client, USAGE_LOG  # noqa: E402
from kb.vindex import CALIB, index_text  # noqa: E402


def main():
    cfg = S.load()
    ok, why = S.section_ready(cfg, "embedding")
    if not ok:
        print("向量模型未就绪：", why)
        return 1
    docs = {}
    for line in open(ROOT / "data/processed/docs.jsonl", encoding="utf-8"):
        d = json.loads(line)
        docs[d["doc_id"]] = d
    chunks = [json.loads(l) for l in open(ROOT / "data/processed/chunks.jsonl", encoding="utf-8")]
    sample = random.Random(7).sample(chunks, 30)
    texts = [index_text(docs[c["doc_id"]], c) for c in sample]
    before = len(USAGE_LOG.read_text(encoding="utf-8").splitlines()) if USAGE_LOG.exists() else 0
    vecs = asyncio.run(Client(cfg).embed(texts, purpose="calibrate"))
    rows = [json.loads(l) for l in USAGE_LOG.read_text(encoding="utf-8").splitlines()[before:]]
    tokens = sum(r["prompt_tokens"] for r in rows if r.get("purpose") == "calibrate")
    chars = sum(len(t) for t in texts)
    out = {"model": cfg["embedding"]["model"], "dim": len(vecs[0]), "n": len(texts), "chars": chars,
           "tokens": tokens, "tokens_per_char": round(tokens / chars, 4)}
    CALIB.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(out, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
