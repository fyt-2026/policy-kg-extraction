"""文本小工具：规范化、分句、文号识别、分词。"""
import re

# 发文字号：国发〔2016〕43号 / 国办发[2020]6号 / 财税（2018）12号 等；括号写法各异，统一成六角括号
WENHAO_RE = re.compile(r"([\u4e00-\u9fa5]{1,10})\s*[〔\[［【（(]\s*((?:19|20)\d{2})\s*[〕\]］】）)]\s*第?\s*(\d{1,4})\s*号")
# 国务院令：国令第852号 / 国务院令第400号 / 中华人民共和国国务院令第400号
LING_RE = re.compile(r"(?:中华人民共和国)?国(?:务院)?令\s*第\s*(\d{1,4})\s*号")
TITLE_RE = re.compile(r"《([^《》]{4,80})》")
SENT_SPLIT_RE = re.compile(r"(?<=[。！？；!?;])|\n+")
_FW = {c: c - 0xFEE0 for r in ((0xFF10, 0xFF19), (0xFF21, 0xFF3A), (0xFF41, 0xFF5A)) for c in range(r[0], r[1] + 1)}


def norm(s: str) -> str:
    """全角半角统一、去不可见字符、压缩空白（中文之间的空格直接去掉）。"""
    if not s:
        return ""
    # 只把全角数字/字母转半角；中文标点（，：（）《》）保持原样，界面上显示的仍是公文原貌
    s = s.translate(_FW)
    s = s.replace("\u3000", " ").replace("\xa0", " ").replace("\u200b", "").replace("\ufeff", "")
    s = re.sub(r"[ \t]+", " ", s)
    s = re.sub(r"(?<=[\u4e00-\u9fa5，。、；：！？）（《》“”]) (?=[\u4e00-\u9fa5，。、；：！？）（《》“”])", "", s)
    return s.strip()


def canon_wenhao(prefix: str, year: str, num: str) -> str:
    return f"{prefix}〔{year}〕{int(num)}号"


def find_wenhao(text: str):
    """返回 [(规范文号, start, end)]。NFKC 之后括号已是半角，正则两种都认。"""
    out = []
    for m in WENHAO_RE.finditer(text):
        prefix = m.group(1)
        # 前缀只取末尾的机关代字（如"印发国发" -> "国发"）：公文代字一般 1-6 字
        pm = re.search(r"(国办发明电|国发明电|国办发|国办函|国发|国函)$", prefix)
        if pm:
            p = pm.group(1)
        else:
            # 部门文号（财税、人社部发……）：切掉前面的动词/虚词，剩下的末尾 2-6 字当代字
            p = re.split(r"印发|转发|根据|按照|依据|关于|通知|意见|决定|办法|规定|的|和|及|与|以|号|你们|你省|你市|你区|你委|你部|你局|你会|你行|"
                         r"我省|我市|政府|人民|省|日|执行|报送|报来", prefix)[-1][-6:]
            if len(p) < 2:
                continue
        out.append((canon_wenhao(p, m.group(2), m.group(3)), m.start(), m.end()))
    for m in LING_RE.finditer(text):
        out.append((f"国令第{int(m.group(1))}号", m.start(), m.end()))
    return out


def canon_doc_wenhao(pcode: str) -> str:
    """把网站元数据里的发文字号规范化，便于和正文里识别出的文号对齐。"""
    s = norm(pcode or "")
    if not s:
        return ""
    hits = find_wenhao(s)
    return hits[0][0] if hits else s


def split_sentences(text: str):
    parts = [p.strip() for p in SENT_SPLIT_RE.split(text) if p and p.strip()]
    return parts


def split_sentences_quoted(text: str):
    """抽取用的分句：引号“”和书名号《》里的句号不切（"修改为：“……。”"要留在同一句）。分块仍用 split_sentences。"""
    out, buf, depth = [], [], 0
    for ch in text:
        buf.append(ch)
        if ch in "“《（(":
            depth += 1
        elif ch in "”》）)":
            depth = max(0, depth - 1)
        elif ch == "\n" or (ch in "。！？；" and depth == 0):
            s = "".join(buf).strip()
            if s:
                out.append(s)
            buf = []
    s = "".join(buf).strip()
    if s:
        out.append(s)
    return out


def mask_brackets(s: str) -> str:
    """把《》（）“”里的内容换成等长的占位符，位置不变；用来按逗号切子句、判断动词作用范围。"""
    out, depth = [], 0
    for ch in s:
        if ch in "《（(“":
            depth += 1
            out.append(ch)
        elif ch in "》）)”":
            depth = max(0, depth - 1)
            out.append(ch)
        else:
            out.append("_" if depth else ch)
    return "".join(out)


def norm_title(t: str) -> str:
    """标题比对用：去书名号、空白、标点，"国务院关于…的通知"保留主干。"""
    t = norm(t)
    t = re.sub(r"[《》“”\"'（）()\s、，,·:：]", "", t)
    return t
