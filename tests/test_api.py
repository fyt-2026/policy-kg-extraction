"""接口冒烟测试：真实载入索引（约 30 秒）。没跑过流水线时自动跳过。不发真实的大模型请求（密钥指向空文件）。"""
import asyncio
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

pytestmark = pytest.mark.skipif(not (ROOT / "data/index/emb.npy").exists(), reason="先运行 run_pipeline.ps1")


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    from fastapi.testclient import TestClient

    from kb import llm as L
    from kb import settings as S
    tmp = tmp_path_factory.mktemp("cfg")
    mp = pytest.MonkeyPatch()
    (tmp / "empty.env").write_text("DASHSCOPE_API_KEY=\n", encoding="utf-8")
    mp.setattr(S, "SECRET_FILE", tmp / "empty.env")
    mp.setattr(S, "LOCAL_FILE", tmp / "settings.local.json")
    mp.setattr(S, "CONFIG_DIR", tmp)
    mp.setattr(L, "USAGE_LOG", tmp / "usage.jsonl")
    from app import monitor
    mp.setattr(monitor, "LOG", tmp / "requests.jsonl")
    from app.main import app
    with TestClient(app) as c:
        yield c
    mp.undo()


def login(c):
    r = c.post("/api/login", json={"username": "fyt2026", "password": "fyt2026"})
    assert r.status_code == 200
    return r


def test_everything_gated_before_login(client):
    client.cookies.clear()
    for p in ("/api/home", "/api/docs", "/api/settings", "/api/graph/map", "/api/eval", "/api/chunk/1"):
        assert client.get(p).status_code == 401, p
    assert client.post("/api/ask/stream", json={"q": "婚姻登记"}).status_code == 401
    r = client.get("/", follow_redirects=False)
    assert r.status_code == 302 and r.headers["location"] == "/login"
    assert client.get("/js/ask.js", follow_redirects=False).status_code == 302
    assert client.get("/login").status_code == 200 and client.get("/css/tokens.css").status_code == 200
    assert client.get("/api/docs", follow_redirects=False).status_code == 401
    assert client.get("/docs", follow_redirects=False).status_code == 302
    login(client)
    for p in ("/docs", "/api/docs/", "/openapi.json", "/redoc"):  # 接口文档已关闭
        r = client.get(p, follow_redirects=False)
        assert r.status_code == 404 or "swagger" not in r.text.lower(), p
    client.cookies.clear()


def test_login_cookie_flags(client):
    client.cookies.clear()
    assert client.post("/api/login", json={"username": "fyt2026", "password": "nope"}).status_code == 401
    r = login(client)
    sc = r.headers["set-cookie"].lower()
    assert "httponly" in sc and "samesite=lax" in sc and "secure" not in sc  # 本机 http 不加 Secure
    assert client.get("/api/me").json()["user"] == "fyt2026"


def test_settings_masks_and_fallback_state(client):
    login(client)
    s = client.get("/api/settings").json()
    assert s["llm"]["ready"] is False and s["llm"]["key_state"] == "missing"
    assert s["llm"]["model"] == "qwen4-max" and "api_key" not in json.dumps(s)
    t = client.post("/api/settings/test", json={"section": "llm"}).json()
    assert t["ok"] is False and t["kind"] == "not_configured"


def test_ask_stream_extractive_fallback(client):
    login(client)
    r = client.post("/api/ask/stream", json={"q": "国发〔2015〕71号讲的是什么？"})
    assert r.status_code == 200
    events = {}
    for block in r.text.split("\n\n"):
        if block.startswith("event:"):
            ev = block.split("\n")[0][6:].strip()
            events.setdefault(ev, []).append(json.loads(block.split("data:", 1)[1]))
    assert {"understand", "recall", "rerank", "sources", "answer", "verify", "done"} <= set(events)
    a = events["answer"][0]
    assert a["mode"] == "extractive" and "密钥" in a["note"] and a["text"]
    assert events["sources"][0]["sources"][0]["wenhao"] == "国发〔2015〕71号"
    assert any(l["how"] == "文号" for l in events["understand"][0]["links"])
    assert events["verify"][0]["rows"]


def test_docs_doc_graph(client):
    login(client)
    d = client.get("/api/docs", params={"q": "婚姻登记条例"}).json()
    assert d["total"] > 0 and "婚姻登记" in d["items"][0]["title"]
    doc = client.get(f"/api/doc/{d['items'][0]['doc_id']}").json()
    assert doc["relations"] and doc["ego"]["nodes"]
    m = client.get("/api/graph/map").json()
    assert len(m["nodes"]) > 1500 and m["communities"]
    hits = client.get("/api/graph/search", params={"q": "婚姻登记条例"}).json()
    assert hits and hits[0]["label"] == "婚姻登记条例"
    assert client.get("/api/graph/node", params={"id": "doc:不存在"}).status_code == 404
    assert client.post("/api/ask/stream", json={"q": "x" * 300}).status_code == 400


def test_monitor_and_validity(client):
    login(client)
    m = client.get("/api/monitor").json()
    assert m["latency"]["n"] >= 1 and "total" in m["latency"]["stages"]  # 上面的问答已记录
    assert m["resources"]["rss_mb"] > 100 and m["indexes"]
    from app.main import STATE
    from kb.validity import Validity
    V = Validity(STATE["kb"])
    old = next(iter(V.newer))
    assert V.status(old)["state"] == "superseded"
    rep = next(d for d, by in V.repealed_by.items() if d not in V.newer)
    assert V.status(rep)["state"] == "repealed"
    kb = STATE["kb"]
    ok_doc = next(d for d in kb.docs if V.status(d)["state"] == "valid" and d != V.newer[old])
    ranked = kb.doc_chunks[old][:1] + kb.doc_chunks[ok_doc][:1]
    new_ranked, notes, changes = V.apply(ranked, None, None)
    assert changes and changes[0]["state"] == "superseded"
    assert new_ranked[-1] == ranked[0]  # 过期的排到最后
    assert kb.chunks[new_ranked[0]]["doc_id"] == V.newer[old]  # 新版本补到原来的位置


def test_timeliness_and_level_fields(client):
    """时效性只有三档且来自图谱；效力级别只在文号能支撑时给出。"""
    login(client)
    d = client.get("/api/doc/18064115").json()  # 婚姻登记条例 2003（国令第387号），有 2025 同名新版本
    assert d["level"] == "行政法规" and d["timeliness"]["label"] == "已修改"
    rows = client.get("/api/docs", params={"status": "已废止"}).json()
    assert rows["total"] > 0 and all(x["timeliness"]["label"] == "已废止" for x in rows["items"])
    labels = {k for k, _ in rows["facets"]["timeliness"]}
    assert labels <= {"现行有效", "已修改", "已废止"}


def test_validity_dedupes_same_document(client):
    """同一份过期文件的两段都进了候选时，只记一条"旧 -> 新"改动，两段都排到后面。"""
    from app.main import STATE
    from kb.validity import Validity
    kb = STATE["kb"]
    V = Validity(kb)
    old = next(d for d in sorted(V.newer) if len(kb.doc_chunks[d]) >= 2)
    two = kb.doc_chunks[old][:2]
    new_ranked, _, changes = V.apply(two, None, None)
    assert len(changes) == 1 and changes[0]["doc_id"] == old
    assert changes[0]["current"]["doc_id"] == V.newer[old]
    assert new_ranked[-2:] == two  # 两段都在最后
    assert kb.chunks[new_ranked[0]]["doc_id"] == V.newer[old]
