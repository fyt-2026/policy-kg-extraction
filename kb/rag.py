"""问答流水线里和大模型有关的纯逻辑：提示词、输出校验、引用解析、引用核对。不发网络请求，方便单测。"""
import json
import re

from .text import find_wenhao, norm

INTENTS = ("问内容", "问文号", "问关系", "问日期或数字", "其他")
RELATIONS = ("废止", "修订", "依据", "引用", "批准", "答复")
ENTITY_TYPES = ("文件", "机关", "地区", "主题", "其他")

UNDERSTAND_SYSTEM = """你是政策文件检索系统的"问题理解"模块。用户会问关于国务院文件的问题。
只输出一个 JSON 对象（不是数组），必须包含下面全部 6 个字段，不要任何解释：
- intent：从 "问内容"、"问文号"、"问关系"、"问日期或数字"、"其他" 里选一个
- entities：问题原文里出现的文件名、机关、地区、政策主题，形如 [{"text": "...", "type": "文件|机关|地区|主题|其他"}]，没有就 []
- wenhao：问题里出现的发文字号（如 国发〔2016〕43号），没有就 []
- relation：只有问文件之间关系时填 "废止"、"修订"、"依据"、"引用"、"批准"、"答复" 之一，否则填 null
- rewrite：改写成适合全文检索的一句话：补全简称、去掉口语，保留文号和书名号
- explain：用一句大白话说明用户想找什么，不超过 40 字
示例：问题"盐业条例啥时候被废了"，输出
{"intent": "问关系", "entities": [{"text": "盐业条例", "type": "文件"}], "wenhao": [], "relation": "废止",
 "rewrite": "废止《盐业管理条例》的文件", "explain": "想知道哪份文件、在什么时候废止了盐业管理条例"}
实体只能来自问题原文，不要编造。"""

ANSWER_SYSTEM = """你是政策法规数据库的问答模块，读者是政策研究、法务和公文起草人员，熟悉文号、效力级别等概念。
规则：
1. 只依据下面的【资料】回答，不补充资料以外的知识。
2. 每句末尾用 [编号] 标出处，如"……实行登记制度[2]。"；依据多条资料写 [1][3]。
3. 正文 2 至 3 句：先给结论，再写依据和适用条件（主体、时间、情形），讲清因果关系。
4. 用规范的政策法规用语。不解释常见术语，不加括号注释，不用比喻、反问和修辞，不用"重要""显著""全面"等评价性形容词。
5. 资料不足时写"现有资料未载明……"，并指出资料中最接近的规定。
6. 资料标题后写有【已废止】或【已有新版本】的，以现行文件为准，并用一句说明旧文件的效力变化（标出处）；写有【被修改过】的，注明部分条文以修改后为准。
7. 只有当正文没有写明、而读者需要知道的适用范围或时间口径时，才在最后另起一行以"口径："开头写一句；不得重复正文已有的内容，否则不写。
8. 不使用 Markdown 标题和列表符号。"""

VERIFY_SYSTEM = """你是引用核对员。下面有若干条"句子—所引资料"对。逐条判断：资料原文能不能支撑这句话。
标准：
- "supported"：句子的关键事实（主体、动作、时间、数字、条件）都能在所引资料里找到；
- "partial"：一部分能找到，另一部分资料里没有或有出入；
- "unsupported"：资料里找不到依据，或者和资料矛盾。
只输出 JSON：{"results": [{"id": 句子编号（数字）, "verdict": "supported|partial|unsupported", "reason": "不超过 30 字的理由"}]}"""


def build_understand_messages(q):
    return [{"role": "system", "content": UNDERSTAND_SYSTEM}, {"role": "user", "content": q}]


def _clip(s, n):
    return str(s or "").strip()[:n]


