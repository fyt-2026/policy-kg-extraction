"""失效文件识别：检索到的文件现在还有没有效？

政策问答常见的错：拿一份后来被废止、或者已经出了新版本的文件来回答。图谱里已经有这些信息：
  - 废止：X —废止→ Y（Y 是库内文件，X 是库内或库外文件）           -> Y 状态 = 已废止
  - 同名新版本：库里有题名完全相同、成文晚 1 年以上的另一份文件     -> 旧的那份状态 = 有新版本
    （只对条例、规定、办法、细则、批复、通知、意见这几类；题名里带"修改""废止"的决定、贺电等不算）
  - 修订：X —修订→ Y，且 X 成文晚于 Y                              -> Y 状态 = 被修改过（仍有效，但条文以修改后为准）
在问答里：已废止 / 有新版本的段落排到后面，替代它的文件（库内的）补进来放在原来的位置；被修改过的文件后面紧跟修改它的文件。
每段资料的标题后写上效力说明，提示词要求大模型以现行文件为准、并说明旧文件的情况。
shortcut: 只看库内的边；库外文件（法律等）有没有被修改不知道。废止 / 修订边来自规则抽取（抽样准确率约 94%）。
"""
import re
from collections import defaultdict

import numpy as np

from .text import norm_title

SUPERSEDE_TYPES = {"条例", "规定", "办法", "细则", "批复", "通知", "意见"}
SKIP_TITLE = re.compile(r"修改|废止|贺电|唁电|贺信")


class Validity:
    def __init__(self, kb):
        self.kb = kb
        g = kb.g
        self.repealed_by = defaultdict(list)
        self.amended_by = defaultdict(list)
        for u, v, a in g.edges(data=True):
            if not v.startswith("doc:"):
                continue
            if a["rel"] == "废止" and u != v:
                self.repealed_by[v[4:]].append(u)
            elif a["rel"] == "修订" and u.startswith("doc:") and u != v:
                if g.nodes[u].get("date", "") > g.nodes[v].get("date", ""):
                    self.amended_by[v[4:]].append(u)
        self.newer = {}
        by_title = defaultdict(list)
        for d in kb.docs.values():
            by_title[norm_title(d["title"])].append(d)
        for t, ds in by_title.items():
            if len(ds) < 2 or SKIP_TITLE.search(t):
                continue
            ds = sorted(ds, key=lambda d: d["written_date"])
            latest = ds[-1]
            for d in ds[:-1]:
                if d["doc_type"] in SUPERSEDE_TYPES and int(latest["year"]) - int(d["year"]) >= 1:
                    self.newer[d["doc_id"]] = latest["doc_id"]

    def _ref(self, nid):
        g = self.kb.g
        a = g.nodes[nid]
        return {"id": nid, "doc_id": nid[4:] if nid.startswith("doc:") else None, "title": a.get("label", nid),
                "date": a.get("date", ""), "wenhao": a.get("wenhao", ""), "in_corpus": nid.startswith("doc:")}

    def status(self, did):
        """{"state": valid|repealed|superseded|amended, "by": [...], "text": 给人看的一句话}"""
        if did in self.repealed_by:
            by = [self._ref(n) for n in self.repealed_by[did]]
            by.sort(key=lambda r: (not r["in_corpus"], r["date"]))
            b = by[0]
            return {"state": "repealed", "by": by[:3],
                    "text": f"已被《{b['title']}》{('（' + b['date'] + '）') if b['date'] else ''}宣布废止，不再有效"}
        if did in self.newer:
            b = self._ref("doc:" + self.newer[did])
            return {"state": "superseded", "by": [b], "text": f"库里有同名的更新文件（{b['date']}），应以新文件为准"}
        if did in self.amended_by:
            by = sorted((self._ref(n) for n in self.amended_by[did]), key=lambda r: r["date"], reverse=True)
            b = by[0]
            return {"state": "amended", "by": by[:3],
                    "text": f"后来被《{b['title']}》（{b['date']}）修改过{'等 %d 次' % len(by) if len(by) > 1 else ''}，部分条文以修改后为准"}
        return {"state": "valid", "by": [], "text": ""}

    def best_chunk(self, did, about_title, qv, emb):
        """替代文件里最相关的一段：优先找提到旧文件题名的段落（废止、修改决定往往是一长串清单），否则用向量挑。"""
        kb = self.kb
        idx = kb.doc_chunks.get(did) or []
        if not idx:
            return None
        core = norm_title(about_title)
        core = re.sub(r"^(国务院办公厅|国务院)(关于)?", "", core)[:12]
        if len(core) >= 4:
            hit = [i for i in idx if core in norm_title(kb.chunks[i]["text"])]
            if hit:
                return hit[0]
        m = kb.emb if emb is None else emb
        return idx[int(np.argmax(m[idx] @ qv))] if qv is not None else idx[0]

    def apply(self, ranked, qv, emb, max_added=3):
        """ranked: 重排后的块序号列表。返回 (新的块序号列表, 每块的效力说明 {chunk: status}, 改动记录)。"""
        kb = self.kb
        current, outdated, notes, changes = [], [], {}, []
        present = {kb.chunks[i]["doc_id"] for i in ranked}
        seen = set()  # 同一份旧文件的多段只记一条改动（同一文件常有两段进候选）
        added = 0
        for i in ranked:
            did = kb.chunks[i]["doc_id"]
            st = self.status(did)
            notes[i] = st
            if st["state"] == "valid":
                current.append(i)
                continue
            (outdated if st["state"] in ("repealed", "superseded") else current).append(i)
            if did in seen:
                continue
            seen.add(did)
            rep = next((b for b in st["by"] if b["in_corpus"]), None)
            ch = {"chunk": i, "doc_id": did, "title": kb.docs[did]["title"], "date": kb.docs[did]["written_date"],
                  "state": st["state"], "text": st["text"], "replacement": None,
                  # 现行文件（不论是否这次补进来），给界面显示"旧 -> 新"
                  "current": {k: rep[k] for k in ("doc_id", "title", "date")} if rep else None}
            if rep and rep["doc_id"] not in present and added < max_added:
                j = self.best_chunk(rep["doc_id"], kb.docs[did]["title"], qv, emb)
                if j is not None:
                    current.append(j)
                    present.add(rep["doc_id"])
                    notes[j] = dict(self.status(rep["doc_id"]), added_for=did)
                    ch["replacement"] = {"chunk": j, "doc_id": rep["doc_id"], "title": rep["title"], "date": rep["date"]}
                    added += 1
            changes.append(ch)
        return current + outdated, notes, changes


def source_header_note(st):
    """写进提示词的效力说明。"""
    if not st or st["state"] == "valid":
        return "" if not st or not st.get("added_for") else "【失效文件识别补充：这是替代或修改了另一份资料的文件】"
    return {"repealed": "【已废止】", "superseded": "【已有新版本】", "amended": "【被修改过】"}[st["state"]] + st["text"]
