"""Agentastic provider — real signed-in account, guest fallback for free models.

When an Agentastic account login is present (env token, the Agentastic CLI's
``~/.config/agentastic/config/auth.json`` or ctx's own saved account), requests
use that real signed-in token.  When no login exists, only the anonymous guest
path is used: a guest Supabase session is created/refreshed and cached in
``~/.ctx/agentastic_guest.json``.

No Agentastic CLI is required: the public Supabase anon key is discovered from
Agentastic's own signup bundle (or supplied through ``AGENTASTIC_ANON_KEY``).
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import json
import logging
import os
import platform
import re
import threading
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urljoin

from ctx.ai.oauth._fetch import model, run_in_thread
from ctx.core.paths import get_config_dir

logger = logging.getLogger(__name__)

AGENTASTIC_API_BASE = os.getenv("AGENTASTIC_API_BASE_URL", "https://api.agentastic.ai/v1").rstrip(
    "/"
)
# auth.agentastic.ai is Agentastic's Supabase proxy; the direct Supabase
# project endpoint is kept as a fallback for when the proxy is unavailable.
_DEFAULT_AUTH_BASE = os.getenv(
    "AGENTASTIC_AUTH_BASE_URL", "https://auth.agentastic.ai/auth/v1"
).rstrip("/")
_SUPABASE_AUTH_BASE = "https://adaijvewrnllbvuilavg.supabase.co/auth/v1"
_SIGNUP_PAGE = os.getenv("AGENTASTIC_SIGNUP_PAGE", "https://agentastic.com/signup")

_REQUEST_TIMEOUT = 20.0
# Wall-clock budget for one whole auth chain (discovery + every fallback base),
# so a slow or blackholed proxy cannot stack one timeout per hop.
_AUTH_CHAIN_DEADLINE = 12.0
# After a failed anon-key discovery, do not pay the network cost again for a while.
_ANON_DISCOVERY_COOLDOWN = 60.0
_REFRESH_BUFFER_MS = 60_000
_RETRY_GRACE_MS = 5 * 60_000
_AUTH_FILENAME = "agentastic_auth.json"
_GUEST_FILENAME = "agentastic_guest.json"
_ANON_JWT_RE = re.compile(
    r"eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]{43}"
)

_anon_key_cache: str | None = None
_installation_id: str | None = None
# Serializes refresh/login so concurrent callers do not race the rotating
# Supabase refresh token (the loser would get invalid_grant and wipe the store).
_refresh_lock = threading.RLock()
_anon_discovery_error: str | None = None
_anon_discovery_retry_at: float = 0.0


@dataclass
class AgentasticCredentials:
    access: str
    refresh: str
    expires: int
    user_id: str | None = None
    email: str | None = None
    is_guest: bool = True
    anon_key: str | None = None
    metadata: dict[str, Any] | None = None

    @property
    def message(self) -> str:
        if self.is_guest:
            return "guest session ready (free models)"
        return "signed in with Agentastic account"


def agentastic_user_agent() -> str:
    override = os.getenv("AGENTASTIC_USER_AGENT", "").strip()
    if override:
        return override
    os_name = ""
    try:
        for line in Path("/etc/os-release").read_text(encoding="utf-8").splitlines():
            if line.startswith("PRETTY_NAME="):
                os_name = line.split("=", 1)[1].strip().strip('"')
                break
    except OSError:
        pass
    if not os_name:
        os_name = f"{platform.system()} {platform.release()}".strip()
    arch = platform.machine() or "x86_64"
    return (
        f"agentastic_exec/0.28.0 ({os_name}; {arch}) "
        "vscode/1.152.0-insider (agentastic_exec; 0.28.0)"
    )


def get_agentastic_auth_path() -> Path:
    return get_config_dir() / _AUTH_FILENAME


def get_agentastic_guest_path() -> Path:
    return get_config_dir() / _GUEST_FILENAME


def get_agentastic_native_auth_path() -> Path:
    override = os.getenv("AGENTASTIC_AUTH_FILE", "").strip()
    if override:
        return Path(override).expanduser()
    xdg = os.environ.get("XDG_CONFIG_HOME", "").strip()
    base = Path(xdg) if xdg and Path(xdg).is_absolute() else Path.home() / ".config"
    return base / "agentastic" / "config" / "auth.json"


def _read_credentials_file(path: Path) -> AgentasticCredentials | None:
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        refresh = data.get("refresh")
        access = data.get("access")
        if not isinstance(access, str) or not isinstance(refresh, str):
            return None
        metadata = data.get("metadata")
        return AgentasticCredentials(
            access=access,
            refresh=refresh,
            expires=int(data.get("expires", 0) or 0),
            user_id=data.get("user_id"),
            email=data.get("email"),
            is_guest=bool(data.get("is_guest", True)),
            anon_key=data.get("anon_key"),
            metadata=metadata if isinstance(metadata, dict) else None,
        )
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, TypeError, ValueError):
        return None


def load_agentastic_credentials() -> AgentasticCredentials | None:
    """Saved ctx account credentials (not the anonymous guest session)."""
    return _read_credentials_file(get_agentastic_auth_path())


def load_agentastic_guest_credentials() -> AgentasticCredentials | None:
    return _read_credentials_file(get_agentastic_guest_path())


def _expires_from_value(
    value: Any, token: str | None = None, default_ms: int | None = None
) -> int:
    if isinstance(value, (int, float)) and value > 0:
        return int(value * 1000) if value < 1e12 else int(value)
    if isinstance(value, str):
        try:
            number = float(value)
            return int(number * 1000) if number < 1e12 else int(number)
        except ValueError:
            pass
    if token:
        claims = _decode_jwt_payload(token)
        exp = claims.get("exp") if claims else None
        if isinstance(exp, (int, float)) and exp > 0:
            return int(exp * 1000) if exp < 1e12 else int(exp)
    if default_ms is not None:
        return default_ms
    return int(time.time() * 1000) + 3600 * 1000


def load_native_agentastic_credentials() -> AgentasticCredentials | None:
    """Read the real account login saved by the Agentastic CLI."""
    path = get_agentastic_native_auth_path()
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    if not isinstance(data, dict):
        return None
    tokens = data.get("tokens")
    if not isinstance(tokens, dict):
        return None
    access = tokens.get("access_token")
    if not isinstance(access, str) or not access:
        return None
    refresh = tokens.get("refresh_token")
    refresh = refresh if isinstance(refresh, str) else ""
    user = data.get("user") if isinstance(data.get("user"), dict) else {}
    claims = _decode_jwt_payload(access) or {}
    expires = _expires_from_value(tokens.get("expires_at") or tokens.get("expires"), access)
    is_anonymous = user.get("is_anonymous")
    if is_anonymous is None:
        is_anonymous = claims.get("is_anonymous")
    if is_anonymous is None:
        is_anonymous = user.get("account_kind") != "signed_in"
    return AgentasticCredentials(
        access=access,
        refresh=refresh,
        expires=expires,
        user_id=user.get("id") or claims.get("sub"),
        email=user.get("email") or claims.get("email"),
        is_guest=bool(is_anonymous),
        anon_key=None,
        metadata={"source": "native", "path": str(path)},
    )


def _update_native_auth_file(creds: AgentasticCredentials) -> None:
    metadata = creds.metadata or {}
    if metadata.get("source") != "native":
        return
    raw_path = metadata.get("path")
    if not isinstance(raw_path, str) or not raw_path:
        return
    path = Path(raw_path)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        tokens = data.get("tokens")
        if not isinstance(tokens, dict):
            return
        tokens["access_token"] = creds.access
        if creds.refresh:
            tokens["refresh_token"] = creds.refresh
        tokens["expires_at"] = int(creds.expires / 1000)
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
        with contextlib.suppress(OSError):
            tmp.chmod(0o600)
        tmp.replace(path)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, TypeError, ValueError):
        logger.debug("failed to update native Agentastic auth file", exc_info=True)


def save_agentastic_credentials(creds: AgentasticCredentials) -> None:
    path = get_agentastic_guest_path() if creds.is_guest else get_agentastic_auth_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    data = {
        "access": creds.access,
        "refresh": creds.refresh,
        "expires": creds.expires,
        "user_id": creds.user_id,
        "email": creds.email,
        "is_guest": creds.is_guest,
        "anon_key": creds.anon_key,
        "metadata": creds.metadata,
    }
    data = {k: v for k, v in data.items() if v is not None}
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    with contextlib.suppress(OSError):
        tmp.chmod(0o600)
    tmp.replace(path)
    with contextlib.suppress(OSError):
        path.chmod(0o600)


def clear_agentastic_credentials() -> None:
    for path in (get_agentastic_auth_path(), get_agentastic_guest_path()):
        if path.exists():
            with contextlib.suppress(OSError):
                path.unlink()


def _load_real_credentials() -> AgentasticCredentials | None:
    native = load_native_agentastic_credentials()
    if native is not None and not native.is_guest:
        ctx_creds = load_agentastic_credentials()
        if (
            ctx_creds is not None
            and not ctx_creds.is_guest
            and ctx_creds.user_id == native.user_id
            and ctx_creds.expires > native.expires
        ):
            return ctx_creds
        return native
    ctx_creds = load_agentastic_credentials()
    if ctx_creds is not None and not ctx_creds.is_guest:
        return ctx_creds
    return None


def is_agentastic_logged_in() -> bool:
    if _env_token():
        return True
    return _load_real_credentials() is not None


def _auth_bases() -> list[str]:
    override = os.getenv("AGENTASTIC_AUTH_BASE_URL", "").strip()
    if override:
        return [override.rstrip("/")]
    bases = [_DEFAULT_AUTH_BASE]
    if _SUPABASE_AUTH_BASE not in bases:
        bases.append(_SUPABASE_AUTH_BASE)
    return bases


def _decode_jwt_payload(token: str) -> dict[str, Any] | None:
    try:
        parts = token.split(".")
        if len(parts) != 3:
            return None
        payload = parts[1] + "=" * (-len(parts[1]) % 4)
        decoded = base64.urlsafe_b64decode(payload.encode()).decode()
        claims = json.loads(decoded)
        return claims if isinstance(claims, dict) else None
    except Exception:  # noqa: BLE001
        return None


class _Deadline:
    """A single wall-clock budget shared by every HTTP attempt in one chain."""

    def __init__(self, budget: float | None = None) -> None:
        seconds = _AUTH_CHAIN_DEADLINE if budget is None else budget
        self._end = time.monotonic() + seconds

    def remaining(self) -> float:
        return self._end - time.monotonic()

    def expired(self) -> bool:
        return self.remaining() <= 0

    def timeout(self) -> float:
        left = self.remaining()
        if left <= 0:
            raise TimeoutError("Agentastic auth deadline exceeded")
        return min(_REQUEST_TIMEOUT, left)


async def _http_request_async(
    url: str,
    *,
    method: str = "GET",
    payload: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    timeout: float | None = None,
) -> tuple[int, str]:
    import aiohttp

    request_headers = {"User-Agent": agentastic_user_agent(), "Accept": "application/json"}
    if payload is not None:
        request_headers["Content-Type"] = "application/json"
    if headers:
        request_headers.update(headers)
    total = _REQUEST_TIMEOUT if timeout is None else timeout
    async with (
        aiohttp.ClientSession() as session,
        session.request(
            method,
            url,
            data=json.dumps(payload).encode() if payload is not None else None,
            headers=request_headers,
            timeout=aiohttp.ClientTimeout(total=total),
        ) as response,
    ):
        return response.status, await response.text()


def _known_anon_key() -> str | None:
    """Anon key already on hand: env, memory, or a previously saved session."""
    if _anon_key_cache:
        return _anon_key_cache
    env_key = os.getenv("AGENTASTIC_ANON_KEY", "").strip()
    if env_key:
        return env_key
    for creds in (load_agentastic_credentials(), load_agentastic_guest_credentials()):
        if creds is not None and creds.anon_key:
            return creds.anon_key
    return None


def _anon_discovery_retrying() -> bool:
    return _anon_discovery_error is not None and time.monotonic() < _anon_discovery_retry_at


async def _scan_signup_bundle(deadline: _Deadline) -> str:
    status, page = await _http_request_async(_SIGNUP_PAGE, timeout=deadline.timeout())
    if status >= 400:
        raise RuntimeError(f"HTTP {status}")
    for match in _ANON_JWT_RE.finditer(page):
        claims = _decode_jwt_payload(match.group(0))
        if claims and claims.get("role") == "anon" and claims.get("iss") == "supabase":
            return match.group(0)
    scripts = sorted(set(re.findall(r"/_next/static/[^\"']+?\.js", page)))
    for path in scripts:
        if deadline.expired():
            raise TimeoutError("Agentastic auth deadline exceeded while scanning signup scripts")
        script_url = urljoin(_SIGNUP_PAGE, path)
        try:
            script_status, script = await _http_request_async(
                script_url, timeout=deadline.timeout()
            )
        except Exception:
            logger.debug("Agentastic signup script fetch failed: %s", script_url, exc_info=True)
            continue
        if script_status >= 400:
            continue
        for match in _ANON_JWT_RE.finditer(script):
            claims = _decode_jwt_payload(match.group(0))
            if claims and claims.get("role") == "anon" and claims.get("iss") == "supabase":
                return match.group(0)
    raise RuntimeError(
        "Agentastic public Supabase anon key was not found in the signup bundle. "
        "Set AGENTASTIC_ANON_KEY to the public anon key."
    )


async def _discover_anon_key(deadline: _Deadline | None = None) -> str:
    global _anon_key_cache, _anon_discovery_error, _anon_discovery_retry_at
    known = _known_anon_key()
    if known:
        _anon_key_cache = known
        return known
    if _anon_discovery_retrying():
        raise RuntimeError(
            "Skipping Agentastic anon key discovery after a recent failure: "
            f"{_anon_discovery_error}. Set AGENTASTIC_ANON_KEY to the public anon key."
        )
    budget = deadline or _Deadline()
    try:
        key = await _scan_signup_bundle(budget)
    except Exception as exc:
        _anon_discovery_error = str(exc)
        _anon_discovery_retry_at = time.monotonic() + _ANON_DISCOVERY_COOLDOWN
        raise RuntimeError(
            f"Could not discover the Agentastic public Supabase anon key: {exc}. "
            "Set AGENTASTIC_ANON_KEY to the public anon key to skip discovery."
        ) from exc
    _anon_key_cache = key
    _anon_discovery_error = None
    return key


def discover_anon_key(*, deadline: _Deadline | None = None) -> str:
    """Return the public Supabase anon key Agentastic ships in its web bundle."""
    return run_in_thread(lambda: _discover_anon_key(deadline))


def _apikey_headers(anon_key: str) -> dict[str, str]:
    return {"apikey": anon_key, "Authorization": f"Bearer {anon_key}"}


def _expires_ms(data: dict[str, Any]) -> int:
    now_ms = int(time.time() * 1000)
    expires_at = data.get("expires_at")
    if isinstance(expires_at, (int, float)) and expires_at > 0:
        return int(expires_at * 1000) if expires_at < 1e12 else int(expires_at)
    expires_in = data.get("expires_in")
    if isinstance(expires_in, (int, float)) and expires_in > 0:
        return now_ms + int(expires_in * 1000)
    return now_ms + 3600 * 1000


def _credentials_from_response(
    data: dict[str, Any], *, anon_key: str, previous: AgentasticCredentials | None = None
) -> AgentasticCredentials:
    access = data.get("access_token")
    refresh = data.get("refresh_token")
    if not isinstance(access, str) or not access:
        raise RuntimeError("Agentastic auth response missing access_token")
    if not isinstance(refresh, str) or not refresh:
        if previous is not None and previous.refresh:
            refresh = previous.refresh
        else:
            raise RuntimeError("Agentastic auth response missing refresh_token")
    user = data.get("user") if isinstance(data.get("user"), dict) else {}
    metadata = dict(previous.metadata or {}) if previous is not None else {}
    metadata.setdefault("installation_id", get_installation_id())
    return AgentasticCredentials(
        access=access,
        refresh=refresh,
        expires=_expires_ms(data),
        user_id=(user or {}).get("id") or (previous.user_id if previous else None),
        email=(user or {}).get("email") or (previous.email if previous else None),
        is_guest=(
            bool(user.get("is_anonymous", True))
            if user
            else (previous.is_guest if previous else True)
        ),
        anon_key=anon_key,
        metadata=metadata,
    )


def get_installation_id() -> str:
    global _installation_id
    if _installation_id:
        return _installation_id
    env_id = os.getenv("AGENTASTIC_INSTALLATION_ID", "").strip()
    if env_id:
        _installation_id = env_id
        return env_id
    for creds in (load_agentastic_credentials(), load_agentastic_guest_credentials()):
        if creds and creds.metadata:
            stored = creds.metadata.get("installation_id")
            if isinstance(stored, str) and stored:
                _installation_id = stored
                return stored
    _installation_id = str(uuid.uuid4())
    return _installation_id


async def _signup(anon_key: str, *, deadline: _Deadline | None = None) -> AgentasticCredentials:
    budget = deadline or _Deadline()
    payload = {"data": {}, "gotrue_meta_security": {}}
    last_error: Exception | None = None
    for base in _auth_bases():
        if budget.expired():
            last_error = TimeoutError("Agentastic auth deadline exceeded")
            break
        try:
            status, body = await _http_request_async(
                f"{base}/signup",
                method="POST",
                payload=payload,
                headers=_apikey_headers(anon_key),
                timeout=budget.timeout(),
            )
        except TimeoutError as exc:
            last_error = exc
            break
        except Exception as exc:  # noqa: BLE001
            last_error = exc
            continue
        if 200 <= status < 400:
            try:
                data = json.loads(body)
            except json.JSONDecodeError as exc:
                last_error = exc
                continue
            if isinstance(data, dict):
                return _credentials_from_response(data, anon_key=anon_key)
        last_error = RuntimeError(f"signup HTTP {status}: {body[:300]}")
    raise RuntimeError(f"Agentastic guest signup failed: {last_error}")


async def _login_guest_async() -> AgentasticCredentials:
    existing = load_agentastic_guest_credentials()
    if existing is not None and existing.access and not _needs_refresh(existing):
        return existing
    deadline = _Deadline()
    anon_key = (
        existing.anon_key
        if existing is not None and existing.anon_key
        else await _discover_anon_key(deadline)
    )
    creds = await _signup(anon_key, deadline=deadline)
    creds.is_guest = True
    save_agentastic_credentials(creds)
    logger.info("Agentastic guest session created (free models)")
    return creds


def _login_guest_sync() -> AgentasticCredentials:
    with _refresh_lock:
        return run_in_thread(_login_guest_async)


def login(on_user_code: Any | None = None) -> AgentasticCredentials:
    """Use an existing real login when present, otherwise start a guest session."""
    real = _load_real_credentials()
    if real is not None:
        save_agentastic_credentials(real)
        return real
    env_token = _env_token()
    if env_token:
        claims = _decode_jwt_payload(env_token) or {}
        real = AgentasticCredentials(
            access=env_token,
            refresh="",
            expires=_expires_from_value(None, env_token),
            user_id=claims.get("sub"),
            email=claims.get("email"),
            is_guest=bool(claims.get("is_anonymous", False)) if claims else False,
            metadata={"source": "env"},
        )
        save_agentastic_credentials(real)
        return real
    return _login_guest_sync()


agentastic_login = login


def _reload_credentials(creds: AgentasticCredentials) -> AgentasticCredentials:
    """Re-read the store so a concurrent refresh's result is reused."""
    saved = (
        load_agentastic_guest_credentials() if creds.is_guest else load_agentastic_credentials()
    )
    if saved is None or not saved.access:
        return creds
    return saved