def parse_understand(raw, q):
    """校验大模型的 JSON 输出（不可信输入）：字段类型、取值范围、长度；实体必须出现在原问题里。"""
    try:
        j = json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        m = re.search(r"\{.*\}", raw or "", re.S)
        try:
            j = json.loads(m.group(0)) if m else {}
        except json.JSONDecodeError:
            j = {}
    if isinstance(j, list):  # 模型有时只回实体数组
        j = {"entities": j}
    if not isinstance(j, dict):
        j = {}
    qn = norm(q)
    intent = j.get("intent") if j.get("intent") in INTENTS else "其他"
    ents = []
    for e in j.get("entities") or []:
        if not isinstance(e, dict):
            continue
        t = _clip(e.get("text"), 60).strip("《》")
        if t and norm(t) in qn and t not in [x["text"] for x in ents]:
            ents.append({"text": t, "type": e.get("type") if e.get("type") in ENTITY_TYPES else "其他"})
    wh = []
    for w in j.get("wenhao") or []:
        for found, _, _ in find_wenhao(norm(_clip(w, 40))):
            if found not in wh:
                wh.append(found)
    for found, _, _ in find_wenhao(qn):  # 规则再兜一次底
        if found not in wh:
            wh.append(found)
    rel = j.get("relation") if j.get("relation") in RELATIONS else None
    rewrite = _clip(j.get("rewrite"), 120) or q
    return {"intent": intent, "entities": ents[:8], "wenhao": wh[:4], "relation": rel, "rewrite": rewrite,
            "explain": _clip(j.get("explain"), 60)}


def build_answer_messages(q, sources):
    """sources: [{"n", "title", "wenhao", "date", "text", "validity"?}]"""
    from .validity import source_header_note
    ctx = "\n\n".join(f"[{s['n']}] 《{s['title']}》（{s.get('wenhao') or '无文号'}，{s.get('date') or '日期不详'}）"
                      f"{source_header_note(s.get('validity'))}\n{s['text']}" for s in sources)
    return [{"role": "system", "content": ANSWER_SYSTEM},
            {"role": "user", "content": f"【资料】\n{ctx}\n\n【问题】{q}"}]


CITE_RE = re.compile(r"\[(\d{1,2})\]")
# 只在句号、问号、叹号和换行处切；分号连起来的并列分句算一句（模型常在最后一个分句末尾才标出处）
SENT_END = re.compile(r"(?<=[。！？!?\n])")
ABSTAIN_RE = re.compile(r"没有找到|没有提到|没有涉及|未找到|未提及|未载明|未规定|不在现有资料|资料里没有|资料中没有|无法确定")


def is_note(clean):
    """过渡短句和"口径："开头的脚注不需要核对。"""
    return len(clean) < 6 or clean.startswith(("口径", "注："))


def is_abstain(clean):
    """"现有资料里没有找到……"这类句子是在说明找不到，不需要出处，也不算无依据。"""
    return bool(ABSTAIN_RE.search(clean))


def split_answer(text):
    """把答案切成句子，句末的 [n] 跟着前一句走。返回 [{"text", "cites", "clean"}]。"""
    text = (text or "").strip()
    if not text:
        return []
    # 先在句末标点后切，再把紧跟在下一句开头的 [n] 挪回上一句（模型有时把引用写在句号后面）
    parts = [p for p in SENT_END.split(text) if p.strip()]
    out = []
    for p in parts:
        lead = re.match(r"^\s*((?:\[\d{1,2}\]\s*)+)", p)
        if lead and out:
            out[-1]["text"] += lead.group(1).strip()
            p = p[lead.end():]
        if p.strip():
            out.append({"text": p.strip()})
    res = []
    for s in out:
        cites = []
        for m in CITE_RE.finditer(s["text"]):
            n = int(m.group(1))
            if n not in cites:
                cites.append(n)
        res.append({"text": s["text"], "cites": cites, "clean": CITE_RE.sub("", s["text"]).strip()})
    return res


def _bigrams(s):
    s = re.sub(r"[\s，。、；：！？“”‘’（）《》\[\]【】,.;:!?()]", "", s)
    return {s[i:i + 2] for i in range(len(s) - 1)}


NOTE_START = re.compile(r"口径[：:]")


