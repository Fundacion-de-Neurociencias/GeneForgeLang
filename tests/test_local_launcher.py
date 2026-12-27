"""Unit tests for geneforgelang.web.launcher (unified server launcher)."""

from __future__ import annotations

import signal
import sys
import time
import types

import pytest

from geneforgelang.web import launcher
from geneforgelang.web.launcher import (
    GFLServerManager,
    ServerProcess,
    check_dependencies,
    main,
    print_startup_banner,
    setup_signal_handlers,
)


# ---------------------------------------------------------------------------
# Module level targets (importable/picklable for multiprocessing children)
# ---------------------------------------------------------------------------


def _sleep_target(duration: float = 30.0) -> None:
    """Long running target used to simulate a server process."""
    time.sleep(duration)


def _noop_target() -> None:
    """Immediately returning target."""
    return None


def _crash_target() -> None:
    """Target that raises immediately, simulating a crashing server."""
    raise RuntimeError("simulated server crash")


def _wait_until(predicate, timeout: float = 5.0, interval: float = 0.05) -> bool:
    """Poll ``predicate`` until it is truthy or ``timeout`` elapses."""
    deadline = time.monotonic() + timeout
    while True:
        if predicate():
            return True
        if time.monotonic() >= deadline:
            return bool(predicate())
        time.sleep(interval)


# ---------------------------------------------------------------------------
# Test doubles (used only to exercise logic without spawning real processes)
# ---------------------------------------------------------------------------


class _FakeProcess:
    """Minimal stand-in for ``multiprocessing.Process``."""

    def __init__(self, alive: bool = True):
        self._alive = alive
        self.pid = 4321
        self.terminated = False
        self.killed = False
        self.join_calls = 0

    def is_alive(self) -> bool:
        return self._alive

    def terminate(self) -> None:
        self.terminated = True
        self._alive = False

    def kill(self) -> None:
        self.killed = True
        self._alive = False

    def join(self, timeout=None) -> None:
        self.join_calls += 1
        self._alive = False


class _StubbornProcess(_FakeProcess):
    """Process that ignores terminate() and must be killed."""

    def terminate(self) -> None:
        self.terminated = True  # stays alive on purpose

    def join(self, timeout=None) -> None:
        self.join_calls += 1


class _StubServer(ServerProcess):
    """ServerProcess whose start/stop behaviour is controlled explicitly."""

    def __init__(self, name: str, start_result: bool = True):
        super().__init__(name=name, target_func=_noop_target)
        self.start_result = start_result
        self.start_calls = 0
        self.stop_calls = 0

    def start(self) -> bool:
        self.start_calls += 1
        return self.start_result

    def stop(self, timeout: float = 10.0) -> bool:
        self.stop_calls += 1
        return True


@pytest.fixture
def cleanup():
    """Ensure no stray processes are left behind after a test."""
    processes: list[ServerProcess] = []
    yield processes
    for sp in processes:
        try:
            sp.stop(timeout=2.0)
        except Exception:  # pragma: no cover - best effort cleanup
            pass


# ---------------------------------------------------------------------------
# ServerProcess - construction / defaults
# ---------------------------------------------------------------------------


def test_server_process_defaults():
    sp = ServerProcess(name="api", target_func=_noop_target)
    assert sp.name == "api"
    assert sp.target_func is _noop_target
    assert sp.args == ()
    assert sp.kwargs == {}
    assert sp.process is None
    assert sp.start_time is None


def test_server_process_kwargs_are_preserved():
    kwargs = {"host": "0.0.0.0", "port": 1234}
    sp = ServerProcess(name="web", target_func=_noop_target, kwargs=kwargs)
    assert sp.kwargs == kwargs
    assert sp.kwargs is kwargs


def test_server_process_explicit_none_kwargs_becomes_empty_dict():
    sp = ServerProcess(name="web", target_func=_noop_target, kwargs=None)
    assert sp.kwargs == {}


def test_server_process_args_are_preserved():
    sp = ServerProcess(name="api", target_func=_sleep_target, args=(1.5,))
    assert sp.args == (1.5,)


def test_server_process_is_running_false_before_start():
    sp = ServerProcess(name="api", target_func=_noop_target)
    assert sp.is_running() is False


def test_server_process_uptime_zero_before_start():
    sp = ServerProcess(name="api", target_func=_noop_target)
    assert sp.get_uptime() == 0.0


def test_server_process_stop_without_start_returns_true():
    sp = ServerProcess(name="api", target_func=_noop_target)
    assert sp.stop() is True


# ---------------------------------------------------------------------------
# ServerProcess - lifecycle logic (no real processes)
# ---------------------------------------------------------------------------


