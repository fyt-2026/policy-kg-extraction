"""第 10 步：v2 评测（dev / test 分开；调参只在 dev 上做，报告只看 test）。

用法（在 pipeline 目录，或 .\\run.ps1 s10_eval_v2.py <子命令>）：
  split       把 88 题按子集分层、随机（seed=2026）分成 dev 44 / test 44，写 data/eval/split.json
  retrieval   检索评测：BM25 / 本机向量 / 百炼向量 / 混合 / 混合+图谱（门控权重在 dev 上网格搜索）/
              混合+图谱+重排 / 完整流程（大模型改写 + 混合+图谱 + 重排）。--live 才跑要花钱的两种
  answers     在 30 道 test 题上跑完整问答（生成 + 引用核对），并记录各阶段耗时。要花钱，先打印估算
  judge       大模型当裁判：答案对不对、引用撑不撑得住。要花钱，先打印估算
  agreement   读 data/eval/manual_judgement.json（开发者本人逐条核对的结果）算与裁判的一致率
  all-free    split + retrieval（不加 --live）
所有大模型输出缓存到 data/eval/v2_cache/，重跑不重复花钱。结果写 reports/eval_v2.json。
"""
import argparse
import asyncio
import itertools
import json
import random
import re
import sys
import time
from collections import defaultdict

import numpy as np

from common import EVAL, REPORTS, ROOT, read_json, write_json

sys.path.insert(0, str(ROOT))
from kb import settings as S  # noqa: E402
from kb.llm import Client, usage_summary  # noqa: E402
from kb.retrieval import KB  # noqa: E402
from kb.vindex import index_text  # noqa: E402

OUT = REPORTS / "eval_v2.json"
CACHE = EVAL / "v2_cache"
SPLIT = EVAL / "split.json"
KS = (1, 3, 5, 10)
GRID = {"strong": [1.0, 2.0, 3.0, 4.0, 6.0], "title": [0.5, 1.0, 2.0], "weak": [0.25, 0.5, 1.0], "pin": [True, False]}
N_ANSWER = 30


def load_out():
    return read_json(OUT) if OUT.exists() else {}


def save_out(o):
    o["generated_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
    write_json(OUT, o)


def cache_get(name):
    p = CACHE / f"{name}.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None


def cache_put(name, obj):
    CACHE.mkdir(parents=True, exist_ok=True)
    (CACHE / f"{name}.json").write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding="utf-8")


# ---------------- split ----------------
def cmd_split():
    items = read_json(EVAL / "evalset.json")
    groups = defaultdict(list)
    for it in items:
        key = it["subset"] if it["subset"] != "relation" else "relation_" + it["id"][0]  # R 废止题 / B 依据题各自对半
        groups[key].append(it["id"])
    rnd = random.Random(2026)
    dev, test = [], []
    for k in sorted(groups):
        ids = sorted(groups[k])
        rnd.shuffle(ids)
        h = len(ids) // 2
        dev += ids[:h]
        test += ids[h:]
    out = {"seed": 2026, "method": "按子集分层（关系题再按 废止/依据 分），每层随机打乱后对半分", "dev": sorted(dev),
           "test": sorted(test)}
    write_json(SPLIT, out)
    print(f"dev {len(dev)} / test {len(test)}")
    return out


# ---------------- metrics ----------------
def rank_of(doc_ids, gold):
    for i, d in enumerate(doc_ids):
        if d in gold:
            return i + 1
    return None


def summarize(ranks):
    n = len(ranks)
    out = {f"hit@{k}": round(sum(1 for r in ranks if r and r <= k) / n, 4) for k in KS}
    out["mrr@10"] = round(sum(1 / r for r in ranks if r and r <= 10) / n, 4)
    out["n"] = n
    return out


def pct(xs):
    return {"p50": round(float(np.percentile(xs, 50)), 1), "p95": round(float(np.percentile(xs, 95)), 1),
            "n": len(xs)} if xs else None


