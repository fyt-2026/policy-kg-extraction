"""把 v2 的结果汇总进 FACTS.json 的 "v2" 字段（v1 的数字原样保留）。每个数字写明怎么算、出自哪个文件。
用法：.venv\\Scripts\\python tools\\facts_v2.py
"""
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from kb import settings as S  # noqa: E402
from kb.llm import usage_summary  # noqa: E402


def rj(p):
    p = ROOT / p
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None


def f(value, how, source, unit=""):
    return {"value": value, "unit": unit, "how": how, "source": source}


def main():
    ev, va, hb = rj("reports/eval_v2.json"), rj("reports/validity_eval.json"), rj("reports/hnsw_bench.json")
    gm, cal = rj("reports/graphmap_stats.json"), rj("reports/embed_calibration.json")
    meta = rj("data/index/emb_text-embedding-v4_1024.meta.json")
    tuned = rj("reports/tuned_weights.json")
    R = ev["retrieval"]
    T = {k: v["test"] for k, v in R["modes"].items()}
    D = {k: v.get("dev") for k, v in R["modes"].items()}
    A, J, G = ev["answers"], ev["judge"], ev["agreement"]
    vc = A["verify_counts"]
    checked = sum(v for k, v in vc.items() if k not in ("skip", "abstain"))
    u = usage_summary()
    out = {
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "names": {"full": "非结构化政策文本抽取与知识图谱构建", "short": "政策文件数据图谱", "feature": "失效文件识别"},
        "models": {"llm": S.DEFAULTS["llm"]["model"], "rerank": S.DEFAULTS["rerank"]["model"],
                   "embedding": S.DEFAULTS["embedding"]["model"] + "（1024 维）", "local_embedding": S.LOCAL_EMBED_MODEL,
                   "prices_cny_per_m_tokens": {m: S.PRICES[m] for m in ("qwen4-max", "qwen3-rerank", "text-embedding-v4")},
                   "note": "这把 Key 设了模型白名单，只开放这三个；价格为百炼北京地域原价（2026-12-03 查文档）"},
        "llm_spend": f(round(u["total_cost_cny"], 2), "logs/llm_usage.jsonl 里所有调用按原价估算的花费之和（含重建索引、评测、截图和调试）",
                       "logs/llm_usage.jsonl", "元"),
        "llm_calls": f(u["total_calls"], "同上，调用次数", "logs/llm_usage.jsonl", "次"),
        "graph_map": {
            "nodes": f(gm["nodes"], "全局地图的点：有文件-文件关系的库内文件 + 被引用 >=6 次的库外文件 + 前 60 个部委 + 前 90 个主题", "reports/graphmap_stats.json", "个"),
            "edges": f(gm["edges"], "地图里的线（同一对点只留一条）", "reports/graphmap_stats.json", "条"),
            "communities_named": f(gm["communities_named"], "Louvain（seed=42）分出的社区里 >=25 个点的，按社区内连边最多的主题词命名", "reports/graphmap_stats.json", "个"),
            "modularity": f(gm["modularity"], "Louvain 划分的模块度", "reports/graphmap_stats.json"),
            "layout": f("ForceAtlas2（Barnes-Hut、linLog、strong gravity）900 轮 + noverlap，构建时算好", "tools/frontend/layout.mjs", "data/graph/map.json"),
        },
        "embedding_index": {
            "chunks": f(meta["n_chunks"], "用百炼 text-embedding-v4 重新编码的段落数", "data/index/emb_text-embedding-v4_1024.meta.json", "段"),
            "tokens_per_char": f(cal["tokens_per_char"], f"随机 {cal['n']} 段原文真实调用的 token 数 / 字数，用来估算重建花费", "reports/embed_calibration.json"),
            "estimated_tokens": f(int(20975122 * cal["tokens_per_char"]), "全库 20,975,122 字 x 上面的比例", "tools/reindex.py 的估算输出", "token"),
            "estimated_cost": f(round(20975122 * cal["tokens_per_char"] * 0.5 / 1e6, 2), "估算 token x 0.5 元/百万", "同上", "元"),
            "note": "第一次重建在 20,020 段时进程被中断，断点续跑完成；meta 里的 tokens/seconds 只是第二段的",
        },
        "split": f({"dev": R["n_dev"], "test": R["n_test"]}, "88 题按子集分层（关系题再按废止/依据分）随机对半，seed=2026", "data/eval/split.json", "题"),
        "tuned_gate": f(tuned["gate"], f"在 dev 上网格搜索 {R['grid_size']} 组（图谱一路在 RRF 里的三档权重 + 是否置顶），目标 dev MRR@10", "reports/tuned_weights.json"),
        "retrieval_test": {k: f(v, R["labels"][k] + "；文件级，44 道 test 题", "reports/eval_v2.json") for k, v in T.items()},
        "retrieval_dev": {k: v for k, v in D.items() if v},
        "retrieval_test_by_subset_hit1": R["subsets_test"],
        "rerank_pin_history": f({"first_run_test_hit1": 0.6364, "first_run_wenhao_hit1": 0.2,
                                 "after_rule_test_hit1": T["hybrid_graph_rerank"]["hit@1"]},
                                "第一次跑重排时没保留“问题里点名的文件置顶”，文号题第一条命中从 100% 掉到 20%（dev、test 都如此）；"
                                "加上规则并把文号写进交给重排的文字后重跑。规则是看到这个结果后加的", "reports/eval_v2.json（第一次的数字记在这里）"),
        "answers": {
            "n": f(A["n"], "test 里的 24 道手写题 + 随机 6 道其他题，跑完整问答", "reports/eval_v2.json", "题"),
            "gold_in_sources": f(A["gold_in_sources"], "交给大模型的 6 段资料里包含金标准文件的题占比", "reports/eval_v2.json"),
            "hint_in_llm_answer": f(f"{A['hint_in_llm_answer']}/{A['hint_n']}", "有标准答案片段的题里，大模型回答包含该片段的", "reports/eval_v2.json"),
            "hint_in_extractive": f(f"{A['hint_in_extractive']}/{A['hint_n']}", "同一批资料用直接摘句（不用大模型）包含该片段的", "reports/eval_v2.json"),
            "citation_supported": f(round(vc.get("supported", 0) / checked, 4), f"引用核对判定“有原文支撑”的句子 / 需要核对的句子（{vc.get('supported', 0)}/{checked}；不含过渡短句和“资料里没有”的句子）", "reports/eval_v2.json"),
            "citation_flagged": f(vc.get("unsupported", 0) + vc.get("no_cite", 0) + vc.get("bad_cite", 0), "被标为找不到依据或没标出处的句子数", "reports/eval_v2.json", "句"),
            "citation_partial": f(vc.get("partial", 0), "只有部分依据的句子数", "reports/eval_v2.json", "句"),
            "latency_ms": f(A["latency_ms"], "30 题完整问答每一步的墙钟耗时 P50/P95（含百炼调用）", "reports/eval_v2.json", "ms"),
        },
        "judge": f({k: J[k] for k in ("n", "n_asked", "unparsable", "correctness", "citation")},
                   "qwen4-max 拿问题、金标准题名、答案片段、回答和所引资料打分；和生成用的是同一个模型", "reports/eval_v2.json"),
        "judge_agreement": f({k: G[k] for k in ("n", "exact_correctness", "rate_exact", "manual_correct", "judge_correct_same_items")},
                             "开发者本人对 18 道题逐条判断（判断时没看裁判结论），与裁判结论完全一致的比例", "data/eval/manual_judgement.json"),
        "validity": {
            "n": f(va["n"], f"从 {va['candidates_scanned']} 份有新版本 / 被废止 / 被修改的旧文件按题名造题，只留不做失效文件识别时排第一的正是旧文件的", "reports/validity_eval.json", "题"),
            "answer_cites_current": f({"without": va["summary"]["without"]["answer_cites_current"], "with": va["summary"]["with"]["answer_cites_current"]},
                                      "答案的 [n] 指向现行文件（新版本 / 发出废止的文件 / 发出修改的文件）的题数", "reports/validity_eval.json", "题"),
            "top_source_current": f({"without": va["summary"]["without"]["top_is_current_valid"], "with": va["summary"]["with"]["top_is_current_valid"]},
                                    "交给大模型的第一段资料不是已废止 / 有新版本的旧文件的题数", "reports/validity_eval.json", "题"),
            "by_kind": f(va["by_kind"], "按旧文件类型分：superseded 同名新版本，repealed 被废止，amended 被修改（数字是答案引用现行文件的题数）", "reports/validity_eval.json"),
            "mentions_status": f({"without": va["summary"]["without"]["answer_mentions_status"], "with": va["summary"]["with"]["answer_mentions_status"]},
                                 "答案里出现 废止/新版本/修改/修订/替代 等词的题数；两者差不多，很多旧文件原文自己就写着被修订过，这个指标区分度低", "reports/validity_eval.json", "题"),
        },
        "hnsw": {k: hb[k] for k in ("local_bge_small_zh", "bailian_text_embedding_v4", "end_to_end_test", "queries")},
        "json_mode_finding": f("百炼 qwen4-max 打开 response_format=json_object 时，问题理解 3 次里 3 次输出与提示词无关的 JSON 结构；关掉后按格式输出。"
                               "v2 所有评测都是关掉之后重跑的", "人工检查", "data/eval/v2_cache（旧结果移到了 scratch）"),
    }
    facts = json.loads((ROOT / "FACTS.json").read_text(encoding="utf-8"))
    facts["v2"] = out
    (ROOT / "FACTS.json").write_text(json.dumps(facts, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({"spend": out["llm_spend"]["value"], "test_hit1": {k: v["hit@1"] for k, v in T.items()},
                      "citation_supported": out["answers"]["citation_supported"]["value"]}, ensure_ascii=False))


if __name__ == "__main__":
    main()
