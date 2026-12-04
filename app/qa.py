"""问答流水线（异步生成器，逐步产出事件，接口层把它转成 SSE）：

  1 问题理解   大模型抽实体 / 文号 / 意图并改写问题；规则实体链接始终运行，两者合并
  2 多路召回   BM25（原问题 + 改写）、向量（改写；云端或本机索引）、图谱（合并后的实体链接），文件级 RRF 融合
  3 重排       融合后前 12 份文件、每份 2 块，共约 24 块，交给重排模型；没配置就保持融合顺序
  3.5 失效文件识别 查图谱里的废止 / 修订 / 同名新版本，过时的排后、替代文件补进来，并给每段资料标效力（kb/validity.py）
  4 生成答案   只把重排后前 6 块交给大模型，流式输出，要求每句标 [n]
  5 引用核对   规则先查"没标出处 / 编号不存在"，其余交给大模型逐句判断，失败时用字面重合度兜底

任何一步的大模型调用失败或没配置，都会退回不用大模型的做法，并在事件里写明原因（note）。
"""
import time
from functools import partial

import numpy as np
from starlette.concurrency import run_in_threadpool

from kb import rag
from kb import settings as S
from kb.llm import Client, LimitReached, NotConfigured, ProviderError
from kb.validity import Validity

LLM_ERRORS = (NotConfigured, LimitReached, ProviderError)
N_SOURCES = 6
POOL_DOCS, POOL_PER_DOC = 12, 2


def no_key_note(cli, sec):
    return S.section_ready(cli.cfg, sec)[1]


class Vectors:
    """当前用哪套向量：云端索引（已建好、和设置里的模型一致）优先，否则本机 bge-small-zh。"""

    def __init__(self, kb):
        self.kb = kb
        self.remote = None  # (model, dim, matrix)
        self._ann = {}

    def ann_for(self, name):
        """HNSW 索引（tools/bench_hnsw.py 建好的 data/index/hnsw_<name>.faiss）；没有文件就返回 None（走精确检索）。"""
        if name not in self._ann:
            from kb import ann
            p = ann.path_for(self.kb.root / "data/index", name)
            self._ann[name] = ann.load(p) if p.exists() else None
        return self._ann[name]

    def load_remote(self, model, dim):
        from kb.vindex import read_meta, remote_path
        meta = read_meta(model, dim)
        p = remote_path(model, dim)
        if not meta or not p.exists() or meta.get("n_chunks") != len(self.kb.chunks):
            return False
        if self.remote and self.remote[:2] == (model, dim):
            return True
        self.remote = (model, dim, np.load(p))
        return True

    def status(self, cfg):
        e = cfg["embedding"]
        built = self.load_remote(e["model"], int(e.get("dimensions", 1024))) if e["provider"] != "local" else False
        return {"remote_built": built, "remote_model": e["model"], "dim": int(e.get("dimensions", 1024))}

    async def query(self, q, cli):
        """返回 (qv, emb, 标签, 说明, HNSW 索引或 None)。"""
        qv, emb, label, note = await self._query(q, cli)
        a = None
        if cli.cfg["embedding"].get("ann", "hnsw") == "hnsw":
            name = (f"{self.remote[0]}_{self.remote[1]}" if self.remote is not None and emb is self.remote[2]
                    else "bge-small-zh_512")
            a = await run_in_threadpool(self.ann_for, name)
        return qv, emb, label, note, a

    async def _query(self, q, cli):
        e = cli.cfg["embedding"]
        want_remote = e["provider"] != "local" and cli.cfg["embedding"].get("index", "auto") != "local"
        if want_remote:
            if not await run_in_threadpool(self.load_remote, e["model"], int(e.get("dimensions", 1024))):
                note = f"{e['model']} 索引未建 · 用本机向量"
            elif not cli.ready("embedding"):
                note = no_key_note(cli, "embedding") + " · 用本机向量"
            else:
                try:
                    v = np.asarray((await cli.embed([q], purpose="query"))[0], dtype=np.float32)
                    v /= max(float(np.linalg.norm(v)), 1e-8)
                    return v, self.remote[2], e["model"], ""
                except LLM_ERRORS as ex:
                    note = f"云端向量失败（{ex}）· 用本机向量"
        else:
            note = ""
        qv = await run_in_threadpool(self.kb.qvec, q)
        return qv, self.kb.emb, "bge-small-zh（本机）", note


