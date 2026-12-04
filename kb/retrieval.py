"""检索：BM25（稀疏矩阵实现）+ 稠密向量（bge-small-zh-v1.5）+ 图谱增强（实体链接 -> 邻居扩展）+ RRF 融合，
以及抽取式答案（选句 + 出处）。

所有分数都在块（chunk）级别算，最后按文件去重：一个文件只保留它得分最高的块。
"""
import json
import math
import re
import time
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np
from scipy import sparse

from .extract import ORG_RE, REGION_ALIASES, REGION_RE, TOPIC_RE, Resolver, canon_org
from .graph import load_graph, node_view
from .text import TITLE_RE, find_wenhao, norm, norm_title, split_sentences
from .tokenize import keywords, tokenize

MODEL_NAME = "BAAI/bge-small-zh-v1.5"
QUERY_INSTR = "为这个句子生成表示以用于检索相关文章："  # bge-zh v1.5 官方建议的短查询前缀
RRF_K = 60
K1, B = 1.5, 0.75
MODES = ["bm25", "vector", "hybrid", "graph", "hybrid_graph"]
MODE_LABEL = {"bm25": "BM25", "vector": "向量", "hybrid": "BM25+向量", "graph": "图谱", "hybrid_graph": "融合+图谱"}
DOC_REL = ("引用", "依据", "修订", "废止", "批准", "答复")
INTENT = {"废止": "废止", "失效": "废止", "不再执行": "废止", "修订": "修订", "修改": "修订", "依据": "依据",
          "根据": "依据", "引用": "引用", "提到": "引用", "批准": "批准", "同意": "批准", "批复": "答复"}


BOILER_RE = re.compile(r"收悉|现批复如下|现函复如下|批复如下|^附件|请认真贯彻执行|请遵照执行|现予公布|现印发给你们|现转发给你们")


def chunk_index_text(doc, chunk):
    return doc["title"] + "\n" + chunk["text"]


# ---------------- BM25 ----------------
class BM25:
    def __init__(self, W, vocab):
        self.W = W.tocsc()  # 文档 x 词，已经是 BM25 权重
        self.vocab = vocab

    @classmethod
    def build(cls, token_lists):
        vocab, rows, cols, vals = {}, [], [], []
        df = Counter()
        for toks in token_lists:
            df.update(set(toks))
        n = len(token_lists)
        avgdl = sum(map(len, token_lists)) / max(1, n)
        for w in df:
            vocab[w] = len(vocab)
        for i, toks in enumerate(token_lists):
            tf = Counter(toks)
            dl = len(toks)
            for w, f in tf.items():
                idf = math.log(1 + (n - df[w] + 0.5) / (df[w] + 0.5))
                rows.append(i)
                cols.append(vocab[w])
                vals.append(idf * f * (K1 + 1) / (f + K1 * (1 - B + B * dl / avgdl)))
        W = sparse.csr_matrix((np.array(vals, dtype=np.float32), (rows, cols)), shape=(n, len(vocab)))
        return cls(W, vocab)

    def save(self, d):
        sparse.save_npz(Path(d) / "bm25.npz", self.W.tocsr())
        Path(d, "bm25_vocab.json").write_text(json.dumps(self.vocab, ensure_ascii=False), encoding="utf-8")

    @classmethod
    def load(cls, d):
        W = sparse.load_npz(Path(d) / "bm25.npz")
        vocab = json.loads(Path(d, "bm25_vocab.json").read_text(encoding="utf-8"))
        return cls(W, vocab)

    def scores(self, query_tokens):
        ids = [self.vocab[w] for w in query_tokens if w in self.vocab]
        if not ids:
            return np.zeros(self.W.shape[0], dtype=np.float32)
        # 查询里重复的词按次数加权（和 rank_bm25 的做法一致）
        c = Counter(ids)
        cols = list(c)
        sub = self.W[:, cols]
        return np.asarray(sub @ np.array([c[i] for i in cols], dtype=np.float32)).ravel()


