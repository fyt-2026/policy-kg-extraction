"""第 11 步：效力核对有没有用？

怎么造题（不看效力核对的结果，只看"不做效力核对时"的表现来选题）：
  1. 候选旧文件：库里有同名新版本的（kb.validity 的 newer）、被库内文件废止的、被后来的库内文件修改过的；
  2. 每份候选按题名造一个问题："<去掉'国务院关于''的通知'后的题名>的主要内容是什么？"（不加书名号，像普通人问）；
  3. 跑一遍不带效力核对的检索（三路 + 图谱 + 重排），只留下"排第一的资料正好是这份旧文件"的题——
     这正是朴素 RAG 会拿过期文件回答的情况；按 新版本 / 废止 / 修改 三类各取若干（seed=11），共 N 题。
  4. 同一批题、同样的检索结果，分别 不做 / 做 效力核对，各让大模型写一次答案（只生成，不做问题理解和引用核对，省钱）。
指标：
  现行文件进了资料   交给大模型的 6 段资料里有没有"现行文件"（新版本 / 发出废止的文件 / 发出修改的文件）
  第一段是现行的     排第一的资料是不是现行有效的（不是已废止、不是有新版本的旧文件）
  答案引用现行文件   答案里的 [n] 有没有指向现行文件
  答案说明了效力     答案里有没有提到 废止 / 新版本 / 修改 / 修订 / 替代 之类的话
用法：.\\run.ps1 s11_validity_eval.py [--yes] [--n 20]
"""
import argparse
import asyncio
import json
import random
import re
import time

from common import EVAL, REPORTS, write_json
from s10_eval_v2 import Env, cache_get, cache_put, run_mode
from kb import rag
from kb import settings as S
from kb.llm import Client, usage_summary
from kb.retrieval import KB
from kb.validity import Validity

OUT = REPORTS / "validity_eval.json"
STATUS_WORDS = re.compile(r"废止|新版本|修改|修订|替代|不再有效|已失效|更新")


