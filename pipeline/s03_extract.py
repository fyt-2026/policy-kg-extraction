"""第 3 步：知识抽取（规则 + 词典），并抽出一份分层样本供人工核对。

输出：
  data/graph/relations.jsonl         全部关系（带原句 evidence 与抽取方法）
  data/graph/cities.json             从全库收集到的地级市名 -> 所属省
  data/eval/extract_sample.jsonl     分层随机 test 样本（每类最多 15 条，seed=11），人工核对后写 label
  （data/eval/extract_sample_dev_v1.jsonl 是改规则前的 dev 样本，seed=7，保留作对照）
  reports/extract_stats.json
"""
import json
import random
import time
from collections import Counter, defaultdict

from common import EVAL, GRAPH, PROC, REPORTS, ensure_dirs, read_jsonl, write_json, write_jsonl
from kb.extract import Resolver, extract_doc, harvest_cities

SAMPLE_PER_REL = 15
SAMPLE_RELS = ["主送", "转发", "牵头", "负责", "引用", "依据", "修订", "废止", "批准", "答复", "涉及地区", "涉及主题"]
# dev 样本（seed=7，规则 v1）用来找错误、改规则；改完后用新种子抽 test 样本报告最终准确率
SAMPLE_SEED = 11


def main():
    ensure_dirs()
    t0 = time.time()
    docs = read_jsonl(PROC / "docs.jsonl")
    res = Resolver(docs)
    cities = harvest_cities(docs)
    write_json(GRAPH / "cities.json", cities)
    rels, mentions = [], Counter()
    for d in docs:
        r, m = extract_doc(d, res, cities)
        rels.extend(r)
        mentions.update(m)
    write_jsonl(GRAPH / "relations.jsonl", rels)
    by_rel = Counter(r["rel"] for r in rels)
    by_method = Counter(r["method"] for r in rels)
    doc_rels = [r for r in rels if r["rel"] in ("引用", "依据", "修订", "废止", "批准", "答复")]
    in_corpus = sum(1 for r in doc_rels if r["src"].startswith("doc:") and r["dst"].startswith("doc:"))
    stats = {
        "docs": len(docs), "relations": len(rels), "by_relation": dict(by_rel.most_common()),
        "by_method": dict(by_method.most_common()), "entity_mentions": dict(mentions),
        "doc_to_doc_in_corpus": in_corpus,
        "doc_relations": len(doc_rels),
        "doc_to_external": sum(1 for r in doc_rels if r["dst"].startswith("ext:") or r["src"].startswith("ext:")),
        "cities_harvested": len(cities), "seconds": round(time.time() - t0, 1),
    }
    write_json(REPORTS / "extract_stats.json", stats)

    # 分层抽样：固定随机种子，已有人工标注的样本文件不覆盖
    sample_path = EVAL / "extract_sample.jsonl"
    if not sample_path.exists():
        rnd = random.Random(SAMPLE_SEED)
        groups = defaultdict(list)
        for r in rels:
            if r["rel"] in SAMPLE_RELS:
                groups[r["rel"]].append(r)
        title = {d["doc_id"]: d["title"] for d in docs}
        sample = []
        for k in SAMPLE_RELS:
            for r in rnd.sample(groups[k], min(SAMPLE_PER_REL, len(groups[k]))):
                sample.append({**r, "doc_title": title[r["doc_id"]],
                               "dst_title": title.get(r["dst"][4:], "") if r["dst_type"] == "doc" else "",
                               "label": None, "note": ""})
        write_jsonl(sample_path, sample)
        print("wrote sample", len(sample))
    print(json.dumps(stats, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