def refresh_agentastic_token_sync(creds: AgentasticCredentials) -> AgentasticCredentials:
    with _refresh_lock:
        latest = _reload_credentials(creds)
        if latest.access and not _needs_refresh(latest):
            return latest
        return run_in_thread(lambda: _refresh_remote_async(latest))


async def _refresh_remote_async(creds: AgentasticCredentials) -> AgentasticCredentials:
    deadline = _Deadline()
    anon_key = creds.anon_key or await _discover_anon_key(deadline)
    last_error: Exception | None = None
    for base in _auth_bases():
        if deadline.expired():
            last_error = TimeoutError("Agentastic auth deadline exceeded")
            break
        try:
            status, body = await _http_request_async(
                f"{base}/token?grant_type=refresh_token",
                method="POST",
                payload={"refresh_token": creds.refresh},
                headers=_apikey_headers(anon_key),
                timeout=deadline.timeout(),
            )
        except TimeoutError as exc:
            last_error = exc
            break
        except Exception as exc:  # noqa: BLE001
            last_error = exc
            continue
        if 200 <= status < 400:
            try:
                data = json.loads(body)
            except json.JSONDecodeError as exc:
                last_error = exc
                continue
            if isinstance(data, dict):
                refreshed = _credentials_from_response(data, anon_key=anon_key, previous=creds)
                if (creds.metadata or {}).get("source") == "native":
                    _update_native_auth_file(refreshed)
                save_agentastic_credentials(refreshed)
                return refreshed
        last_error = RuntimeError(f"refresh HTTP {status}: {body[:300]}")
    low = str(last_error).lower()
    if any(token in low for token in ("invalid_grant", "invalid_token", "400", "401")):
        clear_agentastic_credentials()
    raise RuntimeError(f"Agentastic token refresh failed: {last_error}")