def question_for(title):
    core = re.sub(r"^(国务院办公厅|国务院)(关于)?(印发|转发|批准)?", "", title)
    core = re.sub(r"(的通知|的批复|的意见|的决定|的函)$", "", core)
    return f"{core}的主要内容是什么？"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--yes", action="store_true")
    ap.add_argument("--n", type=int, default=20)
    a = ap.parse_args()
    env = Env()
    kb = env.kb
    tuned = json.loads((REPORTS / "tuned_weights.json").read_text(encoding="utf-8"))["gate"]
    KB.GATE = tuned
    V = Validity(kb)
    cands = []
    for did in sorted(V.newer):
        cands.append((did, "superseded"))
    for did in sorted(V.repealed_by):
        if any(n.startswith("doc:") for n in V.repealed_by[did]) and did not in V.newer:
            cands.append((did, "repealed"))
    for did in sorted(V.amended_by):
        if did not in V.newer and did not in V.repealed_by:
            cands.append((did, "amended"))
    random.Random(11).shuffle(cands)
    cands = cands[:240]
    pin, pout = S.price_of(S.load()["llm"]["model"])
    est = round(len(cands) * 0.002 + a.n * 2 * (2900 * pin + 380 * pout) / 1e6, 2)
    print(f"候选 {len(cands)} 份旧文件；重排 + {a.n}x2 次生成，预计约 {est} 元（已花 {usage_summary()['total_cost_cny']} 元）")
    if not a.yes:
        print("加 --yes 开始")
        return
    cli = Client(S.load(), tag="eval_")
    quota = {"superseded": a.n * 2 // 5, "repealed": a.n * 3 // 10, "amended": a.n - a.n * 2 // 5 - a.n * 3 // 10}
    picked = {k: [] for k in quota}

    async def go():
        qs = [question_for(kb.docs[d]["title"]) for d, _ in cands]
        await env.aremote_qvs(qs)
        for (did, kind), q in zip(cands, qs):
            if len(picked[kind]) >= quota[kind]:
                continue
            it = {"id": f"V{did}", "q": q, "gold": []}
            r, _, qv, emb = run_mode(env, it, "hybrid_graph", "remote" if env.remote is not None else "local", tuned)
            pool = kb.rerank_pool(r["_fused_raw"], qv, emb, 12, 2)
            name = f"vrerank_{cli.model('rerank')}_{did}"
            order = cache_get(name)
            if order is None:
                order = await cli.rerank(q, [kb.rerank_text(i) for i in pool], top_n=len(pool), purpose="validity_rerank")
                cache_put(name, order)
            order = kb.merge_rerank(pool, order, lambda i: kb.chunks[i]["doc_id"], r.get("pinned") or [])
            ranked = [pool[j] for j, _ in order]
            if not ranked or kb.chunks[ranked[0]]["doc_id"] != did:
                continue  # 朴素流程第一条不是这份旧文件 -> 不是我们要测的情况
            st = V.status(did)
            current = [b["doc_id"] for b in st["by"] if b["in_corpus"]]
            if not current:
                continue
            picked[kind].append({"did": did, "kind": kind, "q": q, "ranked": ranked, "qv": qv, "emb": emb,
                                 "current": current, "status": st["text"]})
        rows = []
        for kind in picked:
            for p in picked[kind]:
                row = {"doc_id": p["did"], "title": kb.docs[p["did"]]["title"], "kind": kind, "q": p["q"],
                       "current": p["current"], "current_titles": [kb.docs[c]["title"] for c in p["current"]]}
                for variant in ("without", "with"):
                    if variant == "with":
                        ranked, notes, _ = V.apply(p["ranked"], p["qv"], p["emb"])
                    else:
                        ranked, notes = p["ranked"], {}
                    srcs = []
                    for k, i in enumerate(ranked[:6]):
                        c = kb.chunks[i]
                        d = kb.docs[c["doc_id"]]
                        srcs.append({"n": k + 1, "doc_id": d["doc_id"], "title": d["title"], "wenhao": d["wenhao"],
                                     "date": d["written_date"], "text": c["text"], "validity": notes.get(i)})
                    name = f"vans_{variant}_{cli.model('llm')}_{p['did']}"
                    ans = cache_get(name)
                    if ans is None:
                        t = time.perf_counter()
                        txt = await cli.chat(rag.build_answer_messages(p["q"], srcs), max_tokens=600, purpose="validity_answer")
                        ans = {"text": txt, "ms": (time.perf_counter() - t) * 1000}
                        cache_put(name, ans)
                    cited = {srcs[n - 1]["doc_id"] for s in rag.split_answer(ans["text"]) for n in s["cites"] if 1 <= n <= len(srcs)}
                    top_state = V.status(srcs[0]["doc_id"])["state"] if srcs else "none"
                    row[variant] = {"current_in_sources": any(s["doc_id"] in p["current"] for s in srcs),
                                    "top_is_current_valid": top_state not in ("repealed", "superseded"),
                                    "answer_cites_current": bool(cited & set(p["current"])),
                                    "answer_mentions_status": bool(STATUS_WORDS.search(ans["text"])),
                                    "answer": ans["text"]}
                rows.append(row)
                print(kind, p["did"], {v: {k: row[v][k] for k in ("current_in_sources", "answer_cites_current")} for v in ("without", "with")})
        return rows

    rows = asyncio.run(go())
    n = len(rows)
    summ = {}
    for v in ("without", "with"):
        summ[v] = {k: sum(r[v][k] for r in rows) for k in ("current_in_sources", "top_is_current_valid", "answer_cites_current", "answer_mentions_status")}
    by_kind = {k: {v: sum(r[v]["answer_cites_current"] for r in rows if r["kind"] == k) for v in ("without", "with")} | {"n": sum(1 for r in rows if r["kind"] == k)}
               for k in ("superseded", "repealed", "amended")}
    out = {"n": n, "summary": summ, "by_kind": by_kind, "candidates_scanned": len(cands), "rows": rows,
           "method": __doc__.strip().splitlines()[2:12], "model": cli.model("llm"),
           "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"), "usage_after": usage_summary()}
    write_json(OUT, out)
    print(json.dumps({k: out[k] for k in ("n", "summary", "by_kind", "candidates_scanned")}, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