def test_is_running_reflects_process_state():
    sp = ServerProcess(name="api", target_func=_noop_target)
    sp.process = _FakeProcess(alive=True)
    assert sp.is_running() is True

    sp.process = _FakeProcess(alive=False)
    assert sp.is_running() is False


def test_get_uptime_is_positive_while_running():
    sp = ServerProcess(name="api", target_func=_noop_target)
    sp.process = _FakeProcess(alive=True)
    sp.start_time = time.time() - 1.0
    assert sp.get_uptime() >= 1.0


def test_get_uptime_is_zero_when_process_not_running():
    sp = ServerProcess(name="api", target_func=_noop_target)
    sp.process = _FakeProcess(alive=False)
    sp.start_time = time.time() - 1.0
    assert sp.get_uptime() == 0.0


def test_stop_terminates_running_process():
    sp = ServerProcess(name="api", target_func=_noop_target)
    fake = _FakeProcess(alive=True)
    sp.process = fake
    sp.start_time = time.time()

    assert sp.stop(timeout=1.0) is True
    assert fake.terminated is True
    assert sp.is_running() is False


def test_stop_force_kills_process_that_ignores_terminate():
    sp = ServerProcess(name="api", target_func=_noop_target)
    stubborn = _StubbornProcess(alive=True)
    sp.process = stubborn

    assert sp.stop(timeout=0.1) is True
    assert stubborn.terminated is True
    assert stubborn.killed is True
    assert sp.is_running() is False


def test_stop_returns_true_when_process_already_finished():
    sp = ServerProcess(name="api", target_func=_noop_target)
    fake = _FakeProcess(alive=False)
    sp.process = fake

    assert sp.stop() is True
    assert fake.terminated is False
    assert fake.killed is False


def test_start_returns_false_when_process_creation_fails(monkeypatch):
    class _ExplodingProcess:
        def __init__(self, *args, **kwargs):
            raise RuntimeError("cannot create process")

    class _FakeMP:
        Process = _ExplodingProcess

    monkeypatch.setattr(launcher, "mp", _FakeMP)

    sp = ServerProcess(name="api", target_func=_noop_target)
    assert sp.start() is False
    assert sp.process is None
    assert sp.start_time is None
    assert sp.is_running() is False


# ---------------------------------------------------------------------------
# ServerProcess - real child processes
# ---------------------------------------------------------------------------


def test_server_process_start_and_stop(cleanup):
    sp = ServerProcess(name="api", target_func=_sleep_target, args=(30.0,))
    cleanup.append(sp)

    if not sp.start():
        pytest.skip("multiprocessing cannot spawn child processes here")

    assert sp.start_time is not None
    assert sp.is_running() is True
    assert sp.get_uptime() > 0.0
    assert sp.stop(timeout=10.0) is True
    assert sp.is_running() is False


def test_server_process_child_exception_does_not_break_parent(cleanup):
    sp = ServerProcess(name="crash", target_func=_crash_target)
    cleanup.append(sp)

    if not sp.start():
        pytest.skip("multiprocessing cannot spawn child processes here")

    # The child dies on its own; the parent must stay healthy and usable.
    assert _wait_until(lambda: not sp.is_running(), timeout=10.0) is True
    assert sp.stop(timeout=5.0) is True
    assert sp.is_running() is False


# ---------------------------------------------------------------------------
# GFLServerManager
# ---------------------------------------------------------------------------


def test_manager_initial_state():
    manager = GFLServerManager()
    assert manager.servers == {}
    assert manager.shutdown_requested is False


def test_manager_start_all_with_no_servers_returns_true():
    manager = GFLServerManager()
    assert manager.start_all() is True


def test_manager_start_all_returns_false_when_a_server_fails():
    manager = GFLServerManager()
    good = _StubServer("good", start_result=True)
    bad = _StubServer("bad", start_result=False)
    manager.servers = {"good": good, "bad": bad}

    assert manager.start_all() is False
    assert good.start_calls == 1
    assert bad.start_calls == 1


def test_manager_start_all_returns_true_when_every_server_starts():
    manager = GFLServerManager()
    first = _StubServer("first")
    second = _StubServer("second")
    manager.servers = {"first": first, "second": second}

    assert manager.start_all() is True
    assert first.start_calls == 1
    assert second.start_calls == 1


def test_manager_stop_all_stops_every_server():
    manager = GFLServerManager()
    first = _StubServer("first")
    second = _StubServer("second")
    manager.servers = {"first": first, "second": second}

    manager.stop_all()

    assert first.stop_calls == 1
    assert second.stop_calls == 1


def test_manager_stop_all_with_no_servers_is_safe():
    manager = GFLServerManager()
    manager.stop_all()
    assert manager.servers == {}


def test_add_api_server_handles_missing_dependency(monkeypatch):
    monkeypatch.setitem(sys.modules, "gfl.api_server", None)
    manager = GFLServerManager()

    manager.add_api_server(host="127.0.0.1", port=8000)

    assert "api" not in manager.servers


