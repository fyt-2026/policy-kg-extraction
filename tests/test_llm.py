"""设置 / 密钥 / 大模型调用层 / 问答纯逻辑 / 登录 的单元测试。不发真实网络请求（httpx.MockTransport）。"""
import asyncio
import json
import sys
import time
from pathlib import Path

import httpx
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app import auth  # noqa: E402
from kb import llm as L  # noqa: E402
from kb import rag  # noqa: E402
from kb import settings as S  # noqa: E402

FAKE = "sk-test1234567890abcd"


@pytest.fixture
def env(tmp_path, monkeypatch):
    sec = tmp_path / "dashscope.env"
    monkeypatch.setattr(S, "SECRET_FILE", sec)
    monkeypatch.setattr(S, "LOCAL_FILE", tmp_path / "settings.local.json")
    monkeypatch.setattr(S, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(L, "USAGE_LOG", tmp_path / "usage.jsonl")
    L._usage_cache.clear()
    return sec


# ---------------- 密钥文件与校验 ----------------
def test_secret_file_parsing(env):
    env.write_text('\n# 注释\n\n  export DASHSCOPE_API_KEY = "sk-abc123456789"  \n', encoding="utf-8")
    assert S.read_secret_file() == "sk-abc123456789"
    env.write_text("DASHSCOPE_API_KEY=\n", encoding="utf-8")
    assert S.read_secret_file() == ""
    env.write_text("DASHSCOPE_API_KEY=   \n", encoding="utf-8")
    assert S.read_secret_file() == ""
    env.unlink()
    assert S.read_secret_file() == ""


def test_secret_file_reread_each_call(env):
    env.write_text("DASHSCOPE_API_KEY=\n", encoding="utf-8")
    assert not S.section_ready(S.load(), "llm")[0]
    env.write_text(f"DASHSCOPE_API_KEY={FAKE}\n", encoding="utf-8")
    assert S.section_ready(S.load(), "llm")[0]  # 填好 Key 后不用重启


def test_token_plan_key_rejected(env):
    env.write_text("DASHSCOPE_API_KEY=sk-sp-abcdef1234567890\n", encoding="utf-8")
    cfg = S.load()
    ok, why = S.section_ready(cfg, "llm")
    assert not ok and "Token Plan" in why
    assert S.key_status("sk-sp-xxxxxxxxxxxx")[1] == "token_plan"
    assert S.public_view(cfg)["llm"]["key_state"] == "token_plan"
    with pytest.raises(L.NotConfigured):
        asyncio.run(L.Client(cfg).chat([{"role": "user", "content": "x"}]))
    assert S.update({"llm": {"api_key": "sk-sp-abcdef1234567890"}})  # 页面上填也不收


def test_blocked_base_urls():
    assert not S.base_url_status("https://token-plan.cn-beijing.maas.aliyuncs.com/compatible-mode/v1", "bailian")[0]
    assert not S.base_url_status("https://coding.dashscope.aliyuncs.com/v1", "openai_compatible")[0]
    assert not S.base_url_status("http://dashscope.aliyuncs.com/compatible-mode/v1", "bailian")[0]
    assert S.base_url_status(S.DASHSCOPE_OPENAI, "bailian")[0]


def test_public_view_never_returns_key(env):
    env.write_text(f"DASHSCOPE_API_KEY={FAKE}\n", encoding="utf-8")
    assert not S.update({"rerank": {"api_key": "sk-local99998888abcd"}})
    v = json.dumps(S.public_view(), ensure_ascii=False)
    assert FAKE not in v and "sk-local99998888abcd" not in v
    pv = S.public_view()
    assert pv["llm"]["key_masked"] == "sk-****abcd" and pv["llm"]["key_source"] == "file"
    assert pv["rerank"]["key_source"] == "settings"
    assert S.mask("") == "" and S.mask("sk-sp-1234567890wxyz") == "sk-sp-****wxyz"


def test_defaults_are_allowed_models():
    assert S.DEFAULTS["llm"]["model"] == "qwen4-max"
    assert S.DEFAULTS["embedding"]["model"] == "text-embedding-v4"
    assert S.DEFAULTS["rerank"]["model"] == "qwen3-rerank"


# ---------------- 调用层（mock） ----------------
def ready_cfg(env):
    env.write_text(f"DASHSCOPE_API_KEY={FAKE}\n", encoding="utf-8")
    return S.load()


def test_chat_logs_usage_without_content(env):
    seen = {}

    def h(req):
        seen["auth"] = req.headers["authorization"]
        seen["body"] = json.loads(req.content)
        return httpx.Response(200, json={"choices": [{"message": {"content": "好的[1]"}}],
                                         "usage": {"prompt_tokens": 100, "completion_tokens": 10}})

    cli = L.Client(ready_cfg(env), transport=httpx.MockTransport(h))
    assert asyncio.run(cli.chat([{"role": "user", "content": "秘密问题"}], purpose="t")) == "好的[1]"
    assert seen["auth"] == f"Bearer {FAKE}" and seen["body"]["enable_thinking"] is False
    log = L.USAGE_LOG.read_text(encoding="utf-8")
    assert "秘密问题" not in log and FAKE not in log
    row = json.loads(log)
    assert row["prompt_tokens"] == 100 and row["cost_cny"] == pytest.approx((100 * 10 + 10 * 30) / 1e6)


def test_403_is_access_denied_and_429_retries(env, monkeypatch):
    orig = asyncio.sleep
    monkeypatch.setattr(L.asyncio, "sleep", lambda s: orig(0))
    cli = L.Client(ready_cfg(env), transport=httpx.MockTransport(
        lambda r: httpx.Response(403, json={"error": {"code": "access_denied", "message": "Access denied by API-Key restrictions"}})))
    with pytest.raises(L.ProviderError) as e:
        asyncio.run(cli.chat([{"role": "user", "content": "x"}]))
    assert e.value.kind == "access_denied" and "白名单" in str(e.value)

    calls = {"n": 0}

    def flaky(req):
        calls["n"] += 1
        if calls["n"] < 3:
            return httpx.Response(429, headers={"retry-after": "0"}, json={"error": {"message": "rate"}})
        return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}], "usage": {}})

    cli = L.Client(ready_cfg(env), transport=httpx.MockTransport(flaky))
    assert asyncio.run(cli.chat([{"role": "user", "content": "x"}])) == "ok" and calls["n"] == 3

    cli = L.Client(ready_cfg(env), transport=httpx.MockTransport(lambda r: httpx.Response(429, json={})))
    with pytest.raises(L.ProviderError) as e:
        asyncio.run(cli.chat([{"role": "user", "content": "x"}]))
    assert e.value.kind == "rate_limited"


