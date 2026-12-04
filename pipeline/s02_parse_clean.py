"""第 2 步：解析网页 -> 清洗 -> 去重 -> 元数据 -> 分块。

输出：
  data/processed/docs.jsonl     每篇一条（元数据 + 正文段落）
  data/processed/chunks.jsonl   检索用文本块
  reports/clean_stats.json      每一步留下/丢掉多少
"""
import gzip
import hashlib
import json
import re
import time
from collections import Counter

from bs4 import BeautifulSoup

from common import PROC, RAW, REPORTS, ensure_dirs, read_jsonl, write_json, write_jsonl
from kb.text import canon_doc_wenhao, norm, split_sentences

META_KEYS = {"索引号": "index_no", "主题分类": "topic_path", "发文机关": "issuer", "成文日期": "written_date",
             "标题": "title", "发文字号": "wenhao", "发布日期": "pub_date"}
BOILER = re.compile(r"^(扫一扫在手机打开当前页|【我要纠错】|责任编辑|【打印】|【关闭】|分享到|附件下载|相关稿件|.{0,6}字号.{0,6})$")
HEADER_RE = re.compile(r"^(中华人民共和国国务院令|第\s*\d+\s*号|[\u4e00-\u9fa5]{1,6}\s*[〔\[（(]\s*\d{4}\s*[〕\]）)]\s*\d+\s*号)$")
CHUNK_MAX = 360
DOC_TYPES = ["实施细则", "细则", "条例", "规定", "办法", "决定", "命令", "意见", "批复", "通知", "通报", "方案", "规划",
             "纲要", "公告", "函", "报告", "复函", "令"]
WENHAO_CLASS = ["国办发明电", "国发明电", "国办发", "国办函", "国发", "国函", "国令"]


def cn_date(s):
    m = re.search(r"(\d{4})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日", s or "")
    return f"{m.group(1)}-{int(m.group(2)):02d}-{int(m.group(3)):02d}" if m else ""


def parse_page(html):
    soup = BeautifulSoup(html, "html.parser")  # lxml 在这批页面上会提前截断 DOM（实测只解析出 9 个 div）
    meta = {}
    box = soup.select_one("div.mxxgkabstract")
    if box:
        for h2 in box.find_all("h2"):
            k = re.sub(r"\s|：|:", "", h2.get_text())
            p = h2.find_next_sibling("p")
            if k in META_KEYS and p is not None:
                meta[META_KEYS[k]] = norm(p.get_text())
    body = soup.select_one("#UCAP-CONTENT")
    paras = []
    if body:
        for t in body.find_all("table"):  # 表格逐行拼成一段，避免碎成单元格
            rows = [" | ".join(norm(td.get_text()) for td in tr.find_all(["td", "th"])) for tr in t.find_all("tr")]
            t.replace_with(soup.new_string("\n".join(r for r in rows if r.strip(" |")) + "\n"))
        ps = body.find_all("p")
        raw = [p.get_text() for p in ps] if ps else body.get_text("\n").split("\n")
        for x in raw:
            for line in str(x).split("\n"):
                line = norm(line)
                if line and not BOILER.match(line):
                    paras.append(line)
    return meta, paras


def doc_type(title):
    t = re.sub(r"[（(][^）)]*[）)]$", "", title)  # 去掉末尾括注，如"（2024年修订）"
    for d in DOC_TYPES:
        if t.endswith(d):
            return d
    return "其他"


def act_of(title):
    if "转发" in title:
        return "转发"
    if "印发" in title:
        return "印发"
    if "批复" in title:
        return "批复"
    if "废止" in title or "修改" in title:
        return "修改/废止"
    return "直接发文"


def simhash(text, n=3):
    v = [0] * 64
    for i in range(max(1, len(text) - n + 1)):
        h = int.from_bytes(hashlib.md5(text[i:i + n].encode()).digest()[:8], "big")
        for b in range(64):
            v[b] += 1 if (h >> b) & 1 else -1
    return sum(1 << b for b in range(64) if v[b] > 0)


def chunk_paras(paras):
    """按段落聚合成 <=CHUNK_MAX 字的块；超长段落按句切。块之间不重叠（段落边界即语义边界）。"""
    units = []
    for p in paras:
        if len(p) <= CHUNK_MAX:
            units.append(p)
        else:
            buf = ""
            for s in split_sentences(p):
                if buf and len(buf) + len(s) > CHUNK_MAX:
                    units.append(buf)
                    buf = ""
                buf += s
            if buf:
                units.append(buf)
    chunks, buf = [], []
    for u in units:
        if buf and sum(map(len, buf)) + len(u) > CHUNK_MAX:
            chunks.append("\n".join(buf))
            buf = []
        buf.append(u)
    if buf:
        chunks.append("\n".join(buf))
    return chunks


