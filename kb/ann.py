"""向量近似最近邻索引：faiss 的 HNSW（分层可导航小世界图）。

精确检索 = 问题向量和 67,410 个段落向量逐个算内积（向量都归一化过，内积就是夹角余弦），再取最大的几个。
HNSW 先把所有向量连成一张多层"近邻图"：上层稀疏、用来大步跳；下层稠密、用来细找。查询时从顶层入口出发，
每层都贪心地往离问题更近的邻居走，到最底层再在 efSearch 个候选里挑前 k 个。只看几百个点而不是全部，
所以快；代价是偶尔漏掉真正的最近邻（召回率略低于 100%）。efSearch 越大越准、越慢。
参数：M=32（每个点在每层最多连 32 个邻居），efConstruction=200（建图时的候选数）。
"""
import time
from pathlib import Path

import numpy as np

M, EF_CONSTRUCTION, EF_SEARCH = 32, 200, 64


def _faiss():
    import faiss
    faiss.omp_set_num_threads(1)  # 在线查询单线程，和精确检索公平对比；也不和 uvicorn 抢 CPU
    return faiss


def path_for(index_dir, name):
    return Path(index_dir) / f"hnsw_{name}.faiss"


def build(emb, out_path, m=M, ef_construction=EF_CONSTRUCTION):
    faiss = _faiss()
    faiss.omp_set_num_threads(4)  # 建索引时多用几个核
    t = time.time()
    idx = faiss.IndexHNSWFlat(emb.shape[1], m, faiss.METRIC_INNER_PRODUCT)
    idx.hnsw.efConstruction = ef_construction
    idx.add(np.ascontiguousarray(emb, dtype=np.float32))
    secs = time.time() - t
    faiss.write_index(idx, str(out_path))
    faiss.omp_set_num_threads(1)
    return idx, secs


def load(p, ef_search=EF_SEARCH):
    faiss = _faiss()
    idx = faiss.read_index(str(p))
    idx.hnsw.efSearch = ef_search
    return idx


def search(idx, qv, k):
    """返回 (块序号数组, 分数数组)，按分数从高到低。"""
    D, I = idx.search(np.ascontiguousarray(qv[None, :], dtype=np.float32), k)
    keep = I[0] >= 0
    return I[0][keep], D[0][keep]
