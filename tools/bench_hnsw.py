"""建 HNSW 索引并和精确检索对比：召回率@10、单次查询 P50/P95、内存、建索引时间；efSearch 取 16 / 64 / 128。
查询：88 道评测题 + 200 个随机文件题名（seed=5）。另在 44 道测试题上比较"三路 + 图谱"用 HNSW 和用精确检索的第一条命中率。
百炼向量的查询向量走缓存（data/eval/v2_cache/qv_*.json），新题名约 200 x 25 token ≈ 0.003 元。
用法：.venv\\Scripts\\python tools\\bench_hnsw.py
"""
import asyncio
import json
import random
import sys
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "pipeline"))

from kb import ann  # noqa: E402
from kb.vindex import remote_path  # noqa: E402

EFS = (16, 64, 128)
K = 10


def pct(xs):
    return {"p50": round(float(np.percentile(xs, 50)), 3), "p95": round(float(np.percentile(xs, 95)), 3)}


def bench(name, emb, Q):
    p = ann.path_for(ROOT / "data/index", name)
    idx, secs = ann.build(emb, p)
    out = {"n": int(emb.shape[0]), "dim": int(emb.shape[1]), "build_s": round(secs, 1),
           "index_mb": round(p.stat().st_size / 2 ** 20, 1), "vectors_mb": round(emb.nbytes / 2 ** 20, 1),
           "M": ann.M, "efConstruction": ann.EF_CONSTRUCTION, "n_queries": len(Q)}
    exact_t, truth = [], []
    for q in Q:
        t = time.perf_counter()
        s = emb @ q
        top = np.argpartition(-s, K)[:K]
        top = top[np.argsort(-s[top])]
        exact_t.append((time.perf_counter() - t) * 1000)
        truth.append(set(top.tolist()))
    out["exact_ms"] = pct(exact_t)
    out["ef"] = {}
    for ef in EFS:
        idx.hnsw.efSearch = ef
        ts, rec = [], []
        for q, tr in zip(Q, truth):
            t = time.perf_counter()
            ids, _ = ann.search(idx, q, K)
            ts.append((time.perf_counter() - t) * 1000)
            rec.append(len(tr & set(ids.tolist())) / K)
        out["ef"][ef] = {"recall@10": round(float(np.mean(rec)), 4), "ms": pct(ts)}
        print(name, ef, out["ef"][ef], "exact", out["exact_ms"])
    return out


def main():
    from s10_eval_v2 import Env, run_mode, rank_of
    env = Env()
    kb = env.kb
    import faiss
    faiss.omp_set_num_threads(1)
    qs = [it["q"] for it in env.items.values()]
    titles = [d["title"] for d in random.Random(5).sample(list(kb.docs.values()), 200)]
    allq = qs + titles
    res = {"generated_at": time.strftime("%Y-%m-%d %H:%M:%S"), "queries": "88 道评测题 + 200 个随机文件题名（seed=5）"}
    Ql = kb.embedder.encode(allq, query=True)
    res["local_bge_small_zh"] = bench("bge-small-zh_512", kb.emb, Ql)
    if env.remote is not None:
        asyncio.run(env.aremote_qvs(allq))
        Qr = np.stack([env.qv_remote[q] for q in allq])
        res["bailian_text_embedding_v4"] = bench("text-embedding-v4_1024", env.remote, Qr)
        # 端到端：测试集上"三路 + 图谱"的第一条命中率，向量那一路用 HNSW(ef=64) vs 精确
        tuned = json.loads((ROOT / "reports/tuned_weights.json").read_text(encoding="utf-8"))["gate"]
        idx = ann.load(ann.path_for(ROOT / "data/index", "text-embedding-v4_1024"), 64)
        e2e = {}
        for label, a in (("exact", None), ("hnsw_ef64", idx)):
            ranks = []
            for it in env.test:
                qv = env.qv_remote[it["q"]]
                r = kb.search(it["q"], mode="hybrid_graph", k=10, qv=qv, emb=env.remote, weights=tuned, ann=a)
                ranks.append(rank_of([h["doc_id"] for h in r["hits"]], set(it["gold"])))
            e2e[label] = {"hit@1": round(sum(1 for x in ranks if x == 1) / len(ranks), 4),
                          "hit@5": round(sum(1 for x in ranks if x and x <= 5) / len(ranks), 4), "n": len(ranks)}
        res["end_to_end_test"] = e2e
        print(e2e)
    (ROOT / "reports/hnsw_bench.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
