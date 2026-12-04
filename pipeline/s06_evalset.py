"""第 6 步：构建评测集 data/eval/evalset.json。

三个子集，构建方式不同，偏向也不同，评测时分开报：
  manual   手写自然语言问题。做法：从正文 >800 字的文件里随机抽 48 篇（seed=2026），读标题和含数字的段落，
           用自己的话改写成问题（尽量不照抄标题），每篇一题，金标准 = 出处文件。
           与图谱无关，是最公平的子集。
  wenhao   发文字号查询。从有规范文号的文件里随机抽 20 篇（seed=7），问"<文号>讲的是什么"。
           金标准 = 该文号对应的文件。考的是实体链接，BM25 只能把文号拆成"国发/2016/43"去碰运气。
  relation 关系问题。从抽取出的"废止"和"依据"边里随机抽（seed=7）：
           "哪份文件废止了《X》？"（金标准 = 发出废止的文件）、"哪些文件以《X》为依据？"（金标准 = 所有依据边的源文件）。
           金标准来自抽取结果本身，对图谱检索有利（抽取 test 抽样精度约 94%，错边也会进金标准），只用来说明图谱能做什么。
同一题名的重复发布（网站上同一文件不同 id）都算命中。
"""
import json
import random
import re
from collections import defaultdict

from common import EVAL, GRAPH, PROC, read_jsonl, write_json
from kb.text import norm_title


def main():
    docs = {d["doc_id"]: d for d in read_jsonl(PROC / "docs.jsonl")}
    by_title = defaultdict(list)
    for d in docs.values():
        by_title[norm_title(d["title"])].append(d["doc_id"])

    def expand(ids):
        out = []
        for i in ids:
            for j in by_title[norm_title(docs[i]["title"])]:
                if j not in out:
                    out.append(j)
        return out

    items = []
    manual = json.loads((EVAL / "questions_manual.json").read_text(encoding="utf-8"))
    for k, m in enumerate(manual):
        missing = [g for g in m["gold"] if g not in docs]
        assert not missing, f"manual q{k} gold not in corpus: {missing}"
        items.append({"id": f"M{k:02d}", "subset": "manual", "q": m["q"], "gold": expand(m["gold"]), "hint": m["hint"]})

    rnd = random.Random(7)
    wh_count = defaultdict(int)
    for d in docs.values():
        wh_count[d["wenhao"]] += 1
    cand = sorted(d["doc_id"] for d in docs.values()
                  if re.match(r"^国(办)?(发|函)〔\d{4}〕\d+号$", d["wenhao"]) and wh_count[d["wenhao"]] == 1)
    for k, did in enumerate(rnd.sample(cand, 20)):
        items.append({"id": f"W{k:02d}", "subset": "wenhao", "q": f"{docs[did]['wenhao']}讲的是什么？",
                      "gold": expand([did]), "hint": ""})

    rels = read_jsonl(GRAPH / "relations.jsonl")
    title_of = lambda n: docs[n[4:]]["title"] if n.startswith("doc:") else n[4:]
    repeal = [r for r in rels if r["rel"] == "废止" and r["src"].startswith("doc:")
              and not re.search(r"号$", r["dst"])]  # 只要有题名的被废止对象，问题里才写得出《X》
    repeal = sorted(repeal, key=lambda r: (r["src"], r["dst"]))
    seen = set()
    k = 0
    for r in rnd.sample(repeal, len(repeal)):
        t = title_of(r["dst"])
        if t in seen or len(t) > 40:
            continue
        seen.add(t)
        items.append({"id": f"R{k:02d}", "subset": "relation", "q": f"哪份文件废止了《{t}》？",
                      "gold": expand([r["src"][4:]]), "hint": ""})
        k += 1
        if k == 10:
            break
    basis = defaultdict(set)
    for r in rels:
        if r["rel"] == "依据" and r["dst"].startswith("doc:"):
            basis[r["dst"]].add(r["src"][4:])
    keys = sorted(n for n, s in basis.items() if len(s) >= 2 and len(title_of(n)) <= 40)
    for j, n in enumerate(rnd.sample(keys, 10)):
        items.append({"id": f"B{j:02d}", "subset": "relation", "q": f"哪些文件是依据《{title_of(n)}》制定的？",
                      "gold": expand(sorted(basis[n])), "hint": ""})
    write_json(EVAL / "evalset.json", items)
    by = defaultdict(int)
    for it in items:
        by[it["subset"]] += 1
    print(len(items), dict(by))


if __name__ == "__main__":
    main()
