"""Data layer: config, history, DeepSeek balance, ChatGPT/Codex quota.

Everything here is blocking; the UI calls it from a worker thread.
"""
from __future__ import annotations

import base64
import json
import os
import sys
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

import requests

ROOT = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
CONFIG_PATH = DATA_DIR / "config.json"
HISTORY_PATH = DATA_DIR / "history.jsonl"
LAST_PATH = DATA_DIR / "last_snapshot.json"

DEFAULTS: dict = {
    "deepseek_key": "",
    "codex_access_token": "",
    "codex_account_id": "",
    "openai_admin_key": "",
    "openai_budget_usd": 20.0,
    "refresh_seconds": 300,
    "adaptive_color": True,
    "topmost": True,
    "auto_hide_fullscreen": True,
    "autostart": False,
    "hotkey": "Ctrl+Alt+Q",
    "pos": None,
    "collapsed": False,
    "daily_token_budget": 0,
    "opacity_hidden": 0.9,
}

CODEX_HOME = Path(os.environ.get("CODEX_HOME") or (Path.home() / ".codex"))
CODEX_AUTH = CODEX_HOME / "auth.json"
WHAM_URL = "https://chatgpt.com/backend-api/wham/usage"
OAUTH_TOKEN_URL = "https://auth.openai.com/oauth/token"
CLIENT_ID = "app_EMoamEEZ73f0CkXaXp7hrann"  # codex CLI public client id
USER_AGENT = "codex_cli_rs/0.42.0 (quota-hud)"


# --------------------------------------------------------------------------- config


class Config:
    def __init__(self) -> None:
        self.data = dict(DEFAULTS)
        self.load()

    def load(self) -> None:
        try:
            raw = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                self.data.update({k: v for k, v in raw.items() if k in DEFAULTS or k == "pos"})
        except (OSError, ValueError):
            pass

    def save(self) -> None:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        tmp = CONFIG_PATH.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.data, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, CONFIG_PATH)

    def get(self, key, default=None):
        return self.data.get(key, DEFAULTS.get(key, default))

    def set(self, key, value) -> None:
        self.data[key] = value

    def __getitem__(self, key):
        return self.get(key)


# -------------------------------------------------------------------------- history


class History:
    """A tiny jsonl time series so the widget can draw real curves."""

    def __init__(self, max_age_days: int = 14) -> None:
        self.max_age = max_age_days
        self.rows: list[dict] = []
        self._load()

    def _load(self) -> None:
        cutoff = time.time() - self.max_age * 86400
        rows: list[dict] = []
        try:
            with HISTORY_PATH.open("r", encoding="utf-8") as fh:
                for line in fh:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        row = json.loads(line)
                    except ValueError:
                        continue
                    if isinstance(row, dict) and row.get("ts", 0) >= cutoff:
                        rows.append(row)
        except OSError:
            pass
        self.rows = rows

    def add(self, snapshot: dict) -> None:
        ds = snapshot.get("deepseek") or {}
        codex = snapshot.get("codex") or {}
        row = {
            "ts": int(snapshot.get("ts") or time.time()),
            "ds": ds.get("total") if ds.get("ok") else None,
            "p1": (codex.get("primary") or {}).get("used") if codex.get("ok") else None,
            "p2": (codex.get("secondary") or {}).get("used") if codex.get("ok") else None,
        }
        if not any(row.get(k) is not None for k in ("ds", "p1", "p2")):
            return
        self.rows.append(row)
        try:
            DATA_DIR.mkdir(parents=True, exist_ok=True)
            with HISTORY_PATH.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(row, ensure_ascii=False) + "\n")
        except OSError:
            pass

    def series(self, key: str, hours: float = 24) -> list[tuple[float, float]]:
        cutoff = time.time() - hours * 3600
        out = []
        for row in self.rows:
            v = row.get(key)
            if v is None or row.get("ts", 0) < cutoff:
                continue
            out.append((float(row["ts"]), float(v)))
        return out

    def day_start_value(self, key: str) -> float | None:
        today = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
        vals = [r[key] for r in self.rows if r.get("ts", 0) >= today and r.get(key) is not None]
        return float(vals[0]) if vals else None


# ---------------------------------------------------------------------- networking