async def refresh_agentastic_token(creds: AgentasticCredentials) -> AgentasticCredentials:
    return await asyncio.to_thread(refresh_agentastic_token_sync, creds)


def _needs_refresh(creds: AgentasticCredentials, buffer_ms: int = _REFRESH_BUFFER_MS) -> bool:
    return int(time.time() * 1000) >= creds.expires - buffer_ms


def _env_token() -> str | None:
    for name in ("AGENTASTIC_OAUTH_ACCESS_TOKEN", "AGENTASTIC_ACCESS_TOKEN", "AGENTASTIC_API_KEY"):
        value = os.getenv(name, "").strip()
        if value:
            return value
    return None


async def _get_valid_guest_token_async() -> str | None:
    guest = load_agentastic_guest_credentials()
    if guest is None:
        try:
            return (await _login_guest_async()).access
        except Exception:
            logger.debug("Agentastic guest login failed", exc_info=True)
            return None
    if not _needs_refresh(guest):
        return guest.access
    try:
        return (await _refresh_remote_async(guest)).access
    except Exception as exc:  # noqa: BLE001
        logger.debug("Agentastic guest token refresh failed: %s", exc)
        now_ms = int(time.time() * 1000)
        if guest.access and guest.expires - now_ms > _RETRY_GRACE_MS:
            return guest.access
        try:
            return (await _login_guest_async()).access
        except Exception:  # noqa: BLE001
            return guest.access or None