def main():
    ensure_dirs()
    t0 = time.time()
    rows = read_jsonl(RAW / "list.jsonl")
    st = Counter()
    docs = []
    for it in rows:
        st["list_rows"] += 1
        p = RAW / "html" / f"{it['id']}.html.gz"
        if not p.exists():
            st["drop_no_html"] += 1
            continue
        with gzip.open(p, "rt", encoding="utf-8") as f:
            meta, paras = parse_page(f.read())
        if not meta:
            st["meta_from_list_api"] += 1
        title = meta.get("title") or norm(it.get("title", ""))
        # 去掉正文开头重复的版头：标题分行、发文字号行、"中华人民共和国国务院令""第 N 号"
        nt = re.sub(r"\s", "", title)
        while paras and (re.sub(r"\s", "", paras[0]) in nt or HEADER_RE.match(paras[0])):
            paras.pop(0)
            st["header_lines_removed"] += 1
        body = "\n".join(paras)
        if len(body) < 30:
            st["drop_image_only_or_empty"] += 1  # 多为 1980 年代扫描件，正文只有图片（未做 OCR）
            continue
        wenhao = canon_doc_wenhao(meta.get("wenhao") or it.get("pcode", ""))
        wclass = next((c for c in WENHAO_CLASS if wenhao.startswith(c)), "其他")
        topic_path = (meta.get("topic_path") or it.get("childtype", "")).replace("/", "\\")
        tp = [x for x in topic_path.split("\\") if x]
        pub = meta.get("pub_date") or ""
        pub = cn_date(pub) or time.strftime("%Y-%m-%d", time.localtime(it["pubtime"] / 1000))
        written = cn_date(meta.get("written_date", "")) or pub
        # 主送机关：正文开头以冒号结尾的短段落（"各省、自治区、直辖市人民政府，国务院各部委、各直属机构："）
        recipients = ""
        for x in paras[:4]:
            if x.endswith(("：", ":")) and len(x) < 120 and ("政府" in x or "部" in x or "委" in x or "机构" in x):
                recipients = x.rstrip("：:")
                break
        eff = re.search(r"自\s*(\d{4}\s*年\s*\d{1,2}\s*月\s*\d{1,2}\s*日)\s*起\s*施行", body)
        docs.append({
            "doc_id": it["id"], "url": it["url"], "title": title, "wenhao": wenhao, "wenhao_class": wclass,
            "issuer": meta.get("issuer") or it.get("puborg") or "国务院",
            "written_date": written, "pub_date": pub, "year": int(written[:4]),
            "topic_l1": tp[0] if tp else "其他", "topic_l2": tp[1] if len(tp) > 1 else "",
            "doc_type": doc_type(title), "act": act_of(title), "recipients": recipients,
            "effective_date": cn_date(eff.group(1)) if eff else "",
            "index_no": meta.get("index_no", it.get("index", "")),
            "paras": paras, "n_chars": len(body),
        })
    st["parsed"] = len(docs)

    # 去重 1：正文完全相同（规范化后 md5）
    seen, uniq = {}, []
    for d in sorted(docs, key=lambda d: d["pub_date"]):
        h = hashlib.md5("".join(d["paras"]).encode()).hexdigest()
        if h in seen:
            st["dup_exact"] += 1
            continue
        seen[h] = d["doc_id"]
        uniq.append(d)
    # 去重 2：近似重复（SimHash 海明距离 <=3，且标题相同）——同一文件在不同栏目各发一次的情况
    by_title = {}
    kept = []
    for d in uniq:
        sh = simhash("".join(d["paras"])[:3000])
        dup = False
        for sh2 in by_title.get(d["title"], []):
            if bin(sh ^ sh2).count("1") <= 3:
                dup = True
                break
        if dup:
            st["dup_near"] += 1
            continue
        by_title.setdefault(d["title"], []).append(sh)
        kept.append(d)
    st["kept_docs"] = len(kept)

    chunks = []
    for d in kept:
        for i, c in enumerate(chunk_paras(d["paras"])):
            chunks.append({"chunk_id": f"{d['doc_id']}_{i}", "doc_id": d["doc_id"], "seq": i, "text": c})
    st["chunks"] = len(chunks)
    lens = sorted(len(c["text"]) for c in chunks)
    write_jsonl(PROC / "docs.jsonl", kept)
    write_jsonl(PROC / "chunks.jsonl", chunks)
    stats = dict(st)
    stats.update({
        "total_chars": sum(d["n_chars"] for d in kept),
        "chunk_len_p50": lens[len(lens) // 2], "chunk_len_p95": lens[int(len(lens) * 0.95)],
        "year_min": min(d["year"] for d in kept), "year_max": max(d["year"] for d in kept),
        "seconds": round(time.time() - t0, 1),
    })
    write_json(REPORTS / "clean_stats.json", stats)
    print(json.dumps(stats, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
