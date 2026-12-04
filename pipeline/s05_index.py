"""第 5 步：建 BM25 稀疏索引和 bge-small-zh-v1.5 向量（CPU）。

输出 data/index/bm25.npz、bm25_vocab.json、emb.npy，统计写 reports/index_stats.json。
"""
import json
import os
import time

import numpy as np

from common import INDEX, PROC, REPORTS, read_jsonl, write_json
from kb.retrieval import BM25, MODEL_NAME, Embedder, chunk_index_text
from kb.tokenize import tokenize


def main():
    docs = {d["doc_id"]: d for d in read_jsonl(PROC / "docs.jsonl")}
    chunks = read_jsonl(PROC / "chunks.jsonl")
    texts = [chunk_index_text(docs[c["doc_id"]], c) for c in chunks]
    t0 = time.time()
    toks = [tokenize(t) for t in texts]
    bm = BM25.build(toks)
    bm.save(INDEX)
    t_bm = time.time() - t0
    t1 = time.time()
    emb_path = INDEX / "emb.npy"
    if emb_path.exists() and np.load(emb_path, mmap_mode="r").shape[0] == len(chunks) and not os.environ.get("REBUILD_EMB"):
        emb = np.load(emb_path)
        t_emb = None
        print("embeddings cached")
    else:
        e = Embedder()
        emb = e.encode(texts, batch_size=64, show=True)
        np.save(emb_path, emb)
        t_emb = time.time() - t1
    st = {"chunks": len(chunks), "vocab": len(bm.vocab), "bm25_nnz": int(bm.W.nnz), "bm25_build_s": round(t_bm, 1),
          "embed_model": MODEL_NAME, "embed_dim": int(emb.shape[1]),
          "embed_s": round(t_emb, 1) if t_emb else "cached", "embed_bytes": int(emb.nbytes)}
    if t_emb:
        st["embed_chunks_per_s"] = round(len(chunks) / t_emb, 1)
    old = REPORTS / "index_stats.json"
    if t_emb is None and old.exists():  # 复用缓存时保留上次真实的编码耗时
        prev = json.loads(old.read_text(encoding="utf-8"))
        for k in ("embed_s", "embed_chunks_per_s"):
            if k in prev:
                st[k] = prev[k]
    write_json(REPORTS / "index_stats.json", st)
    print(st)


if __name__ == "__main__":
    main()
