"""规则 + 词典的知识抽取。
v2：在 dev 抽样 165 条上找出 22 条错误后改的版本（见 data/eval/extract_wrong_dev_v1.json）；
v2.1：test 抽样后追加一条只删边的过滤——全文声明过的简称、4 字以内的泛称《规划》《补充请示》不再当成文件。

每条关系都带 evidence（原句），方便抽样核对和在界面上展示"凭什么连这条边"。
关系类型：
  发布   机关 -> 文件      元数据"发文机关"
  主送   文件 -> 机关      正文开头的主送机关段
  转发   文件 -> 机关      标题"国务院办公厅转发 A、B 关于……"中的 A、B（原稿起草部门）
  牵头 / 负责  文件 -> 机关  正文分工括注"（XX 部牵头，YY 部按职责分工负责）"
  引用 / 依据 / 修订 / 废止 / 批准 / 答复   文件 -> 文件
        正文里的《题名》或发文字号；类型看"引用所在子句"里的动词，而不是整句
  涉及地区  文件 -> 地区
  涉及主题  文件 -> 主题词
  属于分类  文件 -> 网站主题分类
"""
import re
from collections import Counter

from .lexicon import ORG_ALIASES, PROVINCES, REGIONS_EXTRA, TOPIC_TERMS
from .text import TITLE_RE, find_wenhao, mask_brackets, norm_title, split_sentences_quoted

ORG_NAMES = sorted((n for n in ORG_ALIASES if n != "国务院"), key=len, reverse=True)
# "国务院各部门 / 国务院有关部门"里的"国务院"不是机关实体，单独加否定前瞻
ORG_RE = re.compile("|".join(map(re.escape, ORG_NAMES)) + r"|国务院(?![各有相所直])")
REGION_ALIASES = {}
for full, al in PROVINCES.items():
    REGION_ALIASES[full] = full
    for a in al:
        REGION_ALIASES[a] = full
for r in REGIONS_EXTRA:
    REGION_ALIASES[r] = {"长江三角洲": "长三角", "珠江三角洲": "珠三角"}.get(r, r)
PROV_GOV_RE = re.compile(r"(" + "|".join(map(re.escape, sorted(PROVINCES, key=len, reverse=True))) + r")人民政府")
CITY_RE = re.compile(r"(" + "|".join(map(re.escape, sorted(PROVINCES, key=len, reverse=True))) +
                     r")([\u4e00-\u9fa5]{2,5}?(?:市|自治州|地区|盟))")
REGION_RE = re.compile("|".join(map(re.escape, sorted(REGION_ALIASES, key=len, reverse=True))))
TOPIC_RE = re.compile("|".join(map(re.escape, sorted(TOPIC_TERMS, key=len, reverse=True))))
DUTY_RE = re.compile(r"[（(]([^（）()]{2,160}?(?:牵头|负责)[^（）()]{0,80})[）)]")
FIRST_LEAD_RE = re.compile(r"(?:列|排在?)第一位(?:者|的部门|的单位)?为牵头")
REPEAL_RE = re.compile(r"废止|停止执行|不再执行|同时失效")
AMEND_CL_RE = re.compile(r"修改为|修订为|作如下修改|作出修改|删去|增加一[条款项]|合并")
BASIS_CL_RE = re.compile(r"^[_\s]*(?:[一二三四五六七八九十]+、|第[一二三四五六七八九十百]+条)?(?:为了?|请|并|要|特|现)?(?:根据|依据|依照|按照|贯彻落实|遵照|为贯彻)")
APPROVE_CL_RE = re.compile(r"(?:原则)?同意|批准")
REF_TAIL = re.compile(r"(法|条例|规定|办法|决定|意见|通知|规划|纲要|方案|细则|批复|计划|措施|公约|协定|章程|目录|清单|标准|规则|指引|请示|报告|函)$")
INPAREN_WENHAO = re.compile(r"\s*[（(]([^（）()]{3,40}?号)[^（）()]{0,20}[）)]")
HIST_START = re.compile(r"^[（(].{0,60}(公布|发布)")
CLAUSE_SEP = "，；：。"


def canon_org(name):
    return ORG_ALIASES.get(name, name)


def orgs_in(text):
    return [canon_org(m.group(0)) for m in ORG_RE.finditer(text)]