async def verify_answer(cli, text, sources, mode, llm_ok=True):
    """引用核对：规则预检 -> 大模型逐句判断 -> 字面重合度兜底。核对时资料的效力说明也算资料的一部分。"""
    from kb.validity import source_header_note
    by_n = {s["n"]: {**s, "text": (source_header_note(s.get("validity")) + "\n" + s["text"]).strip()} for s in sources}
    sents = rag.split_answer(text)
    pre = rag.precheck(sents, len(sources))
    verdicts, note, method = None, "", "lexical"
    todo = [i for i, s in enumerate(sents) if i not in pre and s["cites"] and not rag.is_abstain(s["clean"])
            and not rag.is_note(s["clean"])]
    if mode == "extractive":
        note = "抽取式答案 · 仅字面核对"
    elif todo and llm_ok:
        try:
            raw = await cli.chat(rag.build_verify_messages(sents, by_n, todo), max_tokens=120 + 80 * len(todo),
                                 json_mode=True, temperature=0, purpose="verify")
            verdicts = rag.parse_verify(raw, set(todo))
            method = "llm" if verdicts else "lexical"
            if not verdicts:
                note = "核对结果无法解析 · 改用字面重合度"
        except LLM_ERRORS as e:
            note = f"核对失败（{e}）· 改用字面重合度"
    rows = rag.assemble_check(sents, by_n, pre, verdicts)
    counts = {}
    for x in rows:
        counts[x["verdict"]] = counts.get(x["verdict"], 0) + 1
    return {"rows": rows, "method": method, "note": note, "counts": counts,
            "tokens": dict(cli.last) if method == "llm" else None, "model": cli.model("llm") if method == "llm" else None}


def short(kb, i, score=None):
    c = kb.chunks[i]
    d = kb.docs[c["doc_id"]]
    v = {"chunk": int(i), "doc_id": d["doc_id"], "title": d["title"], "wenhao": d["wenhao"],
         "date": d["written_date"], "issuer": d["issuer"]}
    if score is not None:
        v["score"] = round(float(score), 4)
    return v


