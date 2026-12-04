"""第 9 步：知识图谱全局地图的数据（节点选择 + Louvain 社区 + 社区命名），布局交给 tools/frontend/layout.mjs。

选哪些节点：
  - 库内文件：至少有一条"文件—文件"关系（引用/依据/修订/废止/批准/答复，另一端也是库内文件）的；
  - 库外文件：被上面这些文件引用/依据 >= MIN_EXT 次的法律、规划等（让"大家都引用的法律"成为枢纽）；
  - 机关：牵头/负责/主送/转发 指向这些文件的部委，按连边数取前 TOP_ORG 个。"国务院""国务院办公厅"几乎发布了所有文件，
    连上它们图会缩成一个球，所以不放进地图（文件详情里仍然显示）；
  - 主题：134 个政策主题词里，与这些文件连边数前 TOP_TOPIC 个。
边的权重（布局和社区发现都用）：文件—文件 3，文件—库外文件 2，文件—机关 0.6，文件—主题 0.6。
社区：networkx.community.louvain_communities（无向加权，seed=42，resolution=RES）。
命名：社区里连边最多的两个主题词，用"与"连起来；没有主题词就用文件的主题分类。小于 MIN_COMM 个节点的社区并入"其他"。
输出 data/graph/map_input.json。
"""
import json
from collections import Counter, defaultdict

import networkx as nx

from common import GRAPH, REPORTS, write_json
from kb.graph import load_graph

DOC_REL = ("引用", "依据", "修订", "废止", "批准", "答复")
ORG_REL = ("牵头", "负责", "主送", "转发")
MIN_EXT, TOP_ORG, TOP_TOPIC = 6, 60, 90
RES, MIN_COMM, MAX_COMM = 1.0, 25, 14
SKIP_ORG = {"org:国务院", "org:国务院办公厅"}


def main():
    g = load_graph(GRAPH / "kg.json")
    docs = set()
    for u, v, a in g.edges(data=True):
        if a["rel"] in DOC_REL and u.startswith("doc:") and v.startswith("doc:") and u != v:
            docs.update((u, v))
    ext_c, org_c, top_c = Counter(), Counter(), Counter()
    for u, v, a in g.edges(data=True):
        if u not in docs:
            continue
        if a["rel"] in DOC_REL and v.startswith("ext:"):
            ext_c[v] += 1
        elif a["rel"] in ORG_REL and v.startswith("org:") and v not in SKIP_ORG:
            org_c[v] += 1
        elif a["rel"] == "涉及主题":
            top_c[v] += 1
    keep = set(docs) | {n for n, c in ext_c.items() if c >= MIN_EXT}
    keep |= {n for n, _ in org_c.most_common(TOP_ORG)} | {n for n, _ in top_c.most_common(TOP_TOPIC)}

    weight = {"doc": 3.0, "extdoc": 2.0, "org": 0.6, "topic": 0.6}
    edges = {}
    for u, v, a in g.edges(data=True):
        if u not in keep or v not in keep or u == v:
            continue
        rel = a["rel"]
        if rel not in DOC_REL + ORG_REL + ("涉及主题",):
            continue
        key = (u, v)
        w = weight.get(g.nodes[v]["type"], 0.6) if rel in DOC_REL else 0.6
        if key not in edges or edges[key]["w"] < w:
            edges[key] = {"s": u, "t": v, "rel": rel, "w": w}
    # 去掉没有边的节点（比如只和国务院相连的主题）
    used = {e["s"] for e in edges.values()} | {e["t"] for e in edges.values()}
    keep &= used

    ug = nx.Graph()
    ug.add_nodes_from(keep)
    for e in edges.values():
        if ug.has_edge(e["s"], e["t"]):
            ug[e["s"]][e["t"]]["weight"] += e["w"]
        else:
            ug.add_edge(e["s"], e["t"], weight=e["w"])
    comms = nx.community.louvain_communities(ug, weight="weight", resolution=RES, seed=42)
    comms = sorted(comms, key=len, reverse=True)

    deg = dict(ug.degree())
    named, comm_of = [], {}
    used_names = set()
    for c in comms:
        if len(c) < MIN_COMM or len(named) >= MAX_COMM:
            for n in c:
                comm_of[n] = -1
            continue
        tc = Counter()
        for n in c:
            if n.startswith("topic:"):
                tc[n] = sum(1 for m in ug.neighbors(n) if m in c)
        tops = [g.nodes[n]["label"] for n, _ in tc.most_common(4)]
        if not tops:
            tops = [Counter(g.nodes[n].get("topic", "") for n in c if n.startswith("doc:")).most_common(1)[0][0]]
        hub = max((n for n in c if n.startswith(("doc:", "ext:"))), key=lambda n: deg[n])
        name = "与".join(tops[:2])
        if name in used_names and len(tops) > 2:
            name = "与".join(tops[1:3])
        if name in used_names:  # 两个社区主题相同：用枢纽文件的简称区分
            short = g.nodes[hub]["label"].replace("国务院关于", "").replace("国务院办公厅关于", "")
            name = f"{name}（{short[:14]}）"
        used_names.add(name)
        cid = len(named)
        for n in c:
            comm_of[n] = cid
        ndoc = sum(1 for n in c if n.startswith("doc:"))
        years = sorted(int(g.nodes[n]["year"]) for n in c if n.startswith("doc:") and g.nodes[n].get("year"))
        named.append({"id": cid, "name": name, "topics": tops, "size": len(c), "docs": ndoc,
                      "year_p10": years[len(years) // 10] if years else None,
                      "year_p90": years[len(years) * 9 // 10] if years else None,
                      "hub": hub, "hub_label": g.nodes[hub]["label"]})
    other = sum(1 for v in comm_of.values() if v == -1)

    nodes = []
    for n in keep:
        a = g.nodes[n]
        x = {"id": n, "type": a["type"], "label": a["label"], "c": comm_of[n], "deg": deg[n]}
        if a["type"] == "doc":
            x.update({"year": a.get("year"), "wenhao": a.get("wenhao", ""), "topic": a.get("topic", ""),
                      "doc_type": a.get("doc_type", "")})
        nodes.append(x)
    nodes.sort(key=lambda x: -x["deg"])
    out = {"nodes": nodes, "edges": list(edges.values()), "communities": named, "other_nodes": other,
           "params": {"MIN_EXT": MIN_EXT, "TOP_ORG": TOP_ORG, "TOP_TOPIC": TOP_TOPIC, "resolution": RES,
                      "seed": 42, "MIN_COMM": MIN_COMM},
           "modularity": round(nx.community.modularity(ug, comms, weight="weight"), 4)}
    write_json(GRAPH / "map_input.json", out)
    stats = {"nodes": len(nodes), "edges": len(edges), "by_type": dict(Counter(x["type"] for x in nodes)),
             "edges_by_rel": dict(Counter(e["rel"] for e in edges.values()).most_common()),
             "communities_total": len(comms), "communities_named": len(named), "other_nodes": other,
             "modularity": out["modularity"], "named": [(c["name"], c["size"]) for c in named]}
    write_json(REPORTS / "graphmap_stats.json", stats)
    print(json.dumps(stats, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