def proxy_map() -> dict | None:
    """Fall back to the Windows system proxy when no proxy env var is set."""
    for key in ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy"):
        if os.environ.get(key):
            return None  # requests handles it through trust_env
    try:
        import winreg

        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Internet Settings",
        ) as hkey:
            enabled, _ = winreg.QueryValueEx(hkey, "ProxyEnable")
            if not enabled:
                return None
            server, _ = winreg.QueryValueEx(hkey, "ProxyServer")
    except OSError:
        return None
    if not server:
        return None
    if "=" in server:
        parts = dict(p.split("=", 1) for p in server.split(";") if "=" in p)
        server = parts.get("https") or parts.get("http") or next(iter(parts.values()))
    if not server.startswith("http"):
        server = "http://" + server
    return {"http": server, "https": server}


def _get_json(url: str, headers: dict, timeout: int = 15) -> dict:
    resp = requests.get(
        url, headers=headers, timeout=(7, timeout), proxies=proxy_map(), allow_redirects=True
    )
    resp.raise_for_status()
    return resp.json()


# ------------------------------------------------------------------------- deepseek


def fetch_deepseek(key: str) -> dict:
    if not key:
        return {"ok": False, "error": "未配置 Key", "need_key": True}
    try:
        raw = _get_json(
            "https://api.deepseek.com/user/balance",
            {"Authorization": f"Bearer {key}", "Accept": "application/json"},
        )
    except requests.HTTPError as exc:
        code = getattr(exc.response, "status_code", 0)
        msg = "Key 无效或已失效" if code in (401, 403) else f"接口错误 {code}"
        return {"ok": False, "error": msg}
    except requests.RequestException:
        return {"ok": False, "error": "网络连接失败"}

    infos = raw.get("balance_infos") or []
    info = next((i for i in infos if i.get("currency") == "CNY"), infos[0] if infos else {})
    try:
        total = float(info.get("total_balance") or 0)
        granted = float(info.get("granted_balance") or 0)
        topped = float(info.get("topped_up_balance") or 0)
    except (TypeError, ValueError):
        return {"ok": False, "error": "返回格式异常"}
    return {
        "ok": True,
        "available": bool(raw.get("is_available", True)),
        "currency": info.get("currency") or "CNY",
        "total": total,
        "granted": granted,
        "topped": topped,
    }


# ---------------------------------------------------------------- codex / chatgpt


def _jwt_claims(token: str) -> dict:
    try:
        body = token.split(".")[1]
        body += "=" * (-len(body) % 4)
        return json.loads(base64.urlsafe_b64decode(body))
    except Exception:
        return {}