def test_stream_and_rerank_and_embed(env):
    def h(req):
        if req.url.path.endswith("/chat/completions"):
            lines = [{"choices": [{"delta": {"content": "第一句[1]。"}}]}, {"choices": [{"delta": {"content": "第二句[2]。"}}]},
                     {"choices": [], "usage": {"prompt_tokens": 50, "completion_tokens": 8}}]
            body = "".join(f"data: {json.dumps(x, ensure_ascii=False)}\n\n" for x in lines) + "data: [DONE]\n\n"
            return httpx.Response(200, text=body, headers={"content-type": "text/event-stream"})
        if "rerank" in req.url.path:
            return httpx.Response(200, json={"output": {"results": [{"index": 1, "relevance_score": 0.9}, {"index": 0, "relevance_score": 0.1}]},
                                             "usage": {"total_tokens": 20}})
        if req.url.path.endswith("/embeddings"):
            n = len(json.loads(req.content)["input"])
            return httpx.Response(200, json={"data": [{"index": i, "embedding": [1.0, 0.0]} for i in range(n)], "usage": {"total_tokens": 5}})
        return httpx.Response(404)

    cli = L.Client(ready_cfg(env), transport=httpx.MockTransport(h))

    async def go():
        return "".join([p async for p in cli.chat_stream([{"role": "user", "content": "x"}])])

    assert asyncio.run(go()) == "第一句[1]。第二句[2]。"
    assert asyncio.run(cli.rerank("q", ["a", "b"])) == [(1, 0.9), (0, 0.1)]
    assert len(asyncio.run(cli.embed([str(i) for i in range(23)]))) == 23  # 3 批
    u = L.usage_summary()
    assert u["calls"] == 1 + 1 + 3 and u["by_kind"]["embed"]["calls"] == 3


def test_limits(env, monkeypatch):
    monkeypatch.setitem(S.LIMITS, "per_session_per_min", 2)
    L.check_limits("s1")
    L.check_limits("s1")
    with pytest.raises(L.LimitReached):
        L.check_limits("s1")
    L.log_usage("chat", "qwen4-max", 6_000_000, 0, 1, True)  # 60 元，超过 50 元累计上限
    with pytest.raises(L.LimitReached):
        L.check_limits(None)


# ---------------- 问答纯逻辑 ----------------
def test_split_answer_and_citations():
    s = rag.split_answer("婚姻登记条例自2003年10月1日起施行[1]。同时废止了旧办法。[2]另外还要备案[7]。")
    assert [x["cites"] for x in s] == [[1], [2], [7]]
    assert s[0]["clean"] == "婚姻登记条例自2003年10月1日起施行。"
    pre = rag.precheck(s, 6)
    assert pre[2][0] == "bad_cite" and 0 not in pre
    s2 = rag.split_answer("这句话从头到尾都不标出处。")
    assert rag.precheck(s2, 6)[0][0] == "no_cite"
    s3 = rag.split_answer("一是减负担；二是建公示栏[2]。现有资料里没有找到具体比例。")
    assert len(s3) == 2 and s3[0]["cites"] == [2]  # 分号连起来的并列分句算一句
    assert rag.precheck(s3, 6)[1][0] == "abstain"