class Env:
    def __init__(self):
        self.kb = KB(ROOT)
        self.items = {it["id"]: it for it in read_json(EVAL / "evalset.json")}
        sp = read_json(SPLIT) if SPLIT.exists() else cmd_split()
        self.dev = [self.items[i] for i in sp["dev"]]
        self.test = [self.items[i] for i in sp["test"]]
        self.cfg = S.load()
        e = self.cfg["embedding"]
        from kb.vindex import read_meta, remote_path
        meta = read_meta(e["model"], int(e.get("dimensions", 1024)))
        self.remote = None
        if meta and meta.get("n_chunks") == len(self.kb.chunks):
            self.remote = np.load(remote_path(e["model"], int(e.get("dimensions", 1024))))
            self.remote_label = f"百炼 {e['model']}"
        self.qv_local = {}
        self.qv_remote = {}

    def local_qv(self, q):
        if q not in self.qv_local:
            self.qv_local[q] = self.kb.qvec(q)
        return self.qv_local[q]

    def remote_qvs(self, qs):
        asyncio.run(self.aremote_qvs(qs))

    async def aremote_qvs(self, qs):
        """百炼查询向量，缓存到文件（44+44 题约 2000 token，约 0.001 元）。"""
        if self.remote is None:
            return
        name = f"qv_{S.load()['embedding']['model']}"
        c = cache_get(name) or {}
        need = [q for q in qs if q not in c]
        if need:
            vecs = await Client(self.cfg).embed(need, purpose="eval_query")
            for q, v in zip(need, vecs):
                c[q] = v
            cache_put(name, c)
        for q in qs:
            v = np.asarray(c[q], dtype=np.float32)
            self.qv_remote[q] = v / max(float(np.linalg.norm(v)), 1e-8)


def docs_of(kb, r):
    return [h["doc_id"] for h in r["hits"]]


def run_mode(env, it, mode, vec="remote", gate=None, rewrite=None, links=None):
    kb = env.kb
    q = it["q"]
    if vec == "remote" and env.remote is not None:
        qv, emb = env.qv_remote[rewrite or q], env.remote
    else:
        qv, emb = env.local_qv(rewrite or q), kb.emb
    bm = q if not rewrite or rewrite == q else f"{q} {rewrite}"
    t = time.perf_counter()
    r = kb.search(q, mode=mode, k=10, trace=False, qv=qv, emb=emb, links=links, bm25_text=bm, weights=gate)
    return r, (time.perf_counter() - t) * 1000, qv, emb


def tune(env, vec):
    best = None
    rows = []
    for s, t, w, p in itertools.product(GRID["strong"], GRID["title"], GRID["weak"], GRID["pin"]):
        gate = {"strong": s, "title": t, "weak": w, "pin": p}
        ranks = []
        for it in env.dev:
            r, _, _, _ = run_mode(env, it, "hybrid_graph", vec, gate)
            ranks.append(rank_of(docs_of(env.kb, r), set(it["gold"])))
        m = summarize(ranks)
        key = (m["mrr@10"], m["hit@1"], -(s + t + w))
        rows.append({"gate": gate, **m})
        if best is None or key > best[0]:
            best = (key, gate, m)
    return best[1], best[2], rows


# ---------------- retrieval ----------------
async def rerank_docs(env, it, r, qv, emb, cli):
    """一次重排调用，返回 (保留点名文件置顶的文件序, 纯按重排分数的文件序, 耗时)。"""
    kb = env.kb
    r_fused, pinned = r["_fused_raw"], r.get("pinned") or []
    pool = kb.rerank_pool(r_fused, qv, emb, 12, 2)
    docs = [kb.rerank_text(i) for i in pool]
    name = f"rerank2_{cli.model('rerank')}_{it['id']}_{abs(hash(tuple(pool))) % 10 ** 8}"
    order = cache_get(name)
    t = time.perf_counter()
    if order is None:
        order = await cli.rerank(it["q"], docs, top_n=len(docs), purpose="eval_rerank")
        cache_put(name, order)
        ms = (time.perf_counter() - t) * 1000
    else:
        ms = None
    def docs_in(o):
        seen, out = set(), []
        for j, _ in o:
            d = kb.chunks[pool[j]]["doc_id"]
            if d not in seen:
                seen.add(d)
                out.append(d)
        for i, _ in r_fused:
            d = kb.chunks[i]["doc_id"]
            if d not in seen:
                seen.add(d)
                out.append(d)
        return out

    pinned_order = kb.merge_rerank(pool, order, lambda i: kb.chunks[i]["doc_id"], pinned)
    return docs_in(pinned_order), docs_in(order), ms


