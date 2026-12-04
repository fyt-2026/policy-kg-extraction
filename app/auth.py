"""登录与会话。

- 内置账号 fyt2026，密码只存 PBKDF2-SHA256 哈希（60 万次迭代，随机盐），不存明文。
- 会话 Cookie：HttpOnly、SameSite=Lax；请求经 Caddy 以 https 进来时（X-Forwarded-Proto=https）加 Secure。
  内容是 base64(JSON{u, sid, exp}) + HMAC-SHA256 签名；签名密钥首次启动时随机生成，存在 config/session_secret.key。
- 退出登录：把 sid 记入吊销表（内存），同时清 Cookie。
- 登录限流：同一客户端 IP 10 分钟内失败 5 次后锁定到窗口结束。只有来自 127.0.0.1（Caddy）的请求才信任 X-Forwarded-For，
  取最右边一个地址（Caddy 追加的、它看到的真实对端）。
"""
import base64
import hashlib
import hmac
import json
import secrets
import threading
import time
from collections import defaultdict, deque
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SECRET_PATH = ROOT / "config" / "session_secret.key"
COOKIE = "kgkb_session"
TTL = 12 * 3600
USERS = {
    # 用户名 -> pbkdf2_sha256$迭代次数$盐(b64)$哈希(b64)
    "fyt2026": "pbkdf2_sha256$600000$XFTjXrF60N9ItSyoRl+q0A==$FrZL2sBYNTUPj+D1XwTnKrz+tAp+x19vKyRBEMsncQ0=",
}
FAIL_LIMIT, FAIL_WINDOW = 5, 600
TRUSTED_PROXIES = {"127.0.0.1", "::1"}

_lock = threading.Lock()
_fails = defaultdict(deque)
_revoked = {}
_secret = None


def secret_key():
    global _secret
    if _secret is None:
        SECRET_PATH.parent.mkdir(parents=True, exist_ok=True)
        if SECRET_PATH.exists() and len(SECRET_PATH.read_bytes()) >= 32:
            _secret = SECRET_PATH.read_bytes()
        else:
            _secret = secrets.token_bytes(48)
            SECRET_PATH.write_bytes(_secret)
    return _secret


def hash_password(pw, salt=None, iterations=600_000):
    salt = salt or secrets.token_bytes(16)
    h = hashlib.pbkdf2_hmac("sha256", pw.encode(), salt, iterations)
    return f"pbkdf2_sha256${iterations}${base64.b64encode(salt).decode()}${base64.b64encode(h).decode()}"


def verify_password(user, pw):
    rec = USERS.get(user)
    if not rec:
        hashlib.pbkdf2_hmac("sha256", pw.encode(), b"x" * 16, 600_000)  # 用户不存在时也花同样的时间，避免按耗时猜用户名
        return False
    algo, it, salt, h = rec.split("$")
    got = hashlib.pbkdf2_hmac("sha256", pw.encode(), base64.b64decode(salt), int(it))
    return hmac.compare_digest(got, base64.b64decode(h))


def _b64(b):
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def _unb64(s):
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def make_token(user, now=None):
    now = now or time.time()
    payload = _b64(json.dumps({"u": user, "sid": secrets.token_urlsafe(12), "exp": int(now + TTL)}).encode())
    sig = _b64(hmac.new(secret_key(), payload.encode(), hashlib.sha256).digest())
    return f"{payload}.{sig}"


def read_token(tok, now=None):
    """校验签名和过期时间，返回 payload dict 或 None。"""
    if not tok or tok.count(".") != 1 or len(tok) > 400:
        return None
    payload, sig = tok.split(".")
    want = _b64(hmac.new(secret_key(), payload.encode(), hashlib.sha256).digest())
    if not hmac.compare_digest(want, sig):
        return None
    try:
        p = json.loads(_unb64(payload))
    except (ValueError, json.JSONDecodeError):
        return None
    if p.get("exp", 0) < (now or time.time()) or p.get("u") not in USERS or p.get("sid") in _revoked:
        return None
    return p


def revoke(p):
    with _lock:
        _revoked[p["sid"]] = p["exp"]
        now = time.time()
        for k in [k for k, e in _revoked.items() if e < now]:
            del _revoked[k]


def client_ip(request):
    peer = request.client.host if request.client else ""
    if peer in TRUSTED_PROXIES:
        xff = request.headers.get("x-forwarded-for", "")
        parts = [p.strip() for p in xff.split(",") if p.strip()]
        if parts:
            return parts[-1]
    return peer


def is_https(request):
    peer = request.client.host if request.client else ""
    if peer in TRUSTED_PROXIES and request.headers.get("x-forwarded-proto", "").lower() == "https":
        return True
    return request.url.scheme == "https"


def locked_for(ip, now=None):
    """还要锁多少秒（0 表示没锁）。"""
    now = now or time.time()
    with _lock:
        q = _fails[ip]
        while q and now - q[0] > FAIL_WINDOW:
            q.popleft()
        if len(q) >= FAIL_LIMIT:
            return int(FAIL_WINDOW - (now - q[0])) + 1
    return 0


def record_failure(ip, now=None):
    with _lock:
        _fails[ip].append(now or time.time())


def clear_failures(ip):
    with _lock:
        _fails.pop(ip, None)