def drop_redundant_note(text, last_thr=0.4, all_thr=0.6):
    """"口径："脚注只在补充了正文没说的范围时保留；与正文最后一句或全文字面重合度高就删掉（只说一次）。"""
    ms = list(NOTE_START.finditer(text or ""))
    if not ms:
        return text
    m = ms[-1]
    body, note = text[:m.start()].rstrip(), CITE_RE.sub("", text[m.end():]).strip()
    if not body:
        return text
    if not note:
        return body
    sents = split_answer(body)
    last = sents[-1]["clean"] if sents else ""
    if lexical_support(note, last) >= last_thr or lexical_support(note, CITE_RE.sub("", body)) >= all_thr:
        return body
    return text


def lexical_support(sentence, source_text):
    """句子里的字二元组有多少出现在资料里（0~1）。用作大模型核对失败时的兜底，也作为参考分。"""
    a = _bigrams(sentence)
    if not a:
        return 1.0
    return len(a & _bigrams(source_text)) / len(a)


def precheck(sentences, n_sources):
    """不需要大模型就能判的情况：没标出处、引了不存在的编号。返回 {句子序号: (verdict, reason)}。"""
    out = {}
    for i, s in enumerate(sentences):
        if is_note(s["clean"]):
            continue  # 过渡短句、"口径："脚注不核对
        bad = [n for n in s["cites"] if not 1 <= n <= n_sources]
        if bad:
            out[i] = ("bad_cite", f"引用了不存在的资料编号 {bad}")
        elif is_abstain(s["clean"]):
            out[i] = ("abstain", "这句话在说明资料里找不到，不需要出处")
        elif not s["cites"]:
            out[i] = ("no_cite", "这句话没有标出处")
    return out


def build_verify_messages(sentences, sources_by_n, idx):
    items = []
    for i in idx:
        s = sentences[i]
        src = "\n".join(f"[{n}] {sources_by_n[n]['text']}" for n in s["cites"] if n in sources_by_n)
        items.append(f"### 句子 {i}\n{s['clean']}\n所引资料：\n{src}")
    return [{"role": "system", "content": VERIFY_SYSTEM}, {"role": "user", "content": "\n\n".join(items)}]


def parse_verify(raw, idx):
    try:
        j = json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        j = {}
    items = (j.get("results") if isinstance(j, dict) else j if isinstance(j, list) else None) or []
    if not items:  # 输出被截断时，逐个捞出完整的 {...}
        for m in re.finditer(r"\{[^{}]*\"id\"[^{}]*\}", raw or ""):
            try:
                items.append(json.loads(m.group(0)))
            except json.JSONDecodeError:
                pass
    out = {}
    for r in items:
        if not isinstance(r, dict):
            continue
        m = re.search(r"\d+", str(r.get("id", "")))
        if not m:
            continue
        i = int(m.group(0))
        if i in idx and r.get("verdict") in ("supported", "partial", "unsupported"):
            out[i] = (r["verdict"], _clip(r.get("reason"), 60))
    return out


def lexical_verdict(score):
    if score >= 0.6:
        return "supported"
    if score >= 0.35:
        return "partial"
    return "unsupported"


def assemble_check(sentences, sources_by_n, pre, llm_verdicts=None):
    """合并：预检结果 > 大模型核对 > 字面重合度兜底。每句都给出 lexical 参考分。"""
    rows = []
    for i, s in enumerate(sentences):
        src = " ".join(sources_by_n[n]["text"] for n in s["cites"] if n in sources_by_n)
        lex = round(lexical_support(s["clean"], src), 2) if src else 0.0
        if is_note(s["clean"]):
            v, why, how = "skip", "口径说明或过渡短句，不核对", "rule"
        elif i in pre:
            (v, why), how = pre[i], "rule"
        elif llm_verdicts and i in llm_verdicts:
            (v, why), how = llm_verdicts[i], "llm"
        else:
            v, why, how = lexical_verdict(lex), f"与所引原文的字面重合度 {lex:.0%}", "lexical"
        rows.append({"i": i, "text": s["text"], "clean": s["clean"], "cites": s["cites"], "verdict": v,
                     "reason": why, "method": how, "lexical": lex})
    return rows