# ---------------- Embedding ----------------
class Embedder:
    def __init__(self, name=MODEL_NAME):
        from sentence_transformers import SentenceTransformer
        try:  # 已缓存就不联网（启动更快，也不依赖网络）；第一次运行才下载
            self.model = SentenceTransformer(name, device="cpu", local_files_only=True)
        except Exception:
            self.model = SentenceTransformer(name, device="cpu")

    def encode(self, texts, batch_size=64, query=False, show=False):
        if query:
            texts = [QUERY_INSTR + t for t in texts]
        return self.model.encode(texts, batch_size=batch_size, normalize_embeddings=True,
                                 convert_to_numpy=True, show_progress_bar=show).astype(np.float32)


def rrf(lists, k=RRF_K, weights=None):
    """lists: [[chunk_idx,...], ...] 各自按名次排好。返回 {idx: 融合分}。"""
    out = defaultdict(float)
    for li, lst in enumerate(lists):
        w = 1.0 if weights is None else weights[li]
        for r, idx in enumerate(lst):
            out[idx] += w / (k + r + 1)
    return out


class KB:
    """把所有离线产物载入内存，提供 search / answer。"""

    def __init__(self, root, load_model=True):
        root = Path(root)
        self.root = root
        self.docs = {}
        for line in open(root / "data/processed/docs.jsonl", encoding="utf-8"):
            d = json.loads(line)
            self.docs[d["doc_id"]] = d
        self.chunks = [json.loads(l) for l in open(root / "data/processed/chunks.jsonl", encoding="utf-8")]
        self.doc_chunks = defaultdict(list)
        for i, c in enumerate(self.chunks):
            self.doc_chunks[c["doc_id"]].append(i)
        self.bm25 = BM25.load(root / "data/index")
        self.emb = np.load(root / "data/index/emb.npy")
        self.g = load_graph(root / "data/graph/kg.json")
        self.resolver = Resolver(list(self.docs.values()))
        cities_p = root / "data/graph/cities.json"
        self.cities = json.loads(cities_p.read_text(encoding="utf-8")) if cities_p.exists() else {}
        self._build_title_linker()
        self.embedder = Embedder() if load_model else None

    # ---------- 实体链接 ----------
    def _build_title_linker(self):
        """文件题名的"核心名"（去掉"国务院关于""的通知"等外壳），长度>=6 才参与匹配，避免短名误链。"""
        self.core_titles = []
        for did, d in self.docs.items():
            t = norm_title(d["title"])
            core = re.sub(r"^(国务院办公厅|国务院)(关于)?(印发|转发)?", "", t)
            core = re.sub(r"(的通知|的批复|的意见|的决定|的函)$", "", core)
            core = re.sub(r"^.*?关于", "", core) if len(core) > 24 else core
            if len(core) >= 6:
                self.core_titles.append((core, did))

    def link(self, q):
        """返回 [(node_id, 命中文本, 方式)]。"""
        qn = norm(q)
        out, seen = [], set()

        def add(n, text, how):
            if n in self.g and n not in seen:
                seen.add(n)
                out.append((n, text, how))

        for w, _, _ in find_wenhao(qn):
            did = self.resolver.wenhao(w)
            if did:
                add(f"doc:{did}", w, "文号")
        for m in TITLE_RE.finditer(qn):
            did = self.resolver.title(m.group(1))
            if did:
                add(f"doc:{did}", m.group(1), "书名号题名")
            elif f"ext:{m.group(1)}" in self.g:
                add(f"ext:{m.group(1)}", m.group(1), "书名号题名(库外)")
        qt = norm_title(qn)
        hits = [(core, did) for core, did in self.core_titles if core in qt]
        hits.sort(key=lambda x: -len(x[0]))
        for core, did in hits[:3]:
            add(f"doc:{did}", core, "题名")
        for m in ORG_RE.finditer(qn):
            add(f"org:{canon_org(m.group(0))}", m.group(0), "机关词典")
        for m in REGION_RE.finditer(qn):
            add(f"region:{REGION_ALIASES[m.group(0)]}", m.group(0), "地区词典")
        for city in self.cities:
            if city in qn or (len(city) > 2 and city[-1] == "市" and city[:-1] in qn):
                add(f"region:{city}", city, "地级市")
        for m in TOPIC_RE.finditer(qn):
            add(f"topic:{m.group(0)}", m.group(0), "主题词典")
        return out

    # ---------- 三路召回 ----------
    def _best_chunk_per_doc(self, order, scores, k):
        res, seen = [], set()
        for i in order:
            did = self.chunks[i]["doc_id"]
            if did in seen:
                continue
            seen.add(did)
            res.append((int(i), float(scores[i])))
            if len(res) >= k:
                break
        return res

    def bm25_search(self, q, k=50):
        s = self.bm25.scores(tokenize(q))
        top = np.argpartition(-s, min(len(s) - 1, k * 8))[: k * 8]
        top = top[np.argsort(-s[top])]
        top = [i for i in top if s[i] > 0]
        return self._best_chunk_per_doc(top, s, k)

    def qvec(self, q):
        return self.embedder.encode([q], query=True)[0]

    def vector_search(self, q, k=50, qv=None, emb=None, ann=None):
        """ann: kb.ann 的 HNSW 索引；None 表示精确检索（全量内积）。"""
        qv = self.qvec(q) if qv is None else qv
        if ann is not None:
            from .ann import search as ann_search
            ids, ds = ann_search(ann, qv, k * 8)
            return self._best_chunk_per_doc(ids, dict(zip(ids.tolist(), ds.tolist())), k)
        emb = self.emb if emb is None else emb
        s = emb @ qv
        top = np.argpartition(-s, k * 8)[: k * 8]
        top = top[np.argsort(-s[top])]
        return self._best_chunk_per_doc(top, s, k)

    def graph_search(self, q, k=50, qv=None, links=None, emb=None):
        """实体链接 -> 一跳邻居（文件-文件关系再多走一跳），按"命中实体数 x 特异度"排文件，块内用向量挑最相关的块。"""
        links = self.link(q) if links is None else links
        if not links:
            return [], {}, links
        qv = self.qvec(q) if qv is None else qv
        emb = self.emb if emb is None else emb
        intent = next((v for kk, v in INTENT.items() if kk in q), None)
        score = defaultdict(float)
        paths = defaultdict(list)
        for nid, text, how in links:
            spec = 1.0 / math.log(2 + self.g.degree(nid))  # 连得越多的实体（如"国务院"）越不具体
            if nid.startswith(("doc:", "ext:")):
                if nid.startswith("doc:"):
                    score[nid[4:]] += 3.0
                    paths[nid[4:]].append([{"node": nid, "label": self.g.nodes[nid]["label"]}])
                # 文件 -> 文件：引用、依据、修订、废止……正反两个方向都走；问句里的动词对上关系类型时加权。
                # 同一对文件之间有多条边（既引用又依据）只取分最高的一条，否则引用得多的文件会压过被问的文件本身
                best = {}
                for u, v, a in list(self.g.in_edges(nid, data=True)) + list(self.g.out_edges(nid, data=True)):
                    if a["rel"] not in DOC_REL:
                        continue
                    other = u if v == nid else v
                    if not other.startswith("doc:") or other == nid:
                        continue
                    w = 1.2 * (2.5 if intent and a["rel"] == intent else 1.0)
                    if w > best.get(other, (0,))[0]:
                        best[other] = (w, a["rel"], "in" if v == nid else "out")
                for other, (w, rel, d) in best.items():
                    score[other[4:]] += w
                    paths[other[4:]].append([{"node": nid, "label": self.g.nodes[nid]["label"]},
                                             {"rel": rel, "dir": d},
                                             {"node": other, "label": self.g.nodes[other]["label"]}])
            elif self.g.degree(nid) > 800:
                continue  # "国务院"这类连着几千份文件的实体给每份文件加同样的分，排不出先后，只拖慢速度
            else:
                done = set()  # 同一实体和同一文件之间有多条边时只计一次
                for u, v, a in list(self.g.in_edges(nid, data=True)) + list(self.g.out_edges(nid, data=True)):
                    other = u if v == nid else v
                    if not other.startswith("doc:") or other in done:
                        continue
                    done.add(other)
                    w = spec * (1.5 if a["rel"] in ("主送", "牵头", "转发") else 1.0)
                    score[other[4:]] += w
                    paths[other[4:]].append([{"node": nid, "label": self.g.nodes[nid]["label"]},
                                             {"rel": a["rel"], "dir": "in" if v == nid else "out"},
                                             {"node": other, "label": self.g.nodes[other]["label"]}])
        if not score:
            return [], {}, links
        # 候选文件太多时先按图分截断，再在每个文件里用向量挑最佳块，最后 图分 + 0.5*余弦 排序
        cand = sorted(score.items(), key=lambda x: -x[1])[:400]
        res = []
        for did, gs in cand:
            idx = self.doc_chunks.get(did)
            if not idx:
                continue
            sims = emb[idx] @ qv
            j = int(np.argmax(sims))
            res.append((idx[j], gs + 0.5 * float(sims[j]), did))
        res.sort(key=lambda x: -x[1])
        res = res[:k]
        return [(i, s) for i, s, _ in res], {d: paths[d][:3] for _, _, d in res}, links

    # ---------- 组合 ----------
    # 图谱一路在 RRF 里的权重（按实体链接的把握程度门控）。v2 起在评测集的 dev 一半上网格搜索得到，
    # 结果写在 reports/tuned_weights.json，启动时载入；没有这个文件时用 v1 手定的值。
    GATE = {"strong": 3.0, "title": 1.0, "weak": 0.5, "pin": True}

    def graph_weight(self, links, gate=None):
        """链到了具体文件（文号 / 书名号题名）-> strong：这种链接几乎不会错，而 BM25、向量对文号基本无能为力；
        链到了题名片段或库外文件 -> title；只链到机关 / 地区 / 主题这类"大"实体 -> weak：邻居太多，容易带进噪声。"""
        g = gate or self.GATE
        hows = {h.replace("(大模型)", "") for _, _, h in links}
        if hows & {"文号", "书名号题名"}:
            return g["strong"]
        if hows & {"题名", "书名号题名(库外)"}:
            return g["title"]
        return g["weak"]

    def merge_links(self, q, extra_texts=()):
        """问句本身的实体链接 + 大模型抽出的实体（文号、题名、机关……）再链一遍，去重。"""
        links = self.link(q)
        seen = {n for n, _, _ in links}
        for t in extra_texts:
            if not t or len(t) > 80:
                continue
            for n, text, how in self.link(t if ("《" in t or len(t) < 4) else f"《{t}》" if len(t) > 12 else t):
                if n not in seen:
                    seen.add(n)
                    links.append((n, text, how + "(大模型)"))
        return links

    def search(self, q, mode="hybrid_graph", k=10, trace=False, gate=True, qv=None, emb=None, links=None,
               bm25_text=None, weights=None, ann=None):
        """q: 用户原问题（实体链接、意图判断用它）；bm25_text: BM25 用的文本（可以是原问题 + 改写）；
        qv/emb: 外部算好的查询向量和对应的块向量矩阵（换向量模型时用）；links: 外部合并好的实体链接；
        weights: 覆盖 GATE（调参用）。"""
        t0 = time.perf_counter()
        stages = {}
        need_vec = mode in ("vector", "hybrid", "graph", "hybrid_graph")
        if need_vec and qv is None:
            qv = self.qvec(q)
        if mode in ("bm25", "hybrid", "hybrid_graph"):
            stages["bm25"] = self.bm25_search(bm25_text or q, 50)
        if mode in ("vector", "hybrid", "hybrid_graph"):
            stages["vector"] = self.vector_search(q, 50, qv, emb, ann)
        paths, pinned_ids = {}, []
        links = links if links is not None else []
        if mode in ("graph", "hybrid_graph"):
            stages["graph"], paths, links = self.graph_search(q, 50, qv, links=links or None, emb=emb)
        gw = weights or self.GATE
        if mode in ("bm25", "vector", "graph"):
            fused = stages[mode]
        else:
            # 在"文件"层面做 RRF：三路给同一文件挑的块可能不同，按块融合会把同一文件拆成几票
            lists, rep = [], {}
            for s in stages:
                lst = []
                for r, (i, _) in enumerate(stages[s]):
                    did = self.chunks[i]["doc_id"]
                    lst.append(did)
                    if did not in rep or r < rep[did][0]:
                        rep[did] = (r, i)  # 代表块：在哪一路排得最靠前就用哪一路的块
                lists.append(lst)
            rw = None
            if "graph" in stages and gate:
                rw = [1.0] * len(lists)
                rw[list(stages).index("graph")] = self.graph_weight(links, gw)
            f = rrf(lists, weights=rw)
            order = sorted(f, key=lambda d: -f[d])
            if gate and "graph" in stages and gw.get("pin", True):
                # 精确命中置顶：问句里写了文号或《题名》、又没问"废止/依据……"这类关系时，问的就是这份文件本身
                pinned = [n[4:] for n, _, h in links if h.replace("(大模型)", "") in ("文号", "书名号题名")
                          and n.startswith("doc:")]
                if pinned and not any(k in q for k in INTENT):
                    pinned_ids = pinned
                    m = self.emb if emb is None else emb
                    for did in pinned:
                        if did not in rep:
                            idx = self.doc_chunks[did]
                            rep[did] = (99, idx[int(np.argmax(m[idx] @ qv))])
                    order = pinned + [d for d in order if d not in pinned]
            fused = [(rep[d][1], f.get(d, 0.0)) for d in order][:50]
        ms = (time.perf_counter() - t0) * 1000
        hits = [self.hit_view(i, s) for i, s in fused[:k]]
        out = {"query": q, "mode": mode, "ms": round(ms, 1), "hits": hits, "pinned": pinned_ids}
        if trace:
            out["stage_counts"] = {s: len(v) for s, v in stages.items()}
            out["stages"] = {s: [self.hit_view(i, sc, short=True) for i, sc in stages[s][:15]] for s in stages}
            out["fused"] = [self.hit_view(i, sc, short=True) for i, sc in fused[:15]]
            out["links"] = [{"node": n, "text": t, "how": h, "label": self.g.nodes[n]["label"],
                             "type": self.g.nodes[n]["type"]} for n, t, h in links]
            out["paths"] = {d: p for d, p in paths.items() if d in {h["doc_id"] for h in hits}}
            out["graph_weight"] = (self.graph_weight(links, gw)
                                   if (gate and "graph" in stages and mode == "hybrid_graph") else None)
            out["pinned"] = pinned_ids
        out["_fused_raw"] = fused  # [(chunk_idx, score)]，给重排候选池用；接口返回前会删掉
        return out

    def rerank_text(self, i, n=800):
        """交给重排模型的文字：题名 + 文号 + 日期 + 这段原文。文号写进去，否则"国发〔2012〕62号讲什么"这类问题
        重排模型在正文里找不到文号，会把正确文件排下去。"""
        c = self.chunks[i]
        d = self.docs[c["doc_id"]]
        head = f"《{d['title']}》" + (f"（{d['wenhao']}）" if d["wenhao"] else "") + f" {d['written_date']}\n"
        return (head + c["text"])[:n]

    @staticmethod
    def merge_rerank(pool, order, doc_of, pinned=()):
        """重排结果 -> 块序列。pinned：问题里用文号或《书名》点名的文件（search() 的 pinned），始终留在最前面；
        其余按重排分数。返回 [(pool 里的位置, 分数)]。
        v2 第一次评测发现：不保留置顶时，重排把文号题的第一条命中率从 100% 拉到 20%（dev、test 都是这样）。"""
        pins = set(pinned)
        first = [(j, s) for j, s in order if doc_of(pool[j]) in pins]
        rest = [(j, s) for j, s in order if doc_of(pool[j]) not in pins]
        return first + rest

    def rerank_pool(self, fused, qv, emb=None, n_docs=15, per_doc=2):
        """重排候选池：融合后前 n_docs 份文件，每份取代表块 + 与问题最像的另 1 块（最多 per_doc 块）。"""
        m = self.emb if emb is None else emb
        pool, seen = [], set()
        for i, _ in fused[:n_docs]:
            did = self.chunks[i]["doc_id"]
            if did in seen:
                continue
            seen.add(did)
            pool.append(i)
            if per_doc > 1 and qv is not None:
                idx = [j for j in self.doc_chunks[did] if j != i]
                if idx:
                    sims = m[idx] @ qv
                    for j in np.argsort(-sims)[: per_doc - 1]:
                        pool.append(idx[int(j)])
        return pool

    def hit_view(self, i, score, short=False):
        c = self.chunks[i]
        d = self.docs[c["doc_id"]]
        v = {"chunk": i, "doc_id": d["doc_id"], "title": d["title"], "wenhao": d["wenhao"],
             "date": d["written_date"], "score": round(float(score), 4)}
        if not short:
            v.update({"issuer": d["issuer"], "doc_type": d["doc_type"], "text": c["text"], "url": d["url"],
                      "topic": d["topic_l1"]})
        return v

    # ---------- 抽取式答案 ----------
    def answer(self, q, mode="hybrid_graph", k=8):
        t0 = time.perf_counter()
        r = self.search(q, mode=mode, k=k, trace=True)
        r.pop("_fused_raw", None)
        r["answer"] = self.extractive(q, [h["text"] for h in r["hits"][:5]])
        r["keywords"] = keywords(q)
        r["answer_ms"] = round((time.perf_counter() - t0) * 1000, 1)
        return r

    def extractive(self, q, texts, n=3):
        """抽取式答案：从给定的几段原文里切句、打分，取 n 句。cite = 段落序号（从 1 开始）。不生成新文字。"""
        kws = keywords(q)
        cands = []
        for rank, text in enumerate(texts):
            for s in split_sentences(text):
                if 8 <= len(s) <= 260:
                    cands.append((rank, s))
        if not cands:
            return []
        sv = self.embedder.encode([s for _, s in cands], batch_size=64)
        qv = self.qvec(q)
        sims = sv @ qv
        date_q = bool(re.search(r"什么时候|何时|哪一年|哪年|日期|施行|生效", q))
        num_q = bool(re.search(r"多少|几|比例|多大|面积", q))
        scored = []
        for (rank, s), sim in zip(cands, sims):
            lex = sum(1 for w in kws if w in s) / max(1, len(kws))
            bonus = 0.0
            if date_q and re.search(r"\d{4}年\d{1,2}月(\d{1,2}日)?", s):
                bonus += 0.08
            if num_q and re.search(r"\d", s):
                bonus += 0.05
            short_line = len(s) < 16 or (len(s) < 30 and "，" not in s)  # 落款、标题行
            if BOILER_RE.search(s) or (short_line and bonus <= 0):
                bonus -= 0.15  # "请示收悉""现批复如下""附件："这类公文套话不当答案
            scored.append((0.6 * float(sim) + 0.4 * lex + bonus - 0.02 * rank, rank, s))
        scored.sort(key=lambda x: -x[0])
        picked, used = [], set()
        for sc, rank, s in scored:
            if s in used or len(picked) >= n:
                continue
            used.add(s)
            picked.append({"sentence": s, "cite": rank + 1, "score": round(sc, 3),
                           "matched": [w for w in kws if w in s]})
        return picked

    def node(self, nid):
        return node_view(self.g, nid) if nid in self.g else None
