"""分词：jieba 搜索模式 + 领域词典（机关、地区、主题词），去停用词与标点。"""
import re
import threading

import jieba

from .lexicon import ORG_ALIASES, PROVINCES, REGIONS_EXTRA, TOPIC_TERMS

jieba.setLogLevel(60)
_init = threading.Lock()
_ready = [False]
STOP = set("的 了 和 与 及 或 等 是 在 对 为 以 于 把 被 由 从 向 将 并 其 之 中 上 下 有 无 也 都 而 又 就 这 那 哪 什么 怎么 "
           "如何 哪些 哪个 哪份 哪一 吗 呢 吧 啊 请问 一下 关于 一个 一些 我 你 他 我们 可以 要 会 能 所 给 让 做 进行 有关 相关 "
           "文件 的话 问 讲 说 里 提到".split())
PUNCT = re.compile(r"^[\W_]+$")


def _ensure():
    if _ready[0]:
        return
    with _init:
        if _ready[0]:
            return
        for w in list(ORG_ALIASES) + list(PROVINCES) + REGIONS_EXTRA + TOPIC_TERMS:
            jieba.add_word(w, freq=20000)
        jieba.initialize()
        _ready[0] = True


def tokenize(text):
    _ensure()
    out = []
    for w in jieba.cut_for_search(text):
        w = w.strip().lower()
        if not w or w in STOP or PUNCT.match(w):
            continue
        out.append(w)
    return out


def keywords(text):
    """查询关键词（用于句子打分与高亮）：长度>=2 的词，去重保序。"""
    return [w for w in dict.fromkeys(tokenize(text)) if len(w) >= 2 or w.isdigit()]
