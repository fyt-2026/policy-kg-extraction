"""核心逻辑的小测试：文号识别、分句、关系类型判定、抽取、BM25、RRF、图谱邻居。运行：.venv\\Scripts\\python -m pytest -q"""
import sys
from pathlib import Path

import networkx as nx
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from kb.extract import Resolver, extract_doc, ref_type  # noqa: E402
from kb.graph import neighborhood  # noqa: E402
from kb.retrieval import BM25, rrf  # noqa: E402
from kb.text import find_wenhao, mask_brackets, norm, split_sentences_quoted  # noqa: E402


def test_find_wenhao_variants():
    got = [w for w, _, _ in find_wenhao("根据《通知》（国发〔2016〕43号）和国办发[2020]6号，以及国务院令第 400 号")]
    assert got == ["国发〔2016〕43号", "国办发〔2020〕6号", "国令第400号"]


def test_find_wenhao_strips_prefix_words():
    got = [w for w, _, _ in find_wenhao("你省八月三日辽政发〔1987〕85号《请示》收悉")]
    assert got == ["辽政发〔1987〕85号"]


def test_norm_keeps_chinese_punct():
    assert norm("２０２６年，国务院：") == "2026年，国务院："


def test_split_keeps_quote_together():
    s = "将《条例》第十条修改为：“应当备案。”二、删去第五条。"
    assert split_sentences_quoted(s) == ["将《条例》第十条修改为：“应当备案。”二、删去第五条。"]


def test_mask_brackets_same_length():
    s = "根据《关于修改和废止的决定》（国发〔2001〕1号）"
    assert len(mask_brackets(s)) == len(s) and "废止" not in mask_brackets(s)


@pytest.mark.parametrize("sent,expect", [
    ("1990年3月2日国务院发布的《盐业管理条例》同时废止。", "废止"),
    ("根据2011年1月8日《国务院关于废止和修改部分行政法规的决定》修订。", "依据"),
    ("一、原则同意《北部湾城市群发展规划》，请认真组织实施。", "批准"),
    ("你省《关于设立新区的请示》收悉。", "答复"),
    ("必须按照《安全生产法》等法律法规要求，做好安全生产。", "引用"),
    ("修改或废止与《行政许可法》相抵触的规定。", "引用"),
])
def test_ref_type(sent, expect):
    i = sent.index("《")
    j = sent.index("》", i) + 1
    assert ref_type(sent, i, j) == expect


def _doc(**kw):
    d = {"doc_id": "1", "title": "国务院关于测试的通知", "wenhao": "国发〔2020〕1号", "wenhao_class": "国发",
         "issuer": "国务院", "topic_l1": "综合政务", "recipients": "", "written_date": "2020-01-01",
         "effective_date": "", "paras": []}
    d.update(kw)
    return d


def test_extract_doc_relations():
    old = _doc(doc_id="9", title="国务院关于旧办法的通知", wenhao="国发〔2001〕5号")
    d = _doc(paras=["各省、自治区、直辖市人民政府：",
                    "加快建设（国家发展改革委牵头，财政部、教育部按职责分工负责）。",
                    "《国务院关于旧办法的通知》（国发〔2001〕5号）同时废止。"])
    rels, _ = extract_doc(d, Resolver([d, old]))
    got = {(r["src"], r["rel"], r["dst"]) for r in rels}
    assert ("org:国务院", "发布", "doc:1") in got
    assert ("doc:1", "牵头", "org:国家发展改革委") in got
    assert ("doc:1", "负责", "org:财政部") in got
    assert ("doc:1", "废止", "doc:9") in got
    assert not any(r["rel"] == "废止" and r["dst"].startswith("ext:") for r in rels)  # 文号和题名合并成一条


def test_alias_not_extracted_as_document():
    d = _doc(paras=["一、原则同意《厦门市城市总体规划（2011—2020年）》（以下简称《总体规划》）。",
                    "三、同意《总体规划》确定的城市规划区范围。"])
    rels, _ = extract_doc(d, Resolver([d]))
    assert not any(r["dst"] == "ext:总体规划" for r in rels)


def test_bm25_and_rrf():
    bm = BM25.build([["婚姻", "登记"], ["盐业", "管理"], ["婚姻", "法"]])
    s = bm.scores(["婚姻", "登记"])
    assert s.argmax() == 0 and s[1] == 0
    f = rrf([["a", "b"], ["b", "c"]])
    assert max(f, key=f.get) == "b"
    w = rrf([["a", "c"], ["b", "d"]], weights=[3, 1])
    assert max(w, key=w.get) == "a"


def test_neighborhood_keeps_types():
    g = nx.MultiDiGraph()
    g.add_node("doc:0", type="doc", label="中心", degree=60)
    for i in range(50):
        g.add_node(f"doc:{i + 1}", type="doc", label=str(i), degree=1)
        g.add_edge(f"doc:{i + 1}", "doc:0", rel="引用")
    g.add_node("org:A", type="org", label="A", degree=1)
    g.add_edge("org:A", "doc:0", rel="发布")
    g.add_node("region:B", type="region", label="B", degree=1)
    g.add_edge("doc:0", "region:B", rel="涉及地区")
    nb = neighborhood(g, "doc:0", limit=20)
    ids = {n["id"] for n in nb["nodes"]}
    assert "org:A" in ids and "region:B" in ids  # 50 份引用文件挤不掉机关和地区
    assert len(ids) <= 22 and nb["truncated"]