async def understand(env, it, cli):
    from kb import rag
    name = f"understand_{cli.model('llm')}_{it['id']}"
    c = cache_get(name)
    if c is None:
        t = time.perf_counter()
        raw = await cli.chat(rag.build_understand_messages(it["q"]), max_tokens=320, json_mode=True, temperature=0,
                             purpose="eval_understand")
        c = {"raw": raw, "ms": (time.perf_counter() - t) * 1000}
        cache_put(name, c)
    return rag.parse_understand(c["raw"], it["q"]), c["ms"]


def cmd_retrieval(live=False):
    env = Env()
    out = load_out()
    kb = env.kb
    has_remote = env.remote is not None
    if has_remote:
        env.remote_qvs([it["q"] for it in env.dev + env.test])
    vec = "remote" if has_remote else "local"
    t = time.time()
    gate, dev_best, grid_rows = tune(env, vec)
    print("dev 上选出的门控权重：", gate, dev_best, f"{time.time() - t:.0f}s")
    write_json(REPORTS / "tuned_weights.json", {"gate": gate, "tuned_on": "dev", "vector": vec, "dev_metrics": dev_best,
                                                "grid": GRID, "objective": "dev MRR@10，平分看 Hit@1，再平分取权重和最小"})
    equal = {"strong": 1.0, "title": 1.0, "weak": 1.0, "pin": False}
    modes = [("bm25", "BM25 关键词", "bm25", "local", None),
             ("vector_local", "本机向量 bge-small-zh", "vector", "local", None)]
    if has_remote:
        modes.append(("vector_remote", f"百炼向量 {S.load()['embedding']['model']}", "vector", "remote", None))
    modes += [("hybrid", "关键词 + 向量", "hybrid", vec, None),
              ("hybrid_graph_equal", "关键词 + 向量 + 图谱（三路等权）", "hybrid_graph", vec, equal),
              ("hybrid_graph", "关键词 + 向量 + 图谱（按 dev 调好的权重）", "hybrid_graph", vec, gate)]
    res = {"vector_used_for_hybrid": env.remote_label if has_remote else "本机 bge-small-zh", "modes": {}, "labels": {}}
    per_q = defaultdict(dict)
    lat = defaultdict(list)
    for split_name, items in (("dev", env.dev), ("test", env.test)):
        for key, label, mode, v, g in modes:
            ranks = []
            for it in items:
                r, ms, _, _ = run_mode(env, it, mode, v, g)
                rk = rank_of(docs_of(kb, r), set(it["gold"]))
                ranks.append(rk)
                per_q[it["id"]][key] = rk
                if split_name == "test":
                    lat[key].append(ms)
            res["modes"].setdefault(key, {})[split_name] = summarize(ranks)
            res["labels"][key] = label
    pending = []
    if live and S.section_ready(env.cfg, "rerank")[0] and S.section_ready(env.cfg, "llm")[0]:
        cli = Client(env.cfg)

        async def live_modes():
            for split_name, items in (("dev", env.dev), ("test", env.test)):
                rr, rn, fr = [], [], []
                for it in items:
                    r, _, qv, emb = run_mode(env, it, "hybrid_graph", vec, gate)
                    order, order_np, ms = await rerank_docs(env, it, r, qv, emb, cli)
                    rk = rank_of(order, set(it["gold"]))
                    rr.append(rk)
                    per_q[it["id"]]["hybrid_graph_rerank"] = rk
                    rn.append(rank_of(order_np, set(it["gold"])))
                    per_q[it["id"]]["hybrid_graph_rerank_nopin"] = rn[-1]
                    if split_name == "test" and ms:
                        lat["rerank_call"].append(ms)
                    if split_name == "test":
                        und, ums = await understand(env, it, cli)
                        lat["understand_call"].append(ums)
                        links = kb.merge_links(it["q"], und["wenhao"] + [x["text"] for x in und["entities"]])
                        if has_remote:
                            await env.aremote_qvs([und["rewrite"]])
                        r2, _, qv2, emb2 = run_mode(env, it, "hybrid_graph", vec, gate, rewrite=und["rewrite"],
                                                    links=links)
                        order2, _, _ = await rerank_docs(env, it, r2, qv2, emb2, cli)
                        rk2 = rank_of(order2, set(it["gold"]))
                        fr.append(rk2)
                        per_q[it["id"]]["full"] = rk2
                res["modes"].setdefault("hybrid_graph_rerank", {})[split_name] = summarize(rr)
                res["modes"].setdefault("hybrid_graph_rerank_nopin", {})[split_name] = summarize(rn)
                if fr:
                    res["modes"].setdefault("full", {})[split_name] = summarize(fr)
            res["labels"]["hybrid_graph_rerank"] = f"关键词 + 向量 + 图谱 + 重排（{cli.model('rerank')}）"
            res["labels"]["full"] = f"完整流程：大模型改写问题 + 上一行（{cli.model('llm')}）"
            res["labels"]["hybrid_graph_rerank_nopin"] = "再加重排，但不保留点名文件置顶（对照）"

        asyncio.run(live_modes())
    else:
        pending = ["hybrid_graph_rerank", "full"]
    for s in ("manual", "wenhao", "relation"):
        res.setdefault("subsets_test", {})[s] = {
            k: summarize([per_q[it["id"]][k] for it in env.test if it["subset"] == s])
            for k in res["modes"] if all(k in per_q[it["id"]] for it in env.test)}
    res["latency_ms_test"] = {k: pct(v) for k, v in lat.items()}
    res["tuned_gate"] = gate
    res["equal_gate"] = equal
    res["pending"] = pending
    res["n_dev"], res["n_test"] = len(env.dev), len(env.test)
    res["grid_size"] = len(grid_rows)
    out["retrieval"] = res
    out["per_question_retrieval"] = per_q
    out["usage_after"] = usage_summary()
    save_out(out)
    print(json.dumps({k: v.get("test") for k, v in res["modes"].items()}, ensure_ascii=False, indent=1))


