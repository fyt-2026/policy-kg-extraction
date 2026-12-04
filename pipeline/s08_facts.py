"""第 8 步：把各步骤报告里的数字汇总成 FACTS.json，每个数字写明怎么算、出自哪个文件。
简历和讲解只引用这里的数字。"""
import time

from common import RAW, REPORTS, ROOT, read_json, write_json


def f(value, how, src, unit=""):
    return {"value": value, "unit": unit, "how": how, "source": src}


def main():
    crawl = read_json(RAW / "crawl_log.json")
    cl = read_json(REPORTS / "clean_stats.json")
    ex = read_json(REPORTS / "extract_stats.json")
    pr = read_json(REPORTS / "extract_precision.json")
    gs = read_json(REPORTS / "graph_stats.json")
    ix = read_json(REPORTS / "index_stats.json")
    ev = read_json(REPORTS / "eval_results.json")
    t2 = pr["test_v2"]
    M = ev["modes"]
    facts = {
        "corpus": {
            "source": "中国政府网 国务院政策文件库「国务院文件」栏目 https://www.gov.cn/zhengce/zhengceku/ （列表接口 sousuo.www.gov.cn/search-gov/data，type=gwyzcwjk）",
            "license": "《中华人民共和国著作权法》第五条：法律、法规，国家机关的决议、决定、命令和其他具有立法、行政、司法性质的文件及其官方正式译文，不适用本法（不受著作权保护）。robots.txt 未禁止 /zhengce/。",
            "crawled_at": crawl["finished_at"],
            "list_rows": f(crawl["list_rows"], "列表接口分页（每页 50）去重后的条数", "data/raw/crawl_log.json", "条"),
            "pages_downloaded": f(crawl["detail_status"].get("ok", 0), "详情页 HTTP 200 并保存为 gzip 的数量", "data/raw/crawl_log.json", "页"),
            "crawl_seconds": f(crawl["seconds"], "4 线程、全局请求间隔 >=0.3s 的总耗时", "data/raw/crawl_log.json", "秒"),
            "dropped_image_only": f(cl["drop_image_only_or_empty"], "正文 <30 字（多为只有扫描图片的 1980 年代文件，未做 OCR）", "reports/clean_stats.json", "份"),
            "dropped_near_dup": f(cl["dup_near"], "SimHash(字 3-gram, 前 3000 字) 海明距离 <=3 且题名相同", "reports/clean_stats.json", "份"),
            "dropped_exact_dup": f(cl.get("dup_exact", 0), "规范化正文 md5 相同", "reports/clean_stats.json", "份"),
            "docs": f(cl["kept_docs"], "清洗去重后入库的文件数", "reports/clean_stats.json", "份"),
            "year_range": f(f"{cl['year_min']}-{cl['year_max']}", "成文日期年份范围", "reports/clean_stats.json"),
            "chunks": f(cl["chunks"], "按段落聚合、每块 <=360 字（超长段按句切），块间不重叠", "reports/clean_stats.json", "块"),
            "chunk_len_p50": f(cl["chunk_len_p50"], "块长度中位数", "reports/clean_stats.json", "字"),
            "total_chars": f(cl["total_chars"], "入库文件正文总字数", "reports/clean_stats.json", "字"),
            "header_lines_removed": f(cl["header_lines_removed"], "正文开头重复的标题/文号/令号行", "reports/clean_stats.json", "行"),
        },
        "extraction": {
            "relations": f(ex["relations"], "规则+词典抽出的全部关系（含元数据直接得到的发布/属于分类）", "reports/extract_stats.json", "条"),
            "by_relation": f(ex["by_relation"], "各关系条数", "reports/extract_stats.json"),
            "doc_relations": f(ex["doc_relations"], "文件-文件关系（引用/依据/修订/废止/批准/答复）合计", "reports/extract_stats.json", "条"),
            "doc_to_doc_in_corpus": f(ex["doc_to_doc_in_corpus"], "其中两端都是库内文件的", "reports/extract_stats.json", "条"),
            "doc_to_external": f(ex["doc_to_external"], "指向库外文件（法律、部门文件、请示等）的关系", "reports/extract_stats.json", "条"),
            "precision_test_v2": f(t2["sample_precision"], f"test 抽样：12 类规则关系各随机 15 条（seed=11），逐条读原句人工判对错，{t2['correct']}/{t2['n']}", "reports/extract_precision.json"),
            "precision_test_v2_weighted": f(t2["weighted_precision"], "按全库各关系条数加权的估计", "reports/extract_precision.json"),
            "precision_dev_v1": f(pr.get("dev_v1", {}).get("sample_precision"), f"改规则前的 dev 抽样（seed=7），{pr.get('dev_v1', {}).get('correct')}/{pr.get('dev_v1', {}).get('n')}，用来找错误", "reports/extract_precision.json"),
            "precision_v2_1_same_sample": f(pr.get("test_v2_1_same_sample", {}).get("precision"), "v2.1 在同一 test 样本上（看过 test 后加的过滤，偏乐观，仅供参考）", "reports/extract_precision.json"),
            "annotator": "开发者本人逐条核对，没有第二人复核；面试前建议本人再抽查一遍",
        },
        "graph": {
            "nodes": f(gs["nodes"], "networkx.MultiDiGraph 节点数", "reports/graph_stats.json", "个"),
            "edges": f(gs["edges"], "边数（含 隶属：地级市->省）", "reports/graph_stats.json", "条"),
            "nodes_by_type": f(gs["nodes_by_type"], "按类型", "reports/graph_stats.json"),
            "largest_component_nodes": f(gs["largest_component_nodes"], "最大弱连通分量的节点数", "reports/graph_stats.json", "个"),
        },
        "index": {
            "embed_model": ix["embed_model"], "embed_dim": ix["embed_dim"],
            "embed_seconds": f(ix["embed_s"], "CPU 上为全部块编码向量的耗时（batch=64）", "reports/index_stats.json", "秒"),
            "embed_chunks_per_s": f(ix.get("embed_chunks_per_s"), "编码速度", "reports/index_stats.json", "块/秒"),
            "bm25_vocab": f(ix["vocab"], "jieba 搜索模式分词 + 领域词典后的词表大小", "reports/index_stats.json", "词"),
        },
        "retrieval_eval": {
            "n_questions": f(ev["n_questions"], "手写 48 + 文号 20 + 关系 20；构建方式见 pipeline/s06_evalset.py", "data/eval/evalset.json", "题"),
            "metric_def": "文件级：前 k 名里出现任一金标准文件即命中；MRR@10 为首个金标准名次倒数的平均；同题名重复发布都算金标准",
            "modes": {m: {k: v for k, v in M[m].items() if k != "n"} for m in M},
            "subsets": {s: {m: {k: v for k, v in r.items() if k in ("hit@1", "hit@5", "mrr@10", "n")} for m, r in ev["subsets"][s].items()}
                        for s in ev["subsets"]},
            "latency_ms": f(ev["latency_ms"], "kb.search() 墙钟时间，每题每模式 1 次，预热后，numpy.percentile 取 P50/P95；CPU 单进程", "reports/eval_results.json", "ms"),
            "answer_hint_rate": f(ev["answer_hint"]["rate"], f"写了 hint 的 {ev['answer_hint']['n']} 道手写题中，抽取的 3 句答案含 hint 的比例（{ev['answer_hint']['contains_hint']}/{ev['answer_hint']['n']}）", "reports/eval_results.json"),
            "answer_latency_ms": f({"p50": ev["answer_hint"]["latency_ms_p50"], "p95": ev["answer_hint"]["latency_ms_p95"]}, "检索 + 候选句再编码 + 选句的总耗时", "reports/eval_results.json", "ms"),
            "caveats": [
                "关系题的金标准来自抽取结果本身，对图谱有利；手写题与图谱无关，最公平。",
                "图谱一路的 RRF 权重（3 / 1 / 0.5）和“文号/《题名》精确命中置顶”都是看过等权版结果后按规则加的，没做网格搜索；"
                "等权、不置顶的版本一并保留在 modes.hybrid_graph_eq，可以对照。",
                "手写题由开发者阅读原文后改写，难免带有原文用词，BM25 因此表现较好。",
            ],
            "env": ev["env"], "generated_at": ev["generated_at"],
        },
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    write_json(ROOT / "FACTS.json", facts)
    print("FACTS.json written")
    hg, best = M["hybrid_graph"], max(("bm25", "vector", "graph"), key=lambda m: M[m]["hit@1"])
    print(f"docs={cl['kept_docs']} nodes={gs['nodes']} edges={gs['edges']} precision={t2['sample_precision']} "
          f"hit@1 hybrid_graph={hg['hit@1']} best_single({best})={M[best]['hit@1']} p95={ev['latency_ms']['hybrid_graph']['p95']}")


if __name__ == "__main__":
    main()