def issuers_of(issuer_field):
    return [canon_org(x.strip()) for x in re.split(r"[、，,]", issuer_field or "") if x.strip()]


class Resolver:
    """把正文里的《题名》或文号对到库内文件。"""

    def __init__(self, docs):
        self.by_wenhao = {}
        self.by_title = {}
        for d in docs:
            if d["wenhao"]:
                self.by_wenhao.setdefault(d["wenhao"], d["doc_id"])
            t = norm_title(d["title"])
            self.by_title.setdefault(t, d["doc_id"])
            # "国务院关于印发《X》的通知" 也能被正文里的《X》对上
            m = re.search(r"印发(.+?)的通知$", t)
            if m:
                self.by_title.setdefault(m.group(1), d["doc_id"])

    def title(self, t):
        k = norm_title(t)
        return self.by_title.get(k) or self.by_title.get("国务院关于" + k) or self.by_title.get("国务院办公厅关于" + k)

    def wenhao(self, w):
        return self.by_wenhao.get(w)


def clause_of(masked, start, end):
    """引用所在的子句：向左、向右找到最近的逗号/分号/冒号/句号（括号书名号里的已被遮掉）。"""
    left = max(masked.rfind(c, 0, start) for c in CLAUSE_SEP) + 1
    rights = [masked.find(c, end) for c in CLAUSE_SEP]
    rights = [r for r in rights if r >= 0]
    return left, (min(rights) if rights else len(masked))


def in_quote(s, pos):
    return s.count("“", 0, pos) > s.count("”", 0, pos)


def ref_type(s, start, end, own_title="", is_request=False):
    """s 是整句，[start, end) 是引用（含书名号/文号）在句中的位置。"""
    if in_quote(s, start):
        return "引用"  # 出现在"修改为：“……”"新条文引号里的文件，只是被提到
    m = mask_brackets(s)
    l, r = clause_of(m, start, end)
    before, after, clause = m[l:start], m[end:r], m[l:r]
    if REPEAL_RE.search(clause) and not re.search(r"相抵触|不一致|不符", clause):
        return "废止"
    if AMEND_CL_RE.search(clause) or (re.search(r"修改|修订", own_title) and re.search(r"对$|将$|^[_\s]*$", before)
                                      and re.search(r"修改|修订", m)):
        return "修订"
    rest = m[end:]
    if "收悉" in rest[:80]:
        # "关于《方案》的请示收悉"：被答复的是请示，方案本身是被批准的对象
        if re.search(r"关于[_\s]*(?:报送|印发)?[_\s]*$", m[max(0, start - 8):start]) and not is_request:
            return "批准"
        return "答复"
    if BASIS_CL_RE.search(before):
        return "依据"  # 先判依据："根据……批准的《方案》"是依据方案，不是本文件批准方案
    if APPROVE_CL_RE.search(before):
        return "批准"
    return "引用"


def merge_history(paras):
    """条例开头的沿革括注常被拆成多段（"（1997年…公布" / "根据…修订" / "…修订）"），先拼回一段。"""
    out, buf = [], None
    for i, p in enumerate(paras):
        if buf is not None:
            buf += p
            if p.endswith(("）", ")")) or len(buf) > 600:
                out.append(buf)
                buf = None
            continue
        if i < 20 and HIST_START.match(p) and not p.endswith(("）", ")")):
            buf = p
            continue
        out.append(p)
    if buf:
        out.append(buf)
    return out