def test_unsupported_citation_check():
    srcs = {1: {"text": "本条例自2003年10月1日起施行。1994年发布的婚姻登记管理条例同时废止。"},
            2: {"text": "盐业管理条例对食盐专营作出规定。"}}
    s = rag.split_answer("本条例自2003年10月1日起施行[1]。离婚需要缴纳一万元手续费[2]。")
    rows = rag.assemble_check(s, srcs, rag.precheck(s, 2))
    assert rows[0]["verdict"] == "supported" and rows[0]["method"] == "lexical"
    assert rows[1]["verdict"] == "unsupported"
    llm = rag.parse_verify('{"results":[{"id":1,"verdict":"unsupported","reason":"资料没提手续费"},{"id":9,"verdict":"supported"}]}', {1})
    assert llm == {1: ("unsupported", "资料没提手续费")}
    rows = rag.assemble_check(s, srcs, {}, llm)
    assert rows[1]["method"] == "llm" and rows[1]["reason"] == "资料没提手续费"


def test_parse_understand_validates_output():
    q = "国发〔2015〕71号讲的是什么？"
    raw = '```json\n{"intent":"问文号","entities":[{"text":"国发〔2015〕71号","type":"文件"},{"text":"编造的实体","type":"机关"}],' \
          '"wenhao":["国发[2015]71号"],"relation":"乱写","rewrite":"国发〔2015〕71号 文件内容"}\n```'
    u = rag.parse_understand(raw, q)
    assert u["intent"] == "问文号" and [e["text"] for e in u["entities"]] == ["国发〔2015〕71号"]
    assert u["wenhao"] == ["国发〔2015〕71号"] and u["relation"] is None
    bad = rag.parse_understand("not json", q)
    assert bad["intent"] == "其他" and bad["rewrite"] == q and bad["wenhao"] == ["国发〔2015〕71号"]


# ---------------- 登录 ----------------
def test_password_hash_and_token(monkeypatch, tmp_path):
    monkeypatch.setattr(auth, "SECRET_PATH", tmp_path / "s.key")
    monkeypatch.setattr(auth, "_secret", None)
    assert auth.verify_password("fyt2026", "fyt2026")
    assert not auth.verify_password("fyt2026", "wrong") and not auth.verify_password("nobody", "fyt2026")
    assert "fyt2026" not in auth.USERS["fyt2026"]  # 只存哈希
    tok = auth.make_token("fyt2026")
    p = auth.read_token(tok)
    assert p["u"] == "fyt2026"
    payload, sig = tok.split(".")
    assert auth.read_token(payload + "." + sig[:-2] + "AA") is None
    assert auth.read_token(tok, now=time.time() + auth.TTL + 5) is None
    auth.revoke(p)
    assert auth.read_token(tok) is None


def test_login_rate_limit_and_ip():
    ip = "203.0.113.9"
    auth.clear_failures(ip)
    for _ in range(auth.FAIL_LIMIT):
        assert auth.locked_for(ip) == 0
        auth.record_failure(ip)
    assert auth.locked_for(ip) > 0

    class R:
        def __init__(self, peer, xff):
            self.client = type("C", (), {"host": peer})
            self.headers = {"x-forwarded-for": xff}
    assert auth.client_ip(R("127.0.0.1", "1.1.1.1, 9.9.9.9")) == "9.9.9.9"
    assert auth.client_ip(R("8.8.8.8", "1.1.1.1")) == "8.8.8.8"  # 不是本机反代就不信 XFF

    class Q(R):
        def __init__(self, peer, proto):
            super().__init__(peer, "")
            self.headers = {"x-forwarded-proto": proto}
            self.url = type("U", (), {"scheme": "http"})
    assert auth.is_https(Q("127.0.0.1", "https"))  # Caddy 转来的 https 请求 -> Cookie 加 Secure
    assert not auth.is_https(Q("8.8.8.8", "https")) and not auth.is_https(Q("127.0.0.1", "http"))


def test_redundant_scope_note_dropped():
    body = ("现行《婚姻登记条例》自2025年5月10日起施行[1]。该条例最初于2003年8月8日以国务院令第387号公布[1]。"
            "现有资料未载明2003年原条例的具体施行日期，最接近的规定为上述公布时间及现行版本的施行时间[1]。")
    dup = body + "\n口径：本答复所称施行时间指现行版本即国务院令第804号的施行时间，2003年原版本的施行日期资料未予载明。"
    assert rag.drop_redundant_note(dup) == body  # 和最后一句重复 -> 只说一次
    keep = "网约车平台公司应承担承运人责任[1]。\n口径：仅限国务院层面文件，不含交通运输部规章和地方性法规。"
    assert rag.drop_redundant_note(keep) == keep  # 补充了正文没说的范围 -> 保留
    assert rag.drop_redundant_note("没有脚注[1]。") == "没有脚注[1]。"
