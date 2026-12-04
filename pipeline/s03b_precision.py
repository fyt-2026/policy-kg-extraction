"""第 3b 步：汇总人工核对的抽取准确率 -> reports/extract_precision.json。

  sample_precision   抽样里判对的比例（每类 15 条，各类等权）
  weighted_precision 按全库各关系条数加权：sum_r P(r) * N(r) / sum_r N(r)，r 只含抽样覆盖的规则抽取关系
元数据直接来的"发布""属于分类"不抽样（来自网站著录项，不是本项目抽出来的）。
"""
from collections import Counter, defaultdict

from common import EVAL, GRAPH, REPORTS, read_jsonl, write_json


def summarize(path, counts):
    rows = read_jsonl(path)
    assert all(r["label"] in (0, 1) for r in rows), f"{path.name} 还有没标注的样本"
    by = defaultdict(list)
    for r in rows:
        by[r["rel"]].append(r["label"])
    per = {k: {"n": len(v), "correct": sum(v), "precision": round(sum(v) / len(v), 3)} for k, v in by.items()}
    tot = sum(counts[k] for k in per)
    weighted = sum(per[k]["precision"] * counts[k] for k in per) / tot
    return {"n": len(rows), "correct": sum(r["label"] for r in rows),
            "sample_precision": round(sum(r["label"] for r in rows) / len(rows), 3),
            "weighted_precision": round(weighted, 3), "per_relation": per,
            "errors": [{"rel": r["rel"], "dst": r["dst"], "note": r["note"], "evidence": r["evidence"][:120]}
                       for r in rows if r["label"] == 0]}


def main():
    rels = read_jsonl(GRAPH / "relations.jsonl")
    counts = Counter(r["rel"] for r in rels)
    out = {"method": "分层随机抽样（每类关系最多 15 条），逐条阅读原句判断关系类型和头尾实体是否都对；"
                     "dev 样本（seed=7，规则 v1）用于找错改规则，test 样本（seed=11，规则 v2）用于报告。",
           "test_v2": summarize(EVAL / "extract_sample.jsonl", counts)}
    # v2.1 只删边：看同一批 test 样本里还有哪些边留在当前输出里。看过 test 再改，所以这个数偏乐观
    keys = {(r["src"], r["rel"], r["dst"], r["doc_id"]) for r in rels}
    rows = read_jsonl(EVAL / "extract_sample.jsonl")
    kept = [r for r in rows if (r["src"], r["rel"], r["dst"], r["doc_id"]) in keys]
    out["test_v2_1_same_sample"] = {
        "note": "v2.1 规则在同一 test 样本上的结果（只统计 v2.1 仍然抽出的样本）；规则是看过 test 错例后加的，数字偏乐观",
        "kept": len(kept), "dropped": len(rows) - len(kept),
        "correct": sum(r["label"] for r in kept),
        "precision": round(sum(r["label"] for r in kept) / max(1, len(kept)), 3),
        "dropped_were_wrong": sum(1 for r in rows if r not in kept and r["label"] == 0),
    }
    dev = EVAL / "extract_sample_dev_v1.jsonl"
    if dev.exists():
        d = summarize(dev, counts)
        d.pop("weighted_precision")  # v1 的关系条数已不存在，不做加权
        out["dev_v1"] = d
    write_json(REPORTS / "extract_precision.json", out)
    t = out["test_v2"]
    print(f"test v2: {t['correct']}/{t['n']} = {t['sample_precision']}, weighted {t['weighted_precision']}")


if __name__ == "__main__":
    main()