async def run(kb, vectors, q, session=None, transport=None, cfg=None, tag="", validity=True):
    T = {}
    t_all = time.perf_counter()
    cli = Client(cfg or S.load(), transport=transport, session=session, tag=tag)
    llm_ok = cli.ready("llm")

    # ---------- 1 问题理解 ----------
    yield "stage", {"step": "understand"}
    t = time.perf_counter()
    und, note = None, ""
    if llm_ok:
        try:
            raw = await cli.chat(rag.build_understand_messages(q), max_tokens=320, json_mode=True, temperature=0,
                                 purpose="understand")
            und = rag.parse_understand(raw, q)
        except LLM_ERRORS as e:
            note = f"未用大模型：{e}"
            if isinstance(e, LimitReached):
                llm_ok = False
    else:
        note = no_key_note(cli, "llm") + " · 仅规则链接（文号正则 + 词典）"
    extra = (und["wenhao"] + [x["text"] for x in und["entities"]]) if und else []
    links = await run_in_threadpool(kb.merge_links, q, extra)
    T["understand"] = (time.perf_counter() - t) * 1000
    yield "understand", {"llm": und, "note": note, "ms": round(T["understand"]), "model": cli.model("llm") if und else None,
                         "tokens": dict(cli.last) if und else None,
                         "links": [{"node": n, "text": tx, "how": h, "label": kb.g.nodes[n]["label"],
                                    "type": kb.g.nodes[n]["type"]} for n, tx, h in links]}

    # ---------- 2 多路召回 ----------
    yield "stage", {"step": "recall"}
    t = time.perf_counter()
    rewrite = und["rewrite"] if und else q
    qv, emb, emb_label, vnote, ann_idx = await vectors.query(rewrite, cli)
    bm25_text = q if rewrite == q else f"{q} {rewrite}"
    r = await run_in_threadpool(partial(kb.search, q, "hybrid_graph", 10, True, True, qv, emb, links, bm25_text,
                                        ann=ann_idx))
    fused = r.pop("_fused_raw")
    T["recall"] = (time.perf_counter() - t) * 1000
    yield "recall", {"counts": r["stage_counts"],
                     "top": {s: v[:5] for s, v in r["stages"].items()}, "fused": r["fused"][:10],
                     "graph_weight": r["graph_weight"], "pinned": r["pinned"], "embedding": emb_label,
                     "vector_index": f"HNSW ef={ann_idx.hnsw.efSearch}" if ann_idx is not None else "精确",
                     "note": vnote, "ms": round(T["recall"]), "rewrite": rewrite}

    # ---------- 3 重排 ----------
    yield "stage", {"step": "rerank"}
    t = time.perf_counter()
    pool = kb.rerank_pool(fused, qv, emb, POOL_DOCS, POOL_PER_DOC)
    before = [short(kb, i) for i in pool]
    order, rnote, rmodel = None, "", None
    if cli.ready("rerank") and pool:
        try:
            docs = [kb.rerank_text(i) for i in pool]
            order = await cli.rerank(q, docs, top_n=len(docs))
            order = kb.merge_rerank(pool, order, lambda i: kb.chunks[i]["doc_id"], r["pinned"])
            rmodel = cli.model("rerank")
            if r["pinned"]:
                rnote = "点名文件（文号 / 书名号）置顶"
        except LLM_ERRORS as e:
            rnote = f"未重排（{e}）· 沿用 RRF 顺序"
    else:
        rnote = no_key_note(cli, "rerank") + " · 沿用 RRF 顺序"
    if order:
        after = [dict(short(kb, pool[j], s), before=j + 1) for j, s in order]
    else:
        after = [dict(b, before=j + 1) for j, b in enumerate(before)]
    T["rerank"] = (time.perf_counter() - t) * 1000
    yield "rerank", {"before": before, "after": after, "model": rmodel, "note": rnote, "ms": round(T["rerank"]),
                     "tokens": dict(cli.last) if rmodel else None, "pool": len(pool)}

    # ---------- 失效文件识别 ----------
    yield "stage", {"step": "validity"}
    t = time.perf_counter()
    ranked = [a["chunk"] for a in after]
    notes, changes = {}, []
    if validity:
        V = getattr(kb, "_validity", None)
        if V is None:
            V = kb._validity = Validity(kb)
        ranked, notes, changes = V.apply(ranked, qv, emb)
    T["validity"] = (time.perf_counter() - t) * 1000
    yield "validity", {"changes": changes, "checked": min(len(after), len(ranked)), "enabled": validity,
                       "ms": round(T["validity"])}

    # ---------- 来源 ----------
    sources = []
    by_chunk = {a["chunk"]: a for a in after}
    for k, i in enumerate(ranked[:N_SOURCES]):
        c = kb.chunks[i]
        d = kb.docs[c["doc_id"]]
        base = by_chunk.get(i) or short(kb, i)
        sources.append({**base, "n": k + 1, "text": c["text"], "url": d["url"], "topic": d["topic_l1"],
                        "validity": notes.get(i)})
    by_n = {s["n"]: s for s in sources}
    yield "sources", {"sources": sources}

    # ---------- 4 生成答案 ----------
    yield "stage", {"step": "generate"}
    t = time.perf_counter()
    text, mode, anote, first_ms = "", "llm", "", None
    if llm_ok and sources:
        try:
            async for piece in cli.chat_stream(rag.build_answer_messages(q, sources), max_tokens=600,
                                               purpose="answer"):
                if first_ms is None:
                    first_ms = (time.perf_counter() - t) * 1000
                text += piece
                yield "token", {"t": piece}
        except LLM_ERRORS as e:
            anote = f"生成失败（{e}）· 返回抽取式答案"
            if text:
                yield "token_reset", {}
            text = ""
    elif not sources:
        anote = "无相关资料"
    else:
        anote = (no_key_note(cli, "llm") if not cli.ready("llm") else "大模型不可用") + " · 返回抽取式答案"
    if text.strip() and mode == "llm":
        text = rag.drop_redundant_note(text)
    if not text.strip():
        mode = "extractive"
        picked = await run_in_threadpool(kb.extractive, q, [s["text"] for s in sources])
        text = "".join(f"{p['sentence']}[{p['cite']}]" for p in picked)
    T["generate"] = (time.perf_counter() - t) * 1000
    yield "answer", {"text": text, "mode": mode, "note": anote, "ms": round(T["generate"]),
                     "first_token_ms": round(first_ms) if first_ms else None,
                     "model": cli.model("llm") if mode == "llm" else None,
                     "tokens": dict(cli.last) if mode == "llm" else None, "n_sources": len(sources)}

    # ---------- 5 引用核对 ----------
    yield "stage", {"step": "verify"}
    t = time.perf_counter()
    res = await verify_answer(cli, text, sources, mode, llm_ok)
    T["verify"] = (time.perf_counter() - t) * 1000
    yield "verify", {**res, "ms": round(T["verify"])}

    yield "trace", {"stages": r["stages"], "fused": r["fused"], "links": r["links"], "paths": r["paths"],
                    "graph_weight": r["graph_weight"], "pinned": r["pinned"]}
    T["total"] = (time.perf_counter() - t_all) * 1000
    yield "done", {"ms": {k: round(v) for k, v in T.items()}}