def extract_doc(doc, resolver, known_cities=None):
    """返回 (relations, mentions)。relation: dict(src, rel, dst, dst_type, evidence, method)。"""
    did = doc["doc_id"]
    rels = []
    mentions = Counter()

    def add(rel, dst, dst_type, evidence, method, src=None):
        rels.append({"src": src or f"doc:{did}", "rel": rel, "dst": dst, "dst_type": dst_type,
                     "evidence": evidence[:300], "method": method, "doc_id": did})

    # 1) 发布（元数据）
    for o in issuers_of(doc["issuer"]):
        add("发布", f"doc:{did}", "doc", f"发文机关：{doc['issuer']}", "metadata", src=f"org:{o}")
        mentions["org"] += 1
    # 2) 属于分类（元数据）
    if doc["topic_l1"]:
        add("属于分类", f"cat:{doc['topic_l1']}", "category", f"主题分类：{doc['topic_l1']}", "metadata")
    # 3) 主送
    rec = doc.get("recipients", "")
    done_regions = set()
    if rec:
        for o in dict.fromkeys(orgs_in(rec)):
            if o != "国务院":
                add("主送", f"org:{o}", "org", rec, "rule:recipients")
                mentions["org"] += 1
        for m in PROV_GOV_RE.finditer(rec):
            add("主送", f"org:{m.group(1)}人民政府", "org", rec, "rule:recipients")
            if f"region:{m.group(1)}" not in done_regions:
                add("涉及地区", f"region:{m.group(1)}", "region", rec, "rule:recipients")
                done_regions.add(f"region:{m.group(1)}")
                mentions["region"] += 1
    # 4) 转发：标题"国务院办公厅转发A、B关于……"
    m = re.search(r"转发(.+?)关于", doc["title"])
    if m:
        for o in dict.fromkeys(orgs_in(m.group(1))):
            if o == "国务院":
                continue
            add("转发", f"org:{o}", "org", doc["title"], "rule:title")
            mentions["org"] += 1

    paras = merge_history(doc["paras"])
    body = "\n".join(paras)
    sents = [s for p in paras for s in split_sentences_quoted(p)]
    own_title = norm_title(doc["title"])
    # 5) 分工括注；"列第一位者为牵头部门"的写法：第一个机关牵头，其余负责
    seen_duty = set()
    first_lead = bool(FIRST_LEAD_RE.search(body))
    for mm in DUTY_RE.finditer(body):
        inner = mm.group(1)
        orgs = list(dict.fromkeys(orgs_in(inner)))
        if "牵头" in inner and not FIRST_LEAD_RE.search(inner):
            lead_part = inner.split("牵头")[0].split("，")[-1]
            leads = set(orgs_in(lead_part))
        elif first_lead and orgs:
            leads = {orgs[0]}
        else:
            leads = set()
        for o in orgs:
            r = "牵头" if o in leads else "负责"
            if (r, o) in seen_duty:
                continue
            seen_duty.add((r, o))
            add(r, f"org:{o}", "org", "（" + inner + "）", "rule:duty-paren")
            mentions["org"] += 1
    # 6) 文件引用：《题名》（可带紧随的文号） + 单独出现的文号
    seen_ref = set()
    attached = re.search(r"印发(.+?)的通知$", own_title)
    attached = attached.group(1) if attached else None
    # v2.1：全文里声明过的简称（"以下简称《规划》"）在别的句子里出现也不算新文件
    aliases = {norm_title(a) for a in re.findall(r"简称[“\"]?《([^《》]{1,30})》", body)}
    for s in sents:
        hist = bool(HIST_START.match(s)) and bool(re.search(r"修订|修正", s))
        used_spans = []
        for mt in TITLE_RE.finditer(s):
            used_spans.append((mt.start(), mt.end()))  # 书名号里的文号不再单独抽
            t = mt.group(1)
            nt = norm_title(t)
            if not nt or nt == own_title or nt == attached:
                continue  # "印发《X》的通知"里的 X 就是本文件的附件
            if re.search(r"简称[“\"]?$", s[max(0, mt.start() - 4):mt.start()]) or nt in aliases:
                continue  # "（以下简称《规划》）"是别名，不是另一份文件
            if len(nt) <= 4 and not resolver.title(t) and not re.search(r"(法|法典|条例)$", nt):
                continue  # 《规划》《方案》《补充请示》这类泛称指代不明
            wm = INPAREN_WENHAO.match(s, mt.end())
            w, end = None, mt.end()
            if wm:
                fw = find_wenhao(wm.group(1))
                if fw:
                    w = fw[0][0]
                    used_spans.append((wm.start(), wm.end()))
                    end = wm.end()
            dst = resolver.title(t) or (resolver.wenhao(w) if w else None)
            if dst == did:
                continue
            if dst:
                key = ("doc", dst)
                dnode, dtype, meth = f"doc:{dst}", "doc", "rule:title-ref->corpus"
            elif REF_TAIL.search(t):
                key = ("ext", nt)
                dnode, dtype, meth = f"ext:{t}", "extdoc", "rule:title-ref->external"
            else:
                continue
            if key in seen_ref:
                continue
            seen_ref.add(key)
            if w:
                seen_ref.add(("doc", resolver.wenhao(w)) if resolver.wenhao(w) else ("extw", w))
            if hist and "决定" in t:
                # 沿革括注"根据《国务院关于修改……的决定》修订"：方向是 决定 -修订-> 本文件
                add("修订", f"doc:{did}", "doc", s, meth.replace("title-ref", "history"), src=dnode)
            else:
                add(ref_type(s, mt.start(), end, own_title, is_request=bool(re.search(r"请示|报告|函$", t))),
                    dnode, dtype, s, meth)
            mentions["docref"] += 1
        for w, a, b in find_wenhao(s):
            if w == doc["wenhao"] or any(x <= a < y for x, y in used_spans):
                continue
            dst = resolver.wenhao(w)
            if dst == did:
                continue
            key = ("doc", dst) if dst else ("extw", w)
            if key in seen_ref:
                continue
            seen_ref.add(key)
            # 沿革括注里的"国务院令第 N 号公布"是本条例的旧版本：本文件 -修订-> 旧版本
            rt = "修订" if hist and w.startswith("国令") else ref_type(s, a, b, own_title, is_request=True)
            if dst:
                add(rt, f"doc:{dst}", "doc", s, "rule:wenhao-ref->corpus")
            else:
                add(rt, f"ext:{w}", "extdoc", s, "rule:wenhao-ref->external")
            mentions["docref"] += 1
    # 7) 地区：标题出现，或正文出现 >=3 次
    title_regions = {REGION_ALIASES[m.group(0)] for m in REGION_RE.finditer(doc["title"])}
    cnt = Counter(REGION_ALIASES[m.group(0)] for m in REGION_RE.finditer(body))
    for r in sorted(title_regions | {k for k, v in cnt.items() if v >= 3}):
        node = f"region:{r}"
        if node in done_regions:
            continue
        done_regions.add(node)
        ev = doc["title"] if r in title_regions else next((s for s in sents if r in s or any(
            a in s for a, f in REGION_ALIASES.items() if f == r)), "")
        add("涉及地区", node, "region", ev, "dict:region(title|body>=3)")
        mentions["region"] += 1
    if known_cities:
        for mm in CITY_RE.finditer(doc["title"] + "\n" + (rec or "")):
            city = mm.group(2)
            if city in known_cities and f"region:{city}" not in done_regions:
                add("涉及地区", f"region:{city}", "region", doc["title"], "rule:province+city")
                done_regions.add(f"region:{city}")
                mentions["region"] += 1
    # 8) 主题词：标题出现，或正文出现 >=3 次；先遮掉机关名（"交通运输部"不算"交通运输"主题）
    body_no_org = ORG_RE.sub(lambda x: "□" * len(x.group(0)), body)
    title_no_org = ORG_RE.sub(lambda x: "□" * len(x.group(0)), doc["title"])
    tcnt = Counter(m.group(0) for m in TOPIC_RE.finditer(body_no_org))
    t_title = {m.group(0) for m in TOPIC_RE.finditer(title_no_org)}
    for t in sorted(t_title | {k for k, v in tcnt.items() if v >= 3}):
        ev = doc["title"] if t in t_title else next((s for s in sents if t in ORG_RE.sub("□", s)), "")
        add("涉及主题", f"topic:{t}", "topic", ev, "dict:topic(title|body>=3)")
        mentions["topic"] += 1
    # 9) 日期：成文、施行（作为文件属性；这里只计数）
    mentions["date"] += sum(1 for v in (doc["written_date"], doc.get("effective_date", "")) if v)
    return rels, mentions


def harvest_cities(docs, min_count=2):
    """从全库"XX省YY市"写法里收集地级市名，出现 >=min_count 次才收（压掉偶然组合）。"""
    c = Counter()
    parent = {}
    for d in docs:
        for mm in CITY_RE.finditer(d["title"] + "\n" + "\n".join(d["paras"][:30])):
            city = mm.group(2)
            if re.search(r"[省和及与、的等在]", city[:-1]):
                continue
            c[city] += 1
            parent.setdefault(city, mm.group(1))
    return {k: parent[k] for k, v in c.items() if v >= min_count}