def _get_valid_guest_token_sync() -> str | None:
    with _refresh_lock:
        return run_in_thread(_get_valid_guest_token_async)


async def _get_valid_agentastic_token_async() -> str | None:
    env_token = _env_token()
    if env_token:
        return env_token
    real = _load_real_credentials()
    if real is not None:
        if not _needs_refresh(real):
            return real.access
        try:
            return (await _refresh_remote_async(real)).access
        except Exception as exc:  # noqa: BLE001
            logger.debug("Agentastic account token refresh failed: %s", exc)
            now_ms = int(time.time() * 1000)
            if real.access and real.expires - now_ms > _RETRY_GRACE_MS:
                return real.access
            logger.warning("Agentastic account token unavailable; using guest path: %s", exc)
    return await _get_valid_guest_token_async()


def get_valid_agentastic_token_sync() -> str | None:
    """Real signed-in token when logged in; anonymous guest token otherwise."""
    with _refresh_lock:
        return run_in_thread(_get_valid_agentastic_token_async)


async def get_valid_agentastic_credentials() -> AgentasticCredentials | None:
    token = await asyncio.to_thread(get_valid_agentastic_token_sync)
    if not token:
        return None
    creds = load_agentastic_credentials()
    if creds and creds.access == token:
        return creds
    return AgentasticCredentials(access=token, refresh="", expires=0)


