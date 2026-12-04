"""第 7 步：评测检索模式。

模式：bm25 / vector / hybrid(BM25+向量 RRF) / graph(只用图谱) / hybrid_graph(三路 RRF，图谱权重按链接把握程度门控)
另加消融 hybrid_graph_eq：三路等权 RRF（门控之前的版本），用来看门控带来多少变化。
指标（文件级，一个文件只算一次）：
  Hit@k  前 k 个文件里至少有一个金标准文件的问题占比
  MRR@10 第一个金标准文件名次的倒数（10 名以外记 0）的平均
  延迟    kb.search() 的墙钟时间（含查询向量编码），单线程、CPU、先预热；P50/P95 用 numpy.percentile
另外记录：抽取式答案句是否包含 hint（只对手写题里写了 hint 的题统计）。
输出 reports/eval_results.json（含逐题名次）。
"""
import json
import platform
import time

import numpy as np

from common import EVAL, REPORTS, ROOT, read_json, write_json
from kb.retrieval import KB, MODE_LABEL, MODES

KS = (1, 3, 5, 10)
EVAL_MODES = MODES + ["hybrid_graph_eq"]
LABELS = {**MODE_LABEL, "hybrid_graph_eq": "融合+图谱(等权)"}


def rank_of(hits, gold):
    for i, h in enumerate(hits):
        if h["doc_id"] in gold:
            return i + 1
    return None


def summarize(ranks):
    n = len(ranks)
    out = {f"hit@{k}": round(sum(1 for r in ranks if r and r <= k) / n, 4) for k in KS}
    out["mrr@10"] = round(sum(1 / r for r in ranks if r and r <= 10) / n, 4)
    out["n"] = n
    return out


def run(kb, q, m):
    if m == "hybrid_graph_eq":
        return kb.search(q, mode="hybrid_graph", k=10, gate=False)
    return kb.search(q, mode=m, k=10)


def main():
    items = read_json(EVAL / "evalset.json")
    t0 = time.time()
    kb = KB(ROOT)
    load_s = time.time() - t0
    for q in ("国务院关于印发通知", "婚姻登记", "国发〔2016〕43号"):
        for m in EVAL_MODES:
            run(kb, q, m)
    per_q = []
    lat = {m: [] for m in EVAL_MODES}
    for it in items:
        gold = set(it["gold"])
        row = {"id": it["id"], "subset": it["subset"], "q": it["q"], "ranks": {}}
        for m in EVAL_MODES:
            t = time.perf_counter()
            r = run(kb, it["q"], m)
            lat[m].append((time.perf_counter() - t) * 1000)
            row["ranks"][m] = rank_of(r["hits"], gold)
        per_q.append(row)
    res = {"modes": {}, "subsets": {}, "latency_ms": {}}
    for m in EVAL_MODES:
        res["modes"][m] = {"label": LABELS[m], **summarize([p["ranks"][m] for p in per_q])}
        res["latency_ms"][m] = {"p50": round(float(np.percentile(lat[m], 50)), 1),
                                "p95": round(float(np.percentile(lat[m], 95)), 1),
                                "mean": round(float(np.mean(lat[m])), 1)}
    for s in ("manual", "wenhao", "relation"):
        res["subsets"][s] = {m: summarize([p["ranks"][m] for p in per_q if p["subset"] == s]) for m in EVAL_MODES}

    # 抽取式答案：答案句里是否出现 hint（如"2小时""5.5%"）
    hint_items = [it for it in items if it.get("hint")]
    ok, ans_lat, answers = 0, [], []
    for it in hint_items:
        t = time.perf_counter()
        a = kb.answer(it["q"], mode="hybrid_graph")
        ans_lat.append((time.perf_counter() - t) * 1000)
        text = " ".join(x["sentence"] for x in a["answer"])
        hit = it["hint"] in text
        ok += hit
        answers.append({"id": it["id"], "hint": it["hint"], "hit": hit, "answer": [x["sentence"] for x in a["answer"]]})
    res["answer_hint"] = {"n": len(hint_items), "contains_hint": ok, "rate": round(ok / max(1, len(hint_items)), 4),
                          "latency_ms_p50": round(float(np.percentile(ans_lat, 50)), 1),
                          "latency_ms_p95": round(float(np.percentile(ans_lat, 95)), 1)}
    res["n_questions"] = len(items)
    res["kb_load_s"] = round(load_s, 1)
    res["env"] = {"python": platform.python_version(), "machine": platform.processor() or platform.machine(),
                  "os": platform.platform(), "device": "CPU"}
    res["labels"] = LABELS
    res["per_question"] = per_q
    res["answers"] = answers
    res["generated_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
    write_json(REPORTS / "eval_results.json", res)
    print(json.dumps({k: v for k, v in res.items() if k not in ("per_question", "answers", "subsets")},
                     ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
