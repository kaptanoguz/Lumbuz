"""Site password for online mode (LUMBUZ_PASSWORD). Without the right cookie nothing but the login page is served."""
import hashlib
import hmac
import html
import os
import secrets
import threading
import time
from urllib.parse import quote

from flask import Response, jsonify, redirect, request

from .config import ADMIN_PASSWORD, DATA_DIR, PASSWORD, PUBLIC

COOKIE = 'lz_auth'
ADMIN_COOKIE = 'lz_admin'
MAX_AGE = 365 * 86400
OPEN_PATHS = ('/login', '/logout', '/favicon.ico')
OPEN_PREFIXES = ('/static/',)
MAX_FAILS = 10          # wrong tries per address ...
FAIL_WINDOW = 15 * 60   # ... within this many seconds, then wait

_fails = {}
_lock = threading.Lock()


def enabled():
    return PUBLIC and (bool(PASSWORD) or _admin_ok())


def _key():
    path = os.path.join(DATA_DIR, 'auth_key')
    try:
        with open(path, 'rb') as f:
            key = f.read()
        if len(key) >= 32:
            return key
    except OSError:
        pass
    key = secrets.token_bytes(32)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, 'wb') as f:
        f.write(key)
    return key


_token = None


def token():
    """Cookie value: changes when the password changes, so old devices have to log in again."""
    global _token
    if _token is None:
        _token = hmac.new(_key(), PASSWORD.encode(), hashlib.sha256).hexdigest()
    return _token


def logged_in():
    return hmac.compare_digest(request.cookies.get(COOKIE, ''), token())


def _admin_ok():
    return PUBLIC and bool(ADMIN_PASSWORD) and ADMIN_PASSWORD != PASSWORD


def admin_token():
    """Admin cookie value; changes when the admin password changes."""
    return hmac.new(_key(), b'admin:' + ADMIN_PASSWORD.encode(), hashlib.sha256).hexdigest()


def is_admin():
    """Signed in with the admin password (LUMBUZ_ADMIN_PASSWORD)."""
    return _admin_ok() and hmac.compare_digest(request.cookies.get(ADMIN_COOKIE, ''), admin_token())


def _client():
    from .activity import client_ip
    return client_ip(request, PUBLIC)


def _locked(ip):
    now = time.time()
    with _lock:
        tries = [t for t in _fails.get(ip, []) if now - t < FAIL_WINDOW]
        _fails[ip] = tries
        return len(tries) >= MAX_FAILS


def _fail(ip):
    with _lock:
        _fails.setdefault(ip, []).append(time.time())
        if len(_fails) > 10000:
            _fails.clear()


def _safe_next(n):
    return n if n and n.startswith('/') and not n.startswith('//') and '\\' not in n else '/'


def check():
    """before_request hook: None lets the request through."""
    if request.remote_addr in ('127.0.0.1', '::1') and request.path in ('/api/scan', '/api/rescan'):
        return None
    if not enabled() or request.path in OPEN_PATHS or request.path.startswith(OPEN_PREFIXES) or logged_in():
        return None
    if request.path.startswith('/api/'):
        return jsonify({'error': 'login'}), 401
    if request.method != 'GET' or request.path != '/':
        return Response('Giriş gerekli / Login required', 401, mimetype='text/plain')
    full = request.full_path.rstrip('?')
    return redirect('/login' + ('?next=' + quote(full) if full != '/' else ''))


_TEXT = {
    'tr': ('Şifre', 'Giriş', 'Şifre yanlış.', 'Çok fazla deneme. 15 dakika sonra tekrar dene.'),
    'en': ('Password', 'Sign in', 'Wrong password.', 'Too many tries. Try again in 15 minutes.'),
}


def _page(msg=''):
    lang = 'en' if request.cookies.get('hf_lang') == 'en' else 'tr'
    label, button = _TEXT[lang][:2]
    nxt = html.escape(_safe_next(request.values.get('next')), quote=True)
    err = f'<p class="err">{html.escape(msg)}</p>' if msg else ''
    return f'''<!doctype html><html lang="{lang}"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Lumbuz</title>
<link rel="icon" href="/static/icon.svg"><style>
body{{margin:0;min-height:100vh;display:flex;align-items:center;justify-content:center;background:#0b0b0f;
color:#f2f2f2;font:18px system-ui,-apple-system,Segoe UI,Roboto,sans-serif}}
form{{width:min(380px,calc(100vw - 32px));display:flex;flex-direction:column;gap:16px;text-align:center}}
img{{width:72px;height:72px;margin:0 auto}}h1{{margin:0;font-size:28px}}
input,button{{font:inherit;padding:14px 16px;border-radius:12px;border:2px solid #333;background:#16161d;color:inherit}}
input:focus{{outline:none;border-color:#fff}}
button{{background:#fff;color:#000;border-color:#fff;font-weight:600;cursor:pointer}}
button:focus{{outline:3px solid #888;outline-offset:3px}}.err{{color:#ff6b6b;margin:0}}
</style></head><body><form method="post" action="/login">
<img src="/static/icon.svg" alt=""><h1>Lumbuz</h1>{err}
<input type="password" name="password" placeholder="{label}" aria-label="{label}" autocomplete="current-password" autofocus required>
<input type="hidden" name="next" value="{nxt}"><button type="submit">{button}</button>
</form></body></html>'''


def login():
    if not enabled():
        return redirect('/')
    if request.method == 'GET':
        return _page()
    lang = 'en' if request.cookies.get('hf_lang') == 'en' else 'tr'
    ip = _client()
    if _locked(ip):
        return _page(_TEXT[lang][3]), 429
    given = request.form.get('password', '').encode()
    admin = _admin_ok() and hmac.compare_digest(given, ADMIN_PASSWORD.encode())
    if not admin and not (PASSWORD and hmac.compare_digest(given, PASSWORD.encode())):
        _fail(ip)
        time.sleep(1)
        return _page(_TEXT[lang][2]), 401
    resp = redirect(_safe_next(request.form.get('next')))
    secure = request.is_secure or request.headers.get('X-Forwarded-Proto') == 'https'
    resp.set_cookie(COOKIE, token(), max_age=MAX_AGE, httponly=True, samesite='Lax', secure=secure)
    if admin:
        resp.set_cookie(ADMIN_COOKIE, admin_token(), max_age=MAX_AGE, httponly=True, samesite='Lax', secure=secure)
    else:
        resp.delete_cookie(ADMIN_COOKIE)
    return resp


def logout():
    resp = redirect('/login' if enabled() else '/')
    resp.delete_cookie(COOKIE)
    resp.delete_cookie(ADMIN_COOKIE)
    return resp