def test_add_web_interface_handles_missing_dependency(monkeypatch):
    monkeypatch.setitem(sys.modules, "gfl.web_interface", None)
    manager = GFLServerManager()

    manager.add_web_interface(host="127.0.0.1", port=7860)

    assert "web" not in manager.servers


def test_add_api_server_registers_configured_server(monkeypatch):
    fake_pkg = types.ModuleType("gfl")
    fake_pkg.__path__ = []  # type: ignore[attr-defined]
    fake_module = types.ModuleType("gfl.api_server")
    fake_module.run_server = lambda **kwargs: None  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "gfl", fake_pkg)
    monkeypatch.setitem(sys.modules, "gfl.api_server", fake_module)

    manager = GFLServerManager()
    manager.add_api_server(host="0.0.0.0", port=9001, reload=True)

    assert "api" in manager.servers
    assert manager.servers["api"].name == "api"
    assert manager.servers["api"].kwargs == {
        "host": "0.0.0.0",
        "port": 9001,
        "reload": True,
    }


def test_add_web_interface_registers_configured_server(monkeypatch):
    fake_pkg = types.ModuleType("gfl")
    fake_pkg.__path__ = []  # type: ignore[attr-defined]
    fake_module = types.ModuleType("gfl.web_interface")
    fake_module.launch_web_interface = (
        lambda **kwargs: None  # type: ignore[attr-defined]
    )
    monkeypatch.setitem(sys.modules, "gfl", fake_pkg)
    monkeypatch.setitem(sys.modules, "gfl.web_interface", fake_module)

    manager = GFLServerManager()
    manager.add_web_interface(host="127.0.0.1", port=7861, share=True, debug=True)

    assert "web" in manager.servers
    assert manager.servers["web"].kwargs == {
        "server_name": "127.0.0.1",
        "server_port": 7861,
        "share": True,
        "debug": True,
    }


# ---------------------------------------------------------------------------
# Module level helpers
# ---------------------------------------------------------------------------


def test_check_dependencies_returns_boolean_flags():
    deps = check_dependencies()
    assert isinstance(deps, dict)
    for key in ("fastapi", "gradio", "gfl_api"):
        assert key in deps
        assert isinstance(deps[key], bool)


def test_print_startup_banner_writes_output(capsys):
    config = {
        "api_enabled": True,
        "web_enabled": True,
        "api_host": "127.0.0.1",
        "api_port": 8000,
        "web_host": "0.0.0.0",
        "web_port": 7860,
        "debug": False,
        "reload": False,
        "share": False,
    }
    print_startup_banner(config)
    assert capsys.readouterr().out.strip() != ""


def test_setup_signal_handlers_installs_handler():
    manager = GFLServerManager()
    previous = signal.getsignal(signal.SIGINT)
    try:
        setup_signal_handlers(manager)
    except (ValueError, OSError, AttributeError) as exc:  # platform limitation
        pytest.skip(f"signal handling unavailable: {exc}")
    try:
        assert signal.getsignal(signal.SIGINT) is not previous
    finally:
        signal.signal(signal.SIGINT, previous)


# ---------------------------------------------------------------------------
# main()
# ---------------------------------------------------------------------------


def test_main_check_deps_reports_status_and_returns_none(monkeypatch, capsys):
    monkeypatch.setattr(
        launcher,
        "check_dependencies",
        lambda: {"fastapi": True, "gradio": False, "gfl_api": True},
    )
    monkeypatch.setattr(sys, "argv", ["launcher", "--check-deps"])

    assert main() is None

    out = capsys.readouterr().out
    assert "Checking dependencies..." in out
    assert "fastapi" in out
    assert "gradio" in out


def test_main_returns_error_when_fastapi_is_missing(monkeypatch):
    monkeypatch.setattr(
        launcher,
        "check_dependencies",
        lambda: {"fastapi": False, "gradio": True, "gfl_api": True},
    )
    monkeypatch.setattr(sys, "argv", ["launcher", "--api-only"])

    assert main() == 1


def test_main_returns_error_when_gradio_is_missing(monkeypatch):
    monkeypatch.setattr(
        launcher,
        "check_dependencies",
        lambda: {"fastapi": True, "gradio": False, "gfl_api": True},
    )
    monkeypatch.setattr(sys, "argv", ["launcher", "--web-only"])

    assert main() == 1


def test_main_returns_error_when_gfl_api_is_missing(monkeypatch):
    monkeypatch.setattr(
        launcher,
        "check_dependencies",
        lambda: {"fastapi": True, "gradio": True, "gfl_api": False},
    )
    monkeypatch.setattr(sys, "argv", ["launcher", "--all"])

    assert main() == 1