# ---------------- answers ----------------
def answer_items(env):
    test = env.test
    man = [it for it in test if it["subset"] == "manual"]
    other = [it for it in test if it["subset"] != "manual"]
    rnd = random.Random(30)
    return (man + rnd.sample(other, max(0, N_ANSWER - len(man))))[:N_ANSWER]


def est_answers(n):
    pin, pout = S.price_of(S.load()["llm"]["model"])
    tin, tout = 700 + 2900 + 2300, 150 + 380 + 250  # 理解 + 生成 + 核对，按 dev 上的试跑量级估
    return round(n * (tin * pin + tout * pout) / 1e6 + n * 12000 * 0.5 / 1e6, 2)


def cmd_answers(yes=False):
    from app.qa import Vectors, run as run_qa
    env = Env()
    items = answer_items(env)
    cost = est_answers(len(items))
    print(f"{len(items)} 题完整问答，预计约 {cost} 元（已花 {usage_summary()['total_cost_cny']} 元）")
    if not yes:
        print("加 --yes 开始")
        return
    vec = Vectors(env.kb)
    from kb.validity import Validity
    V = Validity(env.kb)
    tuned = read_json(REPORTS / "tuned_weights.json")
    if tuned:
        KB.GATE = tuned["gate"]
    rows = []

    async def go():
        for it in items:
            name = f"answer_{S.load()['llm']['model']}_{it['id']}"
            c = cache_get(name)
            if c is None:
                ev = {}
                tokens = []
                async for e, d in run_qa(env.kb, vec, it["q"], tag="eval_"):
                    if e == "token":
                        tokens.append(d["t"])
                    elif e not in ("stage", "token_reset"):
                        ev[e] = d
                c = {"id": it["id"], "q": it["q"], "answer": ev["answer"], "verify": ev["verify"], "verify_version": 2,
                     "sources": [{k: s.get(k) for k in ("n", "doc_id", "title", "text", "chunk", "validity")}
                                 for s in ev["sources"]["sources"]],
                     "validity_changes": ev["validity"]["changes"],
                     "understand": ev["understand"]["llm"], "ms": ev["done"]["ms"],
                     "first_token_ms": ev["answer"].get("first_token_ms"),
                     "embedding": ev["recall"]["embedding"], "rerank_model": ev["rerank"]["model"]}
                cache_put(name, c)
            elif c.get("verify_version") != 2:
                # 第一次跑时分句把"；"也当句末，并列分句被误判为没标出处；换新分句规则后只重做核对这一步（约 0.03 元/题）
                from app.qa import verify_answer
                for s in c["sources"]:
                    s.setdefault("validity", V.status(s["doc_id"]))
                t = time.perf_counter()
                c["verify"] = await verify_answer(Client(S.load(), tag="eval_"), c["answer"]["text"], c["sources"],
                                                  c["answer"]["mode"])
                c["ms"]["verify"] = round((time.perf_counter() - t) * 1000)
                c["verify_version"] = 2
                cache_put(name, c)
            gold = set(it["gold"])
            c["gold_in_sources"] = any(s["doc_id"] in gold for s in c["sources"])
            c["hint"] = it.get("hint", "")
            c["hint_in_answer"] = bool(c["hint"]) and c["hint"] in c["answer"]["text"]
            ext = env.kb.extractive(it["q"], [s["text"] for s in c["sources"]])
            c["extractive_text"] = "".join(p["sentence"] for p in ext)
            c["hint_in_extractive"] = bool(c["hint"]) and c["hint"] in c["extractive_text"]
            rows.append(c)
            print(it["id"], c["answer"]["mode"], c["verify"]["counts"], c["ms"].get("total"))

    asyncio.run(go())
    out = load_out()
    stages = defaultdict(list)
    for c in rows:
        for k, v in c["ms"].items():
            stages[k].append(v)
        if c.get("first_token_ms"):
            stages["first_token"].append(c["first_token_ms"])
    vc = defaultdict(int)
    for c in rows:
        for k, v in c["verify"]["counts"].items():
            vc[k] += v
    hint_rows = [c for c in rows if c["hint"]]
    out["answers"] = {
        "n": len(rows), "ids": [c["id"] for c in rows],
        "llm_mode": sum(1 for c in rows if c["answer"]["mode"] == "llm"),
        "gold_in_sources": round(sum(c["gold_in_sources"] for c in rows) / len(rows), 4),
        "verify_counts": dict(vc),
        "hint_n": len(hint_rows),
        "hint_in_llm_answer": sum(c["hint_in_answer"] for c in hint_rows),
        "hint_in_extractive": sum(c["hint_in_extractive"] for c in hint_rows),
        "latency_ms": {k: pct(v) for k, v in stages.items()},
    }
    out["usage_after"] = usage_summary()
    save_out(out)
    print(json.dumps(out["answers"], ensure_ascii=False, indent=1))