def _read_codex_auth() -> dict:
    """Read ~/.codex/auth.json (written by Codex CLI / app). Never logged."""
    try:
        raw = json.loads(CODEX_AUTH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    tokens = raw.get("tokens") or {}
    out = {
        "access": tokens.get("access_token") or "",
        "refresh": tokens.get("refresh_token") or "",
        "account_id": tokens.get("account_id") or raw.get("account_id") or "",
        "api_key": raw.get("OPENAI_API_KEY") or "",
        "mode": raw.get("auth_mode") or "",
    }
    claims = _jwt_claims(out["access"])
    out["exp"] = int(claims.get("exp") or 0)
    out["email"] = claims.get("email") or ""
    if not out["account_id"]:
        auth = claims.get("https://api.openai.com/auth") or {}
        out["account_id"] = auth.get("chatgpt_account_id") or ""
    return out


_refresh_lock = threading.Lock()
_refreshed: dict = {}


def _refresh_access(refresh_token: str) -> dict:
    if not refresh_token:
        return {}
    with _refresh_lock:
        cached = _refreshed.get(refresh_token)
        if cached and cached.get("at", 0) + 3000 > time.time():
            return cached
    try:
        resp = requests.post(
            OAUTH_TOKEN_URL,
            json={
                "client_id": CLIENT_ID,
                "grant_type": "refresh_token",
                "refresh_token": refresh_token,
                "scope": "openid profile email",
            },
            timeout=15,
            proxies=proxy_map(),
        )
        resp.raise_for_status()
        payload = resp.json()
    except (requests.RequestException, ValueError):
        return {}
    access = payload.get("access_token") or ""
    if not access:
        return {}
    result = {
        "access": access,
        "refresh": payload.get("refresh_token") or refresh_token,
        "at": time.time(),
    }
    _refreshed[refresh_token] = result
    return result


def _num(value, default=None):
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _walk(obj):
    if isinstance(obj, dict):
        yield obj
        for v in obj.values():
            yield from _walk(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from _walk(v)


def _window(block: dict) -> dict | None:
    if not isinstance(block, dict):
        return None
    used = None
    for key in ("used_percent", "used_pct", "usedPercentage", "usage_percent"):
        if key in block:
            used = _num(block.get(key))
            break
    if used is None:
        return None
    secs = None
    for key in ("limit_window_seconds", "window_seconds", "window_minutes"):
        if key in block and block[key] is not None:
            v = _num(block[key])
            if v is not None:
                secs = v * 60 if key == "window_minutes" else v
            break
    reset_at = None
    for key in ("reset_at", "resets_at", "reset_time", "resetsAt"):
        v = _num(block.get(key))
        if v:
            reset_at = v
            break
    if reset_at is None:
        rel = _num(block.get("resets_in_seconds"))
        if rel:
            reset_at = time.time() + rel
    return {"used": max(0.0, min(100.0, used)), "window_seconds": secs, "reset_at": reset_at}


def parse_wham_usage(raw: dict) -> dict:
    """Tolerant parser: the private endpoint shape changes every few releases."""
    primary = secondary = None
    for node in _walk(raw):
        if primary is None:
            for key in ("primary", "primary_window", "primaryWindow"):
                if isinstance(node.get(key), dict):
                    primary = _window(node[key])
                    if primary:
                        break
        if secondary is None:
            for key in ("secondary", "secondary_window", "secondaryWindow"):
                if isinstance(node.get(key), dict):
                    secondary = _window(node[key])
                    if secondary:
                        break
        if primary and secondary:
            break

    plan = ""
    credits = None
    reached = False
    for node in _walk(raw):
        if not plan:
            for key in ("plan_type", "plan", "planType"):
                if isinstance(node.get(key), str) and node[key]:
                    plan = node[key]
                    break
        if credits is None and isinstance(node.get("credits"), dict):
            c = node["credits"]
            if c.get("unlimited"):
                credits = "无限"
            else:
                bal = _num(c.get("balance"))
                if bal is not None:
                    credits = f"{bal:.0f}"
        if node.get("limit_reached") or node.get("rate_limit_reached"):
            reached = True

    if not primary and not secondary:
        return {"ok": False, "error": "接口未返回额度数据"}
    return {
        "ok": True,
        "mode": "oauth",
        "primary": primary,
        "secondary": secondary,
        "plan": plan,
        "credits": credits,
        "limit_reached": reached,
    }


_session_stats_cache: dict[str, tuple[float, float, int]] = {}
_stats_lock = threading.Lock()


def local_session_stats(day: datetime | None = None) -> dict:
    """Sum today's token usage from Codex rollout files (no credentials needed)."""
    day = day or datetime.now()
    folder = CODEX_HOME / "sessions" / f"{day.year:04d}" / f"{day.month:02d}" / f"{day.day:02d}"
    tokens = 0
    sessions = 0
    latest = 0.0
    try:
        files = sorted(folder.glob("*.jsonl"))
    except OSError:
        files = []
    for path in files:
        try:
            st = path.stat()
        except OSError:
            continue
        key = str(path)
        with _stats_lock:
            cached = _session_stats_cache.get(key)
        if cached and cached[0] == st.st_mtime and cached[1] == st.st_size:
            total = cached[2]
        else:
            total = 0
            try:
                with path.open("r", encoding="utf-8", errors="ignore") as fh:
                    for line in fh:
                        if '"token_count"' not in line:
                            continue
                        try:
                            evt = json.loads(line)
                        except ValueError:
                            continue
                        info = ((evt.get("payload") or {}).get("info") or {})
                        usage = info.get("total_token_usage") or {}
                        value = _num(usage.get("total_tokens"))
                        if value:
                            total = int(value)
            except OSError:
                continue
            with _stats_lock:
                _session_stats_cache[key] = (st.st_mtime, st.st_size, total)
        if total:
            tokens += total
            sessions += 1
        latest = max(latest, st.st_mtime)
    return {"tokens": tokens, "sessions": sessions, "latest": latest}


def fetch_codex(cfg: Config) -> dict:
    access = (cfg.get("codex_access_token") or "").strip()
    account = (cfg.get("codex_account_id") or "").strip()
    source = "manual"

    if not access:
        auth = _read_codex_auth()
        access = auth.get("access") or ""
        account = account or auth.get("account_id") or ""
        source = "codex"
        if access and auth.get("exp", 0) and auth["exp"] < time.time() + 120:
            refreshed = _refresh_access(auth.get("refresh") or "")
            if refreshed.get("access"):
                access = refreshed["access"]
                source = "codex-refresh"

    if access:
        headers = {
            "Authorization": f"Bearer {access}",
            "Accept": "application/json",
            "User-Agent": USER_AGENT,
            "originator": "codex_cli_rs",
        }
        if account:
            headers["chatgpt-account-id"] = account
        try:
            raw = _get_json(WHAM_URL, headers)
        except requests.HTTPError as exc:
            code = getattr(exc.response, "status_code", 0)
            if code in (401, 403):
                return {
                    "ok": False,
                    "mode": "oauth-expired",
                    "error": "登录已过期",
                    "hint": "在 Codex 里重新登录 ChatGPT",
                }
            return {"ok": False, "mode": "oauth", "error": f"接口错误 {code}"}
        except requests.RequestException:
            return {"ok": False, "mode": "oauth", "error": "网络连接失败"}
        parsed = parse_wham_usage(raw)
        parsed["source"] = source
        if parsed.get("ok"):
            return parsed
        return {"ok": False, "mode": "oauth", "error": parsed.get("error", "无数据")}

    if cfg.get("openai_admin_key"):
        return _fetch_openai_costs(cfg)

    local = local_session_stats()
    budget = _num(cfg.get("daily_token_budget")) or 0
    return {
        "ok": False,
        "mode": "local",
        "error": "未连接 ChatGPT",
        "hint": "在 Codex 登录后可显示额度",
        "local": local,
        "budget": budget,
    }


def _fetch_openai_costs(cfg: Config) -> dict:
    start = datetime.now().replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    try:
        resp = requests.get(
            "https://api.openai.com/v1/organization/costs",
            headers={"Authorization": f"Bearer {cfg.get('openai_admin_key')}"},
            params={"start_time": int(start.timestamp()), "bucket_width": "1d", "limit": 31},
            timeout=(7, 20),
            proxies=proxy_map(),
        )
        resp.raise_for_status()
        payload = resp.json()
    except requests.HTTPError as exc:
        code = getattr(exc.response, "status_code", 0)
        return {"ok": False, "mode": "admin", "error": f"Key 无效 ({code})" if code in (401, 403) else f"接口错误 {code}"}
    except (requests.RequestException, ValueError):
        return {"ok": False, "mode": "admin", "error": "网络连接失败"}

    total = 0.0
    for bucket in payload.get("data") or []:
        for item in bucket.get("results") or []:
            total += _num((item.get("amount") or {}).get("value")) or 0.0
    budget = _num(cfg.get("openai_budget_usd")) or 0
    return {
        "ok": True,
        "mode": "admin",
        "spend": total,
        "budget": budget,
        "currency": "USD",
        "local": local_session_stats(),
    }


# ------------------------------------------------------------------------ snapshot


def load_last_snapshot() -> dict | None:
    try:
        return json.loads(LAST_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def save_last_snapshot(snapshot: dict) -> None:
    try:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        LAST_PATH.write_text(json.dumps(snapshot, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass


def collect(cfg: Config) -> dict:
    snapshot = {"ts": time.time()}
    try:
        snapshot["deepseek"] = fetch_deepseek((cfg.get("deepseek_key") or "").strip())
    except Exception as exc:  # never let one source kill the refresh
        snapshot["deepseek"] = {"ok": False, "error": f"异常: {type(exc).__name__}"}
    try:
        snapshot["codex"] = fetch_codex(cfg)
    except Exception as exc:
        snapshot["codex"] = {"ok": False, "mode": "error", "error": f"异常: {type(exc).__name__}"}
    if "local" not in snapshot["codex"]:
        try:
            snapshot["codex"]["local"] = local_session_stats()
        except Exception:
            pass
    return snapshot
