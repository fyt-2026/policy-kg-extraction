"""图谱：用 networkx.MultiDiGraph 存，落盘为 JSON（nodes / edges 两张表），启动时载入内存。"""
import json
from collections import Counter
from pathlib import Path

import networkx as nx

NODE_TYPES = {"doc": "文件", "org": "机关", "region": "地区", "topic": "主题", "category": "分类", "extdoc": "库外文件"}


PREFIX_TYPE = {"ext": "extdoc", "cat": "category"}


def node_type(nid):
    p = nid.split(":", 1)[0]
    return PREFIX_TYPE.get(p, p)


def build_graph(docs, relations, cities):
    g = nx.MultiDiGraph()
    for d in docs:
        g.add_node(f"doc:{d['doc_id']}", type="doc", label=d["title"], wenhao=d["wenhao"], date=d["written_date"],
                   year=d["year"], doc_type=d["doc_type"], issuer=d["issuer"], topic=d["topic_l1"],
                   effective=d.get("effective_date", ""), url=d["url"])
    for r in relations:
        for nid in (r["src"], r["dst"]):
            if nid not in g:
                t = node_type(nid)
                g.add_node(nid, type=t, label=nid.split(":", 1)[1])
        g.add_edge(r["src"], r["dst"], rel=r["rel"], evidence=r["evidence"], method=r["method"])
    # 地区层级：市 -> 省（隶属）
    for city, prov in cities.items():
        c, p = f"region:{city}", f"region:{prov}"
        if c in g:
            if p not in g:
                g.add_node(p, type="region", label=prov)
            g.add_edge(c, p, rel="隶属", evidence=f"{prov}{city}", method="rule:province+city")
    for n, a in g.nodes(data=True):
        a["degree"] = g.degree(n)
    return g


def save_graph(g, path):
    nodes = [{"id": n, **a} for n, a in g.nodes(data=True)]
    edges = [{"s": u, "t": v, **a} for u, v, a in g.edges(data=True)]
    Path(path).write_text(json.dumps({"nodes": nodes, "edges": edges}, ensure_ascii=False), encoding="utf-8")


def load_graph(path):
    d = json.loads(Path(path).read_text(encoding="utf-8"))
    g = nx.MultiDiGraph()
    for n in d["nodes"]:
        nid = n.pop("id")
        g.add_node(nid, **n)
    for e in d["edges"]:
        s, t = e.pop("s"), e.pop("t")
        g.add_edge(s, t, **e)
    return g


def graph_stats(g):
    return {
        "nodes": g.number_of_nodes(), "edges": g.number_of_edges(),
        "nodes_by_type": dict(Counter(a["type"] for _, a in g.nodes(data=True)).most_common()),
        "edges_by_rel": dict(Counter(a["rel"] for _, _, a in g.edges(data=True)).most_common()),
        "weakly_connected_components": nx.number_weakly_connected_components(g),
        "largest_component_nodes": len(max(nx.weakly_connected_components(g), key=len)),
    }


REL_PRIORITY = {"废止": 0, "修订": 1, "批准": 2, "依据": 3, "答复": 4, "引用": 5, "转发": 6, "牵头": 7, "主送": 8,
                "发布": 9, "负责": 10, "涉及地区": 11, "涉及主题": 12, "隶属": 13, "属于分类": 14}
TYPE_QUOTA = {"doc": 0.40, "extdoc": 0.18, "org": 0.18, "region": 0.10, "topic": 0.12, "category": 0.02}


def neighborhood(g, nid, types=None, limit=60):
    """一跳邻居（出边+入边）。按类型分配名额（避免几百份引用文件把机关、地区挤掉），
    类型内先看关系的"信息量"（废止 > 修订 > 依据 > 引用 > … > 涉及主题），再看度数；
    另外补上被选中节点之间的文件-文件边，让图里能看到文件互相引用。"""
    if nid not in g:
        return {"nodes": [], "edges": []}
    cand = {}
    for u, v, a in list(g.out_edges(nid, data=True)) + list(g.in_edges(nid, data=True)):
        other = v if u == nid else u
        if other == nid or (types and g.nodes[other]["type"] not in types):
            continue
        cand.setdefault(other, []).append((u, v, a))
    by_type = {}
    for other, es in cand.items():
        pr = min(REL_PRIORITY.get(a["rel"], 20) for _, _, a in es)
        by_type.setdefault(g.nodes[other]["type"], []).append((pr, -g.nodes[other].get("degree", 0), other))
    keep = [nid]
    spare = 0
    for t, q in TYPE_QUOTA.items():
        lst = sorted(by_type.get(t, []))
        n = max(1, round(limit * q))
        keep += [x[2] for x in lst[:n]]
        spare += max(0, n - len(lst))
    rest = sorted((x for t in by_type for x in sorted(by_type[t])[max(1, round(limit * TYPE_QUOTA.get(t, 0))):]))
    keep += [x[2] for x in rest[:spare]]  # 某类不够数，名额让给其他类
    ks = set(keep)
    edges, seen = [], set()

    def add_edge(u, v, a):
        key = (u, v, a["rel"])
        if key not in seen:
            seen.add(key)
            edges.append({"source": u, "target": v, "rel": a["rel"], "evidence": a.get("evidence", "")})

    for other in keep[1:]:
        for u, v, a in cand[other]:
            add_edge(u, v, a)
    docs = [n for n in keep if g.nodes[n]["type"] in ("doc", "extdoc")]
    for n in docs:
        for _, v, a in g.out_edges(n, data=True):
            if v in ks and a["rel"] in ("废止", "修订", "依据", "引用", "批准", "答复"):
                add_edge(n, v, a)
    nodes = [node_view(g, n) for n in keep]
    return {"nodes": nodes, "edges": edges, "truncated": len(cand) > len(keep) - 1, "total_neighbors": len(cand)}


def node_view(g, n):
    a = g.nodes[n]
    out = {"id": n, "type": a["type"], "label": a.get("label", n), "degree": a.get("degree", 0)}
    for k in ("wenhao", "date", "doc_type", "issuer", "topic", "effective", "url", "year"):
        if k in a:
            out[k] = a[k]
    return out