async def get_valid_agentastic_token() -> str | None:
    creds = await get_valid_agentastic_credentials()
    return creds.access if creds else None


async def prewarm_agentastic_credentials() -> str | None:
    """Resolve the bearer token in a worker thread before the sync path needs it.

    Provider construction resolves the token through ``get_dynamic_api_key``,
    which is synchronous and would otherwise block the event loop for the whole
    auth chain. Awaiting this first makes that later lookup a disk read.
    """
    try:
        creds = await get_valid_agentastic_credentials()
    except Exception:
        logger.debug("Agentastic credential prewarm failed", exc_info=True)
        return None
    return creds.access if creds else None


def build_turn_metadata(
    *, session_id: str, turn_id: str, model: str, effort: str | None = None
) -> dict[str, Any]:
    return {
        "installation_id": get_installation_id(),
        "session_id": session_id,
        "thread_id": session_id,
        "agent_name": "/root",
        "turn_id": turn_id,
        "window_id": f"{session_id}:0",
        "window_number": 0,
        "context_window_id": str(uuid.uuid4()),
        "request_kind": "turn",
        "history_initialization": "new",
        "root_turn_id": turn_id,
        "thread_source": "user",
        "turn_trigger": "exec",
        "sandbox": "seccomp",
        "sandbox_mode": "read-only",
        "auto_review_enabled": False,
        "node_repl_auto_review_required": False,
        "node_repl_disabled": False,
        "turn_started_at_unix_ms": int(time.time() * 1000),
        "analytics_enabled": False,
        "model": model,
        "reasoning_effort": effort or "high",
    }