JUDGE_SYSTEM = """你是严格的评测员，评估一个政策文件问答系统的回答。你会拿到：问题、标准出处文件的题名、（可能有的）标准答案片段、
系统回答，以及系统回答引用的资料原文。请判断：
1. correctness：回答是否正确回答了问题。"correct" = 关键信息正确且切题；"partial" = 部分正确或答非所问一部分；
   "wrong" = 错误、编造，或在资料足够时却说找不到。若有标准答案片段，回答必须与之一致才算 correct。
2. citation：回答里每个带 [n] 的句子，所引资料是否支撑它。"all" = 全部撑得住；"most" = 大部分；"few" = 大多撑不住；
   "none_cited" = 没有引用。
只输出一个 JSON 对象（不是数组），恰好三个字段，例如：
{"correctness": "correct", "citation": "all", "reason": "回答给出了正确的施行日期，引用的资料原文写明了这一点"}
correctness 只能是 correct / partial / wrong；citation 只能是 all / most / few / none_cited；reason 不超过 60 字。"""


def cmd_judge(yes=False):
    env = Env()
    items = answer_items(env)
    pin, pout = S.price_of(S.load()["llm"]["model"])
    cost = round(len(items) * (3200 * pin + 120 * pout) / 1e6, 2)
    print(f"{len(items)} 题裁判，预计约 {cost} 元（已花 {usage_summary()['total_cost_cny']} 元）")
    if not yes:
        print("加 --yes 开始")
        return
    cli = Client(S.load())
    model = cli.model("llm")
    res = []

    async def go():
        for it in items:
            a = cache_get(f"answer_{model}_{it['id']}")
            if a is None:
                print("缺答案，先跑 answers：", it["id"])
                continue
            name = f"judge_{model}_{it['id']}"
            j = cache_get(name)
            if j is None:
                gold_titles = "；".join(env.kb.docs[g]["title"] for g in it["gold"][:3] if g in env.kb.docs)
                src = "\n\n".join(f"[{s['n']}] {s['title']}\n{s['text']}" for s in a["sources"])
                msg = (f"问题：{it['q']}\n标准出处文件：{gold_titles}\n标准答案片段：{it.get('hint') or '（无）'}\n\n"
                       f"系统回答：\n{a['answer']['text']}\n\n引用的资料：\n{src}")
                raw = await cli.chat([{"role": "system", "content": JUDGE_SYSTEM}, {"role": "user", "content": msg}],
                                     max_tokens=160, json_mode=True, temperature=0, purpose="eval_judge")
                try:
                    j = json.loads(raw)
                except json.JSONDecodeError:
                    j = {"correctness": "unparsable", "citation": "unparsable", "reason": raw[:80]}
                cache_put(name, j)
            # 模型偶尔不按格式回（回成数组、或干脆输出别的结构）：先在原文里找字段，找不到就记为无法解析、不计入统计
            s = json.dumps(j, ensure_ascii=False).replace('\\"', '"')
            mc = re.search(r'"correctness":\s*"(correct|partial|wrong)"', s)
            mi = re.search(r'"citation":\s*"(all|most|few|none_cited)"', s)
            j = {"correctness": mc.group(1) if mc else "unparsable", "citation": mi.group(1) if mi else "unparsable",
                 "reason": (j.get("reason", "") if isinstance(j, dict) else "")[:120] if mc else "裁判没有按格式输出"}
            res.append({"id": it["id"], **j})

    asyncio.run(go())
    out = load_out()
    def cnt(k):
        out = defaultdict(int)
        for r in res:
            out[str(r.get(k))] += 1
        return dict(sorted(out.items()))
    valid = [r for r in res if r["correctness"] != "unparsable"]
    out["judge"] = {"n": len(valid), "n_asked": len(res), "unparsable": len(res) - len(valid), "model": model, "correctness": cnt("correctness"), "citation": cnt("citation"),
                    "rows": res, "caveat": "裁判与生成用的是同一个模型（Key 只开放了这一个对话模型），可能偏宽"}
    out["usage_after"] = usage_summary()
    save_out(out)
    print(json.dumps({k: out["judge"][k] for k in ("n", "correctness", "citation")}, ensure_ascii=False))


