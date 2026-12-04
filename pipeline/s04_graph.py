"""第 4 步：建图并统计。输出 data/graph/kg.json 与 reports/graph_stats.json。"""
import json
import time

from common import GRAPH, PROC, REPORTS, read_json, read_jsonl, write_json
from kb.graph import build_graph, graph_stats, save_graph


def main():
    t0 = time.time()
    docs = read_jsonl(PROC / "docs.jsonl")
    rels = read_jsonl(GRAPH / "relations.jsonl")
    cities = read_json(GRAPH / "cities.json")
    g = build_graph(docs, rels, cities)
    save_graph(g, GRAPH / "kg.json")
    st = graph_stats(g)
    # 被引最多的库内文件（入边中的 引用/依据/修订/废止）
    cited = sorted(((sum(1 for _, _, a in g.in_edges(n, data=True) if a["rel"] in ("引用", "依据")), n)
                    for n, a in g.nodes(data=True) if a["type"] == "doc"), reverse=True)[:10]
    st["most_cited_docs"] = [{"id": n, "title": g.nodes[n]["label"], "in_refs": c} for c, n in cited]
    st["seconds"] = round(time.time() - t0, 1)
    write_json(REPORTS / "graph_stats.json", st)
    print(json.dumps(st, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