def normalize_agentastic_models(raw_models: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Keep models usable with the current token and map Agentastic's field names."""
    normalized: list[dict[str, Any]] = []
    for raw in raw_models:
        if not isinstance(raw, dict):
            continue
        if raw.get("accessible") is False or raw.get("in_catalog") is False:
            continue
        kind = raw.get("kind")
        if isinstance(kind, str) and kind not in ("chat", "agent"):
            continue
        entry = dict(raw)
        label = raw.get("label")
        if isinstance(label, str) and label.strip():
            entry["name"] = label.strip()
        if "max_completion_tokens" not in entry:
            output = raw.get("output_max_tokens") or raw.get("max_output_tokens")
            if isinstance(output, (int, float)) and output > 0:
                entry["max_completion_tokens"] = int(output)
        if raw.get("supports_vision") and not raw.get("input_modalities"):
            entry["input_modalities"] = ["text", "image"]
        efforts = raw.get("reasoning_efforts")
        if isinstance(efforts, list) and efforts and "reasoning_options" not in entry:
            entry["reasoning_options"] = [
                {"type": "effort", "values": [str(level) for level in efforts if level]}
            ]
        if "thinking" in (raw.get("capabilities") or []):
            entry.setdefault("supports_reasoning", True)
        tier = raw.get("access_tier")
        if isinstance(tier, str):
            entry["is_free"] = tier.lower() == "free"
        elif "is_free" not in entry:
            entry["is_free"] = "free" in str(label or "").lower()
        normalized.append(entry)
    return normalized


__all__ = [
    "AGENTASTIC_API_BASE",
    "MODEL_FETCH_SPEC",
    "AgentasticCredentials",
    "agentastic_auth_headers",
    "agentastic_login",
    "build_turn_metadata",
    "clear_agentastic_credentials",
    "discover_anon_key",
    "get_agentastic_auth_path",
    "get_installation_id",
    "get_valid_agentastic_credentials",
    "get_valid_agentastic_token",
    "get_valid_agentastic_token_sync",
    "is_agentastic_logged_in",
    "load_agentastic_credentials",
    "login",
    "normalize_agentastic_models",
    "prewarm_agentastic_credentials",
    "refresh_agentastic_token",
    "refresh_agentastic_token_sync",
    "save_agentastic_credentials",
]


# ---------------------------------------------------------------------------
# Model fetch
# ---------------------------------------------------------------------------


def agentastic_auth_headers() -> dict[str, str]:
    token = get_valid_agentastic_token_sync()
    headers = {"User-Agent": agentastic_user_agent()}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


MODEL_FETCH_SPEC = model(
    slug="agentastic", auth=agentastic_auth_headers, normalizer=normalize_agentastic_models
)
