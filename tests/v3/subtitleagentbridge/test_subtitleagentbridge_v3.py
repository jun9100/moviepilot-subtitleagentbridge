from __future__ import annotations

import importlib
import json
import sys
import types
from enum import Enum
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Generic, Optional, TypeVar

import pytest
from fastapi.responses import HTMLResponse
from pydantic import BaseModel
from sqlalchemy import create_engine, inspect as sa_inspect, select
from sqlalchemy.orm import DeclarativeBase, Session, scoped_session, sessionmaker

REPO_ROOT = Path(__file__).resolve().parents[3]
V3_PLUGINS_ROOT = REPO_ROOT / "plugins.v3"

_OPEN_STUB_ENGINES: list[Any] = []


@pytest.fixture(autouse=True)
def _dispose_stub_db_engines():
    """Dispose all SQLite engines created by stubbed app.sdk.database after each test."""
    yield
    while _OPEN_STUB_ENGINES:
        engine = _OPEN_STUB_ENGINES.pop()
        try:
            engine.dispose()
        except Exception:
            pass


def _ensure_stub_host(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> SimpleNamespace:
    """Register minimal MoviePilot V3 SDK stubs and load plugin under app.plugins namespace."""
    for name in list(sys.modules):
        if name == "app.plugins.subtitleagentbridge" or name.startswith("app.plugins.subtitleagentbridge."):
            monkeypatch.delitem(sys.modules, name, raising=False)

    # Reuse real host modules when running inside a MoviePilot checkout; otherwise stub minimally.
    state = SimpleNamespace(
        api_token="test-token-v3",
        storages={},
        posted_messages=[],
    )

    if "app.schemas.response" in sys.modules and "app.sdk.plugin" in sys.modules:
        return state

    T = TypeVar("T")

    class Response(BaseModel, Generic[T]):
        success: bool
        message: str = ""
        data: Optional[T] = None

    class EventType(Enum):
        PluginAction = "plugin.action"
        TransferComplete = "transfer.complete"
        UserMessage = "user.message"

    class MediaType(Enum):
        MOVIE = "电影"
        TV = "电视剧"
        MUSIC = "音乐"
        UNKNOWN = "未知"

    class MediaSource(str, Enum):
        TMDB = "themoviedb"
        Douban = "douban"
        Bangumi = "bangumi"
        AniList = "anilist"
        IMDb = "imdb"

        @classmethod
        def _missing_(cls, value: object) -> Optional["MediaSource"]:
            if not isinstance(value, str):
                return None
            norm = value.strip().casefold()
            if norm == "tmdb":
                return cls.TMDB
            return None

    class MessageType(Enum):
        Plugin = "插件"
        Other = "其它"

    class NotificationChannel(Enum):
        Telegram = "Telegram"
        Wechat = "微信"
        Web = "Web"

    class Event:
        def __init__(self, event_type: Any = None, event_data: Optional[dict[str, Any]] = None) -> None:
            self.event_type = event_type
            self.event_data = event_data or {}

    class _EventManager:
        def register(self, *_args: Any, **_kwargs: Any):
            def decorator(fn):
                return fn
            return decorator

    class _Logger:
        def info(self, *_args: Any, **_kwargs: Any) -> None:
            pass

        def warning(self, *_args: Any, **_kwargs: Any) -> None:
            pass

        def error(self, *_args: Any, **_kwargs: Any) -> None:
            pass

        def debug(self, *_args: Any, **_kwargs: Any) -> None:
            pass

    class _StorageHelper:
        def get_storage(self, ref: str) -> Any:
            return state.storages.get(ref)

    class _PluginDBHandle:
        def __init__(self, db_path: Path) -> None:
            self.plugin_id = "SubtitleAgentBridge"
            self.db_path = db_path
            self.schema = None
            self.owns_engine = True
            self.engine = create_engine(f"sqlite:///{db_path}", future=True)
            _OPEN_STUB_ENGINES.append(self.engine)
            self.session_factory = sessionmaker(bind=self.engine)
            self.scoped_session_factory = scoped_session(self.session_factory)

        def session(self) -> Session:
            return self.session_factory()

        def scoped_session(self) -> Session:
            return self.scoped_session_factory()

        def dispose(self) -> None:
            self.scoped_session_factory.remove()
            self.engine.dispose()

    def _plugin_declarative_base():
        class _PluginBaseModel(DeclarativeBase):
            pass

        return _PluginBaseModel

    class _PluginBase:
        def __init__(self) -> None:
            self._data: dict[str, Any] = {}
            self._db_handle: Optional[_PluginDBHandle] = None

        def save_data(self, key: str, value: Any) -> None:
            self._data[key] = value

        def get_data(self, key: str) -> Any:
            return self._data.get(key)

        def del_data(self, key: str) -> None:
            self._data.pop(key, None)

        def get_data_path(self) -> Path:
            return tmp_path

        def get_database(self) -> _PluginDBHandle:
            if self._db_handle is None:
                self._db_handle = _PluginDBHandle(tmp_path / "plugin.db")
            return self._db_handle

        def post_message(self, **kwargs: Any) -> None:
            state.posted_messages.append(kwargs)

    def resolve_media_identity(media: Any = None, media_source: Any = None, media_id: Any = None):
        src = media_source if media_source is not None else getattr(media, "media_source", None)
        mid = media_id if media_id is not None else getattr(media, "media_id", None)
        if not src or mid in (None, "", 0, "0"):
            return None, None
        return (src if isinstance(src, MediaSource) else MediaSource(str(src))), str(mid).strip()

    def _pkg(name: str, is_plugins: bool = False) -> types.ModuleType:
        mod = types.ModuleType(name)
        mod.__path__ = [str(V3_PLUGINS_ROOT)] if is_plugins else []
        monkeypatch.setitem(sys.modules, name, mod)
        return mod

    _pkg("app")
    _pkg("app.schemas")
    _pkg("app.sdk")
    _pkg("app.plugins", is_plugins=True)

    resp_mod = types.ModuleType("app.schemas.response")
    resp_mod.Response = Response
    monkeypatch.setitem(sys.modules, "app.schemas.response", resp_mod)

    types_mod = types.ModuleType("app.schemas.types")
    types_mod.EventType = EventType
    types_mod.MediaSource = MediaSource
    types_mod.MediaType = MediaType
    types_mod.MessageType = MessageType
    types_mod.NotificationChannel = NotificationChannel
    monkeypatch.setitem(sys.modules, "app.schemas.types", types_mod)

    cfg_mod = types.ModuleType("app.sdk.config")
    cfg_mod.settings = SimpleNamespace(API_TOKEN=state.api_token)
    monkeypatch.setitem(sys.modules, "app.sdk.config", cfg_mod)

    db_mod = types.ModuleType("app.sdk.database")
    db_mod.plugin_declarative_base = _plugin_declarative_base
    monkeypatch.setitem(sys.modules, "app.sdk.database", db_mod)

    evt_mod = types.ModuleType("app.sdk.events")
    evt_mod.Event = Event
    evt_mod.eventmanager = _EventManager()
    monkeypatch.setitem(sys.modules, "app.sdk.events", evt_mod)

    log_mod = types.ModuleType("app.sdk.logging")
    log_mod.logger = _Logger()
    monkeypatch.setitem(sys.modules, "app.sdk.logging", log_mod)

    media_mod = types.ModuleType("app.sdk.media")
    media_mod.resolve_media_identity = resolve_media_identity
    monkeypatch.setitem(sys.modules, "app.sdk.media", media_mod)

    plugin_mod = types.ModuleType("app.sdk.plugin")
    plugin_mod._PluginBase = _PluginBase
    monkeypatch.setitem(sys.modules, "app.sdk.plugin", plugin_mod)

    svc_mod = types.ModuleType("app.sdk.services")
    svc_mod.StorageHelper = _StorageHelper
    monkeypatch.setitem(sys.modules, "app.sdk.services", svc_mod)

    return state


def _load_plugin(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    state = _ensure_stub_host(monkeypatch, tmp_path=tmp_path)
    mod = importlib.import_module("app.plugins.subtitleagentbridge")
    plugin = mod.SubtitleAgentBridge()
    plugin.init_plugin({"enabled": True, "host": "http://127.0.0.1:8178", "periodic_enabled": False})
    return mod, plugin, state


def test_metadata_and_version_sync(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _mod, plugin, _state = _load_plugin(monkeypatch, tmp_path=tmp_path)
    pkg_v3 = json.loads((REPO_ROOT / "package.v3.json").read_text(encoding="utf-8"))["SubtitleAgentBridge"]
    pkg_v2 = json.loads((REPO_ROOT / "package.v2.json").read_text(encoding="utf-8"))["SubtitleAgentBridge"]
    pkg_v1 = json.loads((REPO_ROOT / "package.json").read_text(encoding="utf-8"))["SubtitleAgentBridge"]

    assert plugin.plugin_version == "1.2.1"
    assert plugin.supports_storage_instances is True
    assert pkg_v3["version"] == plugin.plugin_version
    assert pkg_v3["system_version"] == ">=3.0.0"
    assert list(pkg_v3["history"].keys())[:3] == ["v1.2.1", "v1.2.0", "v1.1.0"]
    assert pkg_v2.get("v3") is False
    assert pkg_v1.get("v3") is False


def test_api_contracts_and_apikey_optional(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _mod, plugin, state = _load_plugin(monkeypatch, tmp_path=tmp_path)
    apis = {item["path"]: item for item in plugin.get_api()}

    assert apis["/captcha_web"]["allow_anonymous"] is True
    assert "auth" not in apis["/captcha_web"]
    assert apis["/captcha_web"]["response_class"] is HTMLResponse
    assert 200 in apis["/captcha_web"]["responses"]
    assert 401 in apis["/captcha_web"]["responses"]
    assert 404 in apis["/captcha_web"]["responses"]

    for path in (
        "/download_subtitle",
        "/download_subtitle_async",
        "/job_status",
        "/notify_status",
        "/submit_captcha",
        "/backfill_directory",
        "/debug_subtitle_presence",
    ):
        assert apis[path]["auth"] == "apikey"
        assert "response_model" in apis[path]

    # apikey=None and empty string "" are allowed (host verify_apikey validates X-API-KEY header)
    ok_resp = plugin.notify_status(text="hello from v3")
    assert ok_resp.success is True
    assert state.posted_messages[-1]["title"] == "Subtitle Agent 状态"

    ok_empty = plugin.notify_status(text="hello empty apikey", apikey="")
    assert ok_empty.success is True

    # Explicit wrong apikey is still rejected
    bad_resp = plugin.notify_status(text="nope", apikey="wrong")
    assert bad_resp.success is False


def test_captcha_web_security_hardening(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _mod, plugin, state = _load_plugin(monkeypatch, tmp_path=tmp_path)

    # 1. Missing token and missing apikey -> 401 with security headers
    unauth = plugin.captcha_web()
    assert unauth.status_code == 401
    assert unauth.headers.get("cache-control") == "no-store"
    assert unauth.headers.get("referrer-policy") == "no-referrer"
    unauth_body = unauth.body.decode("utf-8")
    assert state.api_token not in unauth_body
    assert "<meta name='viewport' content='width=device-width, initial-scale=1'>" in unauth_body
    assert "<meta name='referrer' content='no-referrer'>" in unauth_body

    # 2. Generated link never includes API_TOKEN
    web_path = plugin._SubtitleAgentBridge__build_captcha_web_path("tok123")
    assert "apikey=" not in web_path
    assert state.api_token not in web_path
    assert web_path.endswith("?token=tok123")

    # 3. Valid web_token returns 200 HTML without API_TOKEN and strips unsafe URL schemes
    from datetime import datetime

    valid_token = "a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4"
    plugin._SubtitleAgentBridge__save_captcha_tasks(
        {
            "t1": {
                "challenge_id": "c1",
                "web_token": valid_token,
                "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "media_name": "Test Movie",
                "target_file": "/media/test.mkv",
                "image_path": "javascript:alert(1)",
                "image_available": True,
                "detail_url": "data:text/html,<script>alert(1)</script>",
            }
        }
    )
    ok_page = plugin.captcha_web(token=valid_token)
    body = ok_page.body.decode("utf-8")
    assert ok_page.status_code == 200
    assert ok_page.headers.get("cache-control") == "no-store"
    assert ok_page.headers.get("referrer-policy") == "no-referrer"
    assert state.api_token not in body
    assert "name='apikey'" not in body
    assert "javascript:" not in body
    assert "data:text/html" not in body

    # 4. Safe https URLs preserve query + #fragment and place _ts= before #fragment
    html = plugin._SubtitleAgentBridge__render_captcha_web_html(
        task_data={
            "token": valid_token,
            "media_name": "Safe Movie",
            "captcha_task_id": "t1",
            "target_file": "/media/safe.mkv",
            "image_url": "https://example.com/cap?id=1#frag",
            "detail_url": "https://example.com/sub/123",
        }
    )
    assert "https://example.com/cap?id=1&amp;_ts=" in html
    assert "#frag'" in html
    assert "rel='noopener noreferrer' referrerpolicy='no-referrer'" in html

    # 4b. Pre-existing _ts query param is replaced/deduplicated and fragment stays at the end
    import re as _re

    html_dedup = plugin._SubtitleAgentBridge__render_captcha_web_html(
        task_data={
            "token": valid_token,
            "media_name": "Dedup Movie",
            "captcha_task_id": "t1",
            "target_file": "/media/dedup.mkv",
            "image_url": "https://example.com/cap?id=1&_ts=1#frag",
            "detail_url": "https://example.com/sub/123",
        }
    )
    assert "https://example.com/cap?id=1&amp;_ts=" in html_dedup
    assert "_ts=1#" not in html_dedup
    assert "_ts=1&amp;" not in html_dedup
    src_match = _re.search(r"src='(https://example\.com/cap[^']+)'", html_dedup)
    assert src_match is not None
    src_url = src_match.group(1)
    assert src_url.count("_ts=") == 1
    assert src_url.endswith("#frag")

    # 5. Unknown token returns 404 even if a valid task_id is also supplied
    miss = plugin.captcha_web(token="deadbeef", task_id="t1")
    assert miss.status_code == 404
    miss_body = miss.body.decode("utf-8")
    assert "<meta name='viewport' content='width=device-width, initial-scale=1'>" in miss_body
    assert "<meta name='referrer' content='no-referrer'>" in miss_body

    # 6. Spoofed Host header on unauthenticated/404 requests must NOT poison _runtime_web_base_url
    spoof_req = SimpleNamespace(
        headers={"host": "evil.example"},
        url=SimpleNamespace(scheme="http"),
    )
    plugin._runtime_web_base_url = ""
    assert plugin.captcha_web(request=spoof_req).status_code == 401
    assert plugin._runtime_web_base_url == ""
    assert plugin.captcha_web(apikey="wrong-key", request=spoof_req).status_code == 401
    assert plugin._runtime_web_base_url == ""
    assert plugin.captcha_web(apikey=state.api_token, task_id="missing", request=spoof_req).status_code == 404
    assert plugin._runtime_web_base_url == ""
    assert plugin.captcha_web(token="deadbeef", request=spoof_req).status_code == 404
    assert plugin._runtime_web_base_url == ""

    # 7. Non-ASCII token / apikey must be cleanly rejected (no TypeError)
    assert plugin.captcha_web(token="测试验证码").status_code == 404
    assert plugin.captcha_web(apikey="测试密钥").status_code == 401
    assert plugin.notify_status(text="hi", apikey="测试密钥").success is False


def test_transfer_complete_skips_music_and_remote_storage(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    mod, plugin, state = _load_plugin(monkeypatch, tmp_path=tmp_path)
    MediaType = sys.modules["app.schemas.types"].MediaType
    Event = sys.modules["app.sdk.events"].Event

    calls: list[str] = []
    monkeypatch.setattr(
        plugin,
        "_SubtitleAgentBridge__download_for_media_file",
        lambda **kw: (calls.append(kw["media_file"]) or (True, "ok.zh.srt")),
    )
    monkeypatch.setattr(
        plugin,
        "_SubtitleAgentBridge__skip_reason_for_media",
        lambda *_args, **_kwargs: "",
    )

    # 1. Music transfer skipped
    plugin.download_on_transfer_complete(
        Event(
            event_data={
                "mediainfo": SimpleNamespace(type=MediaType.MUSIC, title="Song"),
                "transferinfo": SimpleNamespace(
                    file_list_new=["/music/a.flac"],
                    target_item=SimpleNamespace(storage="local"),
                    target_diritem=None,
                ),
            }
        )
    )
    assert calls == []

    # 2. Remote storage instance skipped
    state.storages["u115_acct_2"] = SimpleNamespace(id="u115_acct_2", type="u115")
    plugin.download_on_transfer_complete(
        Event(
            event_data={
                "mediainfo": SimpleNamespace(type=MediaType.MOVIE, title="Movie"),
                "transferinfo": SimpleNamespace(
                    file_list_new=["/movies/a.mkv"],
                    target_item=SimpleNamespace(storage="u115_acct_2"),
                    target_diritem=None,
                ),
            }
        )
    )
    assert calls == []

    # 3. Unknown storage ID fails closed (skipped)
    plugin.download_on_transfer_complete(
        Event(
            event_data={
                "mediainfo": SimpleNamespace(type=MediaType.MOVIE, title="Movie"),
                "transferinfo": SimpleNamespace(
                    file_list_new=["/movies/b.mkv"],
                    target_item=SimpleNamespace(storage="deleted-storage-id"),
                    target_diritem=None,
                ),
            }
        )
    )
    assert calls == []

    # 4. Multi-instance local storage proceeds
    state.storages["local_nas_1"] = SimpleNamespace(id="local_nas_1", type="local")
    plugin.download_on_transfer_complete(
        Event(
            event_data={
                "mediainfo": SimpleNamespace(type=MediaType.MOVIE, title="Local Movie"),
                "transferinfo": SimpleNamespace(
                    file_list_new=["/media/movies/local.mkv"],
                    target_item=SimpleNamespace(storage="local_nas_1"),
                    target_diritem=None,
                ),
            }
        )
    )
    assert calls == ["/media/movies/local.mkv"]


def test_build_search_payload_unified_identity(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _mod, plugin, _state = _load_plugin(monkeypatch, tmp_path=tmp_path)
    MediaSource = sys.modules["app.schemas.types"].MediaSource
    MediaType = sys.modules["app.schemas.types"].MediaType

    tmdb_media = SimpleNamespace(
        title="Dune",
        type=MediaType.MOVIE,
        year="2021",
        season=None,
        media_source=MediaSource.TMDB,
        media_id="438631",
        tmdb_id=None,
        imdb_id=None,
    )
    payload_tmdb = plugin._SubtitleAgentBridge__build_search_payload(tmdb_media, None)
    assert payload_tmdb["tmdbid"] == 438631
    assert payload_tmdb["imdbid"] is None

    imdb_media = SimpleNamespace(
        title="Dune",
        type=MediaType.MOVIE,
        year="2021",
        season=None,
        media_source=MediaSource.IMDb,
        media_id="tt1160419",
        tmdb_id=None,
        imdb_id=None,
    )
    payload_imdb = plugin._SubtitleAgentBridge__build_search_payload(imdb_media, None)
    assert payload_imdb["imdbid"] == "tt1160419"
    assert payload_imdb["tmdbid"] is None


def test_message_context_separates_channel_and_source(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _mod, plugin, state = _load_plugin(monkeypatch, tmp_path=tmp_path)
    MessageType = sys.modules["app.schemas.types"].MessageType
    NotificationChannel = sys.modules["app.schemas.types"].NotificationChannel

    # Arbitrary source must not leak into channel
    ctx = plugin._SubtitleAgentBridge__extract_message_context(
        {"source": "telegram-bot-main", "userid": "123"}
    )
    plugin._SubtitleAgentBridge__post_message_to_context(
        title="Test",
        text="Body",
        message_context=ctx,
    )
    sent = state.posted_messages[-1]
    assert sent["mtype"] == MessageType.Plugin
    assert "channel" not in sent
    assert sent["source"] == "telegram-bot-main"
    assert sent["userid"] == "123"

    # Valid channel string normalizes to NotificationChannel enum
    ctx2 = plugin._SubtitleAgentBridge__extract_message_context(
        {"channel": "telegram", "source": "tg-1", "userid": "456"}
    )
    plugin._SubtitleAgentBridge__post_message_to_context(
        title="Test2",
        text="Body2",
        message_context=ctx2,
    )
    sent2 = state.posted_messages[-1]
    assert sent2["channel"] == NotificationChannel.Telegram
    assert sent2["source"] == "tg-1"

    # close() delegates cleanly to stop_service()
    plugin.close()


def test_dashboard_widgets_notifications_and_agent_tools(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import asyncio
    import re
    from dataclasses import dataclass
    from datetime import datetime
    from typing import ClassVar

    _mod, plugin, state = _load_plugin(monkeypatch, tmp_path=tmp_path)
    try:
        secret_web_token = "super-secret-web-token-999"
        plugin.save_data(
            "last_result",
            {
                "time": "2026-12-27 08:00:00",
                "total": 10,
                "success": 4,
                "skipped": 5,
                "excluded": 1,
                "failed": 0,
            },
        )
        plugin._SubtitleAgentBridge__save_captcha_tasks(
            {
                "cap1": {
                    "challenge_id": "ch1",
                    "web_token": secret_web_token,
                    "media_name": "Dune (2021)",
                    "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                    "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                }
            }
        )

        # Dashboard
        meta = plugin.get_dashboard_meta()
        assert meta == [{"key": "overview", "name": "Subtitle Agent 状态"}]
        assert plugin.get_dashboard(key="unknown", user_agent="TestUA") is None
        dash = plugin.get_dashboard(key="overview", user_agent="TestUA")
        assert dash is not None and len(dash) == 3
        cols, attrs, elements = dash
        assert cols["cols"] == 12
        assert attrs["refresh"] == 60
        assert isinstance(elements, list) and elements
        dash_json = json.dumps(dash, ensure_ascii=False)
        assert state.api_token not in dash_json
        assert secret_web_token not in dash_json

        # Desktop widgets
        widgets = plugin.get_widgets()
        assert len(widgets) == 1 and widgets[0]["key"] == "overview"
        assert plugin.get_widget_data("unknown") is None
        wdata = plugin.get_widget_data("overview")
        assert wdata is not None
        allowed_tones = {"default", "primary", "secondary", "muted", "accent", "success", "warning", "danger"}
        assert len(wdata["metrics"]) <= 8
        for m in wdata["metrics"]:
            assert m["value"]
            assert m["tone"] in allowed_tones
        assert len(wdata["items"]) <= 6
        wjson = json.dumps(wdata, ensure_ascii=False)
        assert state.api_token not in wjson
        assert secret_web_token not in wjson

        # Declarative notification types (works even when plugin is disabled)
        msg_mod = types.ModuleType("app.schemas.message")

        @dataclass
        class _PluginNotificationSample:
            title: str
            text: str | None = None

        @dataclass
        class _PluginNotificationType:
            type: str
            name: str
            description: str | None = None
            sample: _PluginNotificationSample | None = None

        msg_mod.PluginNotificationSample = _PluginNotificationSample
        msg_mod.PluginNotificationType = _PluginNotificationType
        monkeypatch.setitem(sys.modules, "app.schemas.message", msg_mod)

        plugin._enabled = False
        ntypes = plugin.get_notification_types()
        assert ntypes is not None and len(ntypes) == 3
        for item in ntypes:
            assert re.fullmatch(r"[a-z][a-z0-9_]{0,31}", item.type)
        plugin._SubtitleAgentBridge__post_message_to_context(
            title="Notice",
            text="Body",
            message_context={"source": "tg"},
            notice_type="subtitle_downloaded",
        )
        assert state.posted_messages[-1]["notice_type"] == "subtitle_downloaded"
        plugin._enabled = True

        # Missing app.agent.tools.base returns [] gracefully
        monkeypatch.delitem(sys.modules, "app.agent.tools.base", raising=False)
        assert plugin.get_agent_tools() == []

        # Stubbed MoviePilotTool (Pydantic v2 BaseModel)
        agent_pkg = types.ModuleType("app.agent")
        agent_pkg.__path__ = []
        tools_pkg = types.ModuleType("app.agent.tools")
        tools_pkg.__path__ = []
        base_mod = types.ModuleType("app.agent.tools.base")

        class _FakeMoviePilotTool(BaseModel):
            name: str = ""
            description: str = ""
            tags: list[str] = []
            require_admin: bool = False
            args_schema: Any = None
            required_channel_scopes: ClassVar[tuple[str, ...]] = ()

            def __init__(self, session_id: str, user_id: str, **kwargs: Any) -> None:
                super().__init__(**kwargs)

            @staticmethod
            async def run_blocking(_bucket: str, func: Any, *args: Any, **kwargs: Any) -> Any:
                return func(*args, **kwargs)

        base_mod.MoviePilotTool = _FakeMoviePilotTool
        monkeypatch.setitem(sys.modules, "app.agent", agent_pkg)
        monkeypatch.setitem(sys.modules, "app.agent.tools", tools_pkg)
        monkeypatch.setitem(sys.modules, "app.agent.tools.base", base_mod)

        tool_classes = plugin.get_agent_tools()
        assert len(tool_classes) == 3
        tools = [cls(session_id="s1", user_id="u1") for cls in tool_classes]
        by_name = {t.name: t for t in tools}
        assert set(by_name.keys()) == {
            "subtitle_agent_status",
            "subtitle_agent_download",
            "subtitle_agent_backfill",
        }
        for t in tools:
            assert issubclass(type(t), _FakeMoviePilotTool)
            assert t.require_admin is True
            assert t.required_channel_scopes == ()

        status_out = asyncio.run(by_name["subtitle_agent_status"].run())
        status_json = json.loads(status_out)
        assert status_json["success"] is True
        assert status_json["data"]["pending_captchas"] == 1
        assert state.api_token not in status_out
        assert secret_web_token not in status_out

        # job_id lookup must recursively redact sensitive keys and token/userinfo/fragment params in URLs
        plugin._SubtitleAgentBridge__save_manual_job(
            job_id="job123",
            payload={
                "job_id": "job123",
                "media_name": "Dune (2021)",
                "status": "captcha_required",
                "message": "err HTTPS://user:pass@mp.example/cap?TOKEN=msgsec&id=42#apikey=fragsec&tab=1 failed",
                "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "result_data": {
                    "web_url": f"https://mp.example/api/v1/plugin/SubtitleAgentBridge/captcha_web?token={secret_web_token}",
                    "alt_url": "HTTPS://admin:pw@mp.example/p#/view?secret=s2&ok=1",
                    "frag_eq_q": "https://mp.example/cap#token=fragqsec?next=/home",
                    "frag_multi_q": "https://mp.example/cap#/view?a=1?token=multiqsec",
                    "bad_url": "https://user:pass@[bad/path?token=badsec",
                    "nested_url": "https://mp.example/go?redirect=https%3A%2F%2Fother.example%2F%3Fsecret%3Dnestedsec&ok=2",
                    "pg_url": "postgresql://dbu:dbp@db.example/mp",
                    "frag_url": "https://mp.example/app#https://fragdbu:fragdbp@db.example/mp",
                    "deep_url": ("a://b?u=" * 250) + "x",
                    "enc_key": "https://mp.example/enc?token%3Dencsec123",
                    "nested": {"cookie": "sid=secret", "password": "pw", "ok": True},
                },
            },
        )
        job_out = asyncio.run(by_name["subtitle_agent_status"].run(job_id="job123"))
        job_json = json.loads(job_out)
        assert job_json["success"] is True
        for leaked in (
            secret_web_token,
            "sid=secret",
            "user:pass",
            "msgsec",
            "fragsec",
            "admin:pw",
            "secret=s2",
            "fragqsec",
            "multiqsec",
            "badsec",
            "nestedsec",
            "dbu:dbp",
            "fragdbu:fragdbp",
            "encsec123",
        ):
            assert leaked not in job_out, f"leaked {leaked} in {job_out}"
        assert "id=42" in job_json["data"]["message"]
        assert "tab=1" in job_json["data"]["message"]
        assert "ok=1" in job_json["data"]["result_data"]["alt_url"]
        assert "a=1" in job_json["data"]["result_data"]["frag_multi_q"]
        assert job_json["data"]["result_data"]["bad_url"] == "[REDACTED_URL]"
        assert "ok=2" in job_json["data"]["result_data"]["nested_url"]
        assert "token=%5BREDACTED%5D" in job_json["data"]["result_data"]["web_url"]
        assert job_json["data"]["result_data"]["nested"] == {"ok": True}

        # Mock download_subtitle_async so no background network thread runs
        monkeypatch.setattr(
            plugin,
            "download_subtitle_async",
            lambda **kw: sys.modules["app.schemas.response"].Response(
                success=True,
                message="queued",
                data={
                    "job_id": "j1",
                    "web_token": secret_web_token,
                    "web_url": f"https://mp.example/cap?token={secret_web_token}",
                    "title": kw["title"],
                },
            ),
        )
        dl_out = asyncio.run(by_name["subtitle_agent_download"].run(title="Dune"))
        dl_json = json.loads(dl_out)
        assert dl_json["success"] is True
        assert dl_json["data"]["job_id"] == "j1"
        assert secret_web_token not in dl_out

        # Backfill tool truncates items/skipped_files/missing_files/errors to <= 20 and clamps max_files=0 -> 1
        forwarded_max_files: list[int] = []

        def _fake_backfill(**kw):
            forwarded_max_files.append(kw["max_files"])
            return sys.modules["app.schemas.response"].Response(
                success=True,
                message="ok",
                data={
                    "items": [f"item-{i}" for i in range(30)],
                    "skipped_files": [f"skip-{i}" for i in range(35)],
                    "missing_files": [f"miss-{i}" for i in range(25)],
                    "errors": [f"err-{i}" for i in range(25)],
                },
            )

        with monkeypatch.context() as mp:
            mp.setattr(plugin, "backfill_directory", _fake_backfill)
            trunc_out = json.loads(asyncio.run(by_name["subtitle_agent_backfill"].run(directory=str(tmp_path), max_files=0)))
            assert forwarded_max_files == [1]
            assert len(trunc_out["data"]["items"]) == 20
            assert len(trunc_out["data"]["skipped_files"]) == 20
            assert len(trunc_out["data"]["missing_files"]) == 20
            assert len(trunc_out["data"]["errors"]) == 20

        scan_dir = tmp_path / "media"
        scan_dir.mkdir()
        (scan_dir / "Dune (2021).mkv").write_bytes(b"")
        plugin._include_paths = str(scan_dir)
        plugin._exclude_keywords = ""
        bf_out = asyncio.run(by_name["subtitle_agent_backfill"].run(directory=str(scan_dir), dry_run=True))
        bf_json = json.loads(bf_out)
        assert bf_json["success"] is True, bf_json

        # Disabled plugin cleanly returns failure JSON without raising
        plugin._enabled = False
        disabled_out = json.loads(asyncio.run(by_name["subtitle_agent_status"].run()))
        assert disabled_out["success"] is False
    finally:
        plugin.close()
        assert plugin._agent_tool_classes is None


def test_plugin_database_models_and_legacy_migration(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import threading
    from datetime import datetime, timedelta

    state = _ensure_stub_host(monkeypatch, tmp_path=tmp_path)
    mod = importlib.import_module("app.plugins.subtitleagentbridge")
    plugin = mod.SubtitleAgentBridge()
    try:
        models = plugin.get_database_models()
        assert models == [mod.SubtitleManualJob, mod.SubtitleCaptchaTask]

        now = datetime.now()
        fresh_ts = now.strftime("%Y-%m-%d %H:%M:%S")
        old_cap_ts = (now - timedelta(hours=12)).strftime("%Y-%m-%d %H:%M:%S")
        old_job_ts = (now - timedelta(hours=48)).strftime("%Y-%m-%d %H:%M:%S")

        # Seed legacy PluginData before init_plugin (simulates upgrade from v1.1.0)
        plugin.save_data(
            "captcha_tasks",
            {
                "cap_fresh": {
                    "challenge_id": "ch_fresh",
                    "web_token": "tok_fresh",
                    "media_name": "Fresh Cap",
                    "created_at": fresh_ts,
                    "updated_at": fresh_ts,
                },
                "cap_expired": {
                    "challenge_id": "ch_old",
                    "web_token": "tok_old",
                    "media_name": "Expired Cap",
                    "created_at": old_cap_ts,
                    "updated_at": old_cap_ts,
                },
            },
        )
        plugin.save_data(
            "manual_jobs",
            {
                "job_fresh": {
                    "job_id": "job_fresh",
                    "status": "queued",
                    "media_name": "Fresh Job",
                    "title": "Fresh Job",
                    "message": "queued",
                    "created_at": fresh_ts,
                    "updated_at": fresh_ts,
                },
                "job_expired": {
                    "job_id": "job_expired",
                    "status": "failed",
                    "media_name": "Expired Job",
                    "created_at": old_job_ts,
                    "updated_at": old_job_ts,
                },
            },
        )

        # Host calls init_plugin() BEFORE ensure_database(); tables must be lazily created
        plugin.init_plugin({"enabled": True, "host": "http://127.0.0.1:8178", "periodic_enabled": False})

        # Legacy PluginData keys cleared only after commit
        assert plugin.get_data("captcha_tasks") is None
        assert plugin.get_data("manual_jobs") is None

        handle = plugin.get_database()
        tables = set(sa_inspect(handle.engine).get_table_names())
        assert {"subtitle_manual_jobs", "subtitle_captcha_tasks"}.issubset(tables)

        with handle.session() as session:
            cap_ids = list(session.execute(select(mod.SubtitleCaptchaTask.task_id)).scalars().all())
            job_ids = list(session.execute(select(mod.SubtitleManualJob.job_id)).scalars().all())
        assert cap_ids == ["cap_fresh"]
        assert job_ids == ["job_fresh"]

        # Targeted captcha upsert/delete + manual job update persist across fresh instance reload
        plugin._SubtitleAgentBridge__upsert_captcha_task(
            task_id="cap_new",
            payload={"challenge_id": "c2", "web_token": "tok2", "media_name": "New Cap", "created_at": fresh_ts},
        )
        plugin._SubtitleAgentBridge__delete_captcha_task(task_id="cap_fresh")
        plugin._SubtitleAgentBridge__update_manual_job(job_id="job_fresh", status="success", message="done")
        plugin.close()

        # Reload with a brand-new plugin instance reading the same plugin.db
        plugin2 = mod.SubtitleAgentBridge()
        plugin2._db_handle = plugin._db_handle
        plugin2.init_plugin({"enabled": True, "host": "http://127.0.0.1:8178", "periodic_enabled": False})
        assert list(plugin2._SubtitleAgentBridge__load_captcha_tasks().keys()) == ["cap_new"]
        jobs2 = plugin2.job_status(job_id="job_fresh")
        assert jobs2.success is True and jobs2.data["status"] == "success" and jobs2.data["message"] == "done"

        # Concurrent job_status / save / update safety
        errors: list[Exception] = []

        def _worker(idx: int) -> None:
            try:
                jid = f"conc_{idx}"
                plugin2._SubtitleAgentBridge__save_manual_job(
                    job_id=jid,
                    payload={"job_id": jid, "status": "queued", "media_name": f"M{idx}", "created_at": fresh_ts},
                )
                plugin2._SubtitleAgentBridge__update_manual_job(job_id=jid, status="running", message="ok")
                assert plugin2.job_status(job_id=jid).success is True
            except Exception as exc:
                errors.append(exc)

        threads = [threading.Thread(target=_worker, args=(i,)) for i in range(6)]
        for th in threads:
            th.start()
        for th in threads:
            th.join(timeout=5.0)
        assert not errors
        plugin2.close()

        # Fallback when get_database is absent
        plugin_fb = mod.SubtitleAgentBridge()
        with monkeypatch.context() as mp:
            mp.setattr(plugin_fb, "get_database", lambda: None)
            plugin_fb.init_plugin({"enabled": True, "host": "http://127.0.0.1:8178", "periodic_enabled": False})
            plugin_fb._SubtitleAgentBridge__save_manual_job(
                job_id="fb1",
                payload={"job_id": "fb1", "status": "queued", "created_at": fresh_ts},
            )
            assert plugin_fb.job_status(job_id="fb1").success is True
            plugin_fb.close()

        assert state.api_token == "test-token-v3"
    finally:
        plugin.close()
        assert plugin._db_ready_engine is None


def test_plugin_database_hardening_edge_cases(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from datetime import datetime, timedelta

    _ensure_stub_host(monkeypatch, tmp_path=tmp_path)
    mod = importlib.import_module("app.plugins.subtitleagentbridge")
    now = datetime.now()
    fresh_ts = now.strftime("%Y-%m-%d %H:%M:%S")
    older_ts = (now - timedelta(minutes=10)).strftime("%Y-%m-%d %H:%M:%S")

    # 1. Failed session.commit() during migration preserves legacy PluginData keys
    plugin_rb = mod.SubtitleAgentBridge()
    try:
        plugin_rb.save_data(
            "captcha_tasks",
            {"cap_rb": {"challenge_id": "c_rb", "web_token": "t_rb", "created_at": fresh_ts}},
        )
        handle = plugin_rb.get_database()
        real_session = handle.session

        class _FailCommitSession:
            def __init__(self, inner):
                self._inner = inner

            def __enter__(self):
                self._inner.__enter__()
                return self

            def __exit__(self, *args):
                return self._inner.__exit__(*args)

            def __getattr__(self, name):
                return getattr(self._inner, name)

            def commit(self):
                raise RuntimeError("simulated commit failure")

        with monkeypatch.context() as mp:
            mp.setattr(handle, "session", lambda: _FailCommitSession(real_session()))
            with pytest.raises(RuntimeError, match="simulated commit failure"):
                plugin_rb.init_plugin({"enabled": True, "host": "http://127.0.0.1:8178", "periodic_enabled": False})
        assert "cap_rb" in (plugin_rb.get_data("captcha_tasks") or {})
        assert plugin_rb._legacy_db_migrated is False
    finally:
        plugin_rb.close()
        assert plugin_rb._db_ready_engine is None

    # 2. Existing DB row preserved over colliding legacy ID, and >64-char legacy PK skipped safely
    plugin_mig = mod.SubtitleAgentBridge()
    try:
        plugin_mig.init_plugin({"enabled": True, "host": "http://127.0.0.1:8178", "periodic_enabled": False})
        plugin_mig._SubtitleAgentBridge__save_manual_job(
            job_id="collide_1",
            payload={"job_id": "collide_1", "status": "success", "media_name": "DB Winner", "created_at": fresh_ts},
        )
        plugin_mig._SubtitleAgentBridge__upsert_captcha_task(
            task_id="cap_collide",
            payload={"challenge_id": "db_ch", "web_token": "db_tok", "media_name": "DB Cap", "created_at": fresh_ts},
        )
        long_key = "x" * 70
        plugin_mig.save_data(
            "manual_jobs",
            {
                "collide_1": {"job_id": "collide_1", "status": "queued", "media_name": "Legacy Loser", "created_at": older_ts},
                long_key: {"job_id": long_key, "status": "queued", "media_name": "Too Long", "created_at": fresh_ts},
            },
        )
        plugin_mig.save_data(
            "captcha_tasks",
            {
                "cap_collide": {"challenge_id": "legacy_ch", "web_token": "legacy_tok", "created_at": older_ts},
                long_key: {"challenge_id": "too_long_ch", "web_token": "too_long_tok", "created_at": fresh_ts},
            },
        )
        plugin_mig.init_plugin({"enabled": True, "host": "http://127.0.0.1:8178", "periodic_enabled": False})
        assert plugin_mig.get_data("manual_jobs") is None
        assert plugin_mig.get_data("captcha_tasks") is None
        assert plugin_mig.job_status(job_id="collide_1").data["media_name"] == "DB Winner"
        assert long_key not in plugin_mig._SubtitleAgentBridge__load_manual_jobs()
        caps = plugin_mig._SubtitleAgentBridge__load_captcha_tasks()
        assert caps["cap_collide"]["challenge_id"] == "db_ch"
        assert long_key not in caps

        # Oversized PK ignored by direct upsert/save/update/delete
        plugin_mig._SubtitleAgentBridge__save_manual_job(job_id=long_key, payload={"status": "queued", "created_at": fresh_ts})
        plugin_mig._SubtitleAgentBridge__update_manual_job(job_id=long_key, status="failed", message="nope")
        plugin_mig._SubtitleAgentBridge__upsert_captcha_task(task_id=long_key, payload={"challenge_id": "c", "created_at": fresh_ts})
        plugin_mig._SubtitleAgentBridge__delete_captcha_task(task_id=long_key)
        assert long_key not in plugin_mig._SubtitleAgentBridge__load_manual_jobs()
        assert long_key not in plugin_mig._SubtitleAgentBridge__load_captcha_tasks()

        # 3. __submit_captcha_task reloads latest row under lock and does NOT resurrect deleted row
        plugin_mig._SubtitleAgentBridge__upsert_captcha_task(
            task_id="cap_del",
            payload={
                "challenge_id": "ch_del",
                "web_token": "tok_del",
                "media_name": "Del Movie",
                "target_file": str(tmp_path / "del.mkv"),
                "created_at": fresh_ts,
            },
        )

        def _fake_solve(**_kw):
            plugin_mig._SubtitleAgentBridge__delete_captcha_task(task_id="cap_del")
            return b"1\n00:00:01,000 --> 00:00:02,000\nhi\n", "srt", "ok", None

        with monkeypatch.context() as mp:
            mp.setattr(plugin_mig, "_SubtitleAgentBridge__solve_captcha_download", _fake_solve)
            mp.setattr(plugin_mig, "_SubtitleAgentBridge__resolve_target_file_for_write", lambda **_kw: str(tmp_path / "del.mkv"))
            mp.setattr(plugin_mig, "_SubtitleAgentBridge__maybe_auto_sync_timing", lambda **kw: (kw["content"], ""))
            res = plugin_mig._SubtitleAgentBridge__submit_captcha_task(task_id="cap_del", code="1234")
        assert res.success is True
        assert "cap_del" not in plugin_mig._SubtitleAgentBridge__load_captcha_tasks()
    finally:
        plugin_mig.close()
        assert plugin_mig._db_ready_engine is None

    # 4. Class-level RLock default prevents deadlock even when __init__ is bypassed via object.__new__
    bare = object.__new__(mod.SubtitleAgentBridge)
    assert bare._manual_job_lock.acquire(blocking=False)
    try:
        assert bare._manual_job_lock.acquire(blocking=False)
        bare._manual_job_lock.release()
    finally:
        bare._manual_job_lock.release()
    assert bare._captcha_task_lock.acquire(blocking=False)
    try:
        assert bare._captcha_task_lock.acquire(blocking=False)
        bare._captcha_task_lock.release()
    finally:
        bare._captcha_task_lock.release()