def cmd_agreement():
    out = load_out()
    man = read_json(EVAL / "manual_judgement.json")
    jr = {r["id"]: r for r in out["judge"]["rows"]}
    pairs = [(m, jr[m["id"]]) for m in man["rows"] if m["id"] in jr and jr[m["id"]].get("correctness") != "unparsable"]
    agree_c = sum(1 for m, j in pairs if m["correctness"] == j.get("correctness"))
    lenient = sum(1 for m, j in pairs if (m["correctness"] == "correct") == (j.get("correctness") == "correct"))
    out["agreement"] = {"n": len(pairs), "exact_correctness": agree_c, "binary_correct_vs_not": lenient,
                        "rate_exact": round(agree_c / len(pairs), 4), "rate_binary": round(lenient / len(pairs), 4),
                        "manual_correct": sum(1 for m, _ in pairs if m["correctness"] == "correct"),
                        "judge_correct_same_items": sum(1 for _, j in pairs if j.get("correctness") == "correct"),
                        "disagreements": [{"id": m["id"], "manual": m["correctness"], "judge": j.get("correctness"),
                                           "note": m.get("note", "")} for m, j in pairs
                                          if m["correctness"] != j.get("correctness")],
                        "annotator": man.get("annotator", "")}
    save_out(out)
    print(json.dumps(out["agreement"], ensure_ascii=False, indent=1))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["split", "retrieval", "answers", "judge", "agreement", "all-free"])
    ap.add_argument("--live", action="store_true")
    ap.add_argument("--yes", action="store_true")
    a = ap.parse_args()
    if a.cmd in ("split", "all-free"):
        cmd_split()
    if a.cmd in ("retrieval", "all-free"):
        cmd_retrieval(live=a.live)
    if a.cmd == "answers":
        cmd_answers(a.yes)
    if a.cmd == "judge":
        cmd_judge(a.yes)
    if a.cmd == "agreement":
        cmd_agreement()


if __name__ == "__main__":
    main()
