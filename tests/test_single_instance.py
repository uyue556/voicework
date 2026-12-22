"""单实例守卫单测（真实 Windows 互斥体 + QLocalServer/QLocalSocket，offscreen）。"""
from __future__ import annotations

import os
import sys
import time
import uuid
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from voicework.single_instance import SingleInstanceGuard

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="单实例守卫针对 Windows")


@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    yield app


def _names() -> tuple[str, str]:
    suf = uuid.uuid4().hex[:10]
    return f"Local\\voicework-test-mutex-{os.getpid()}-{suf}", f"voicework-test-pipe-{os.getpid()}-{suf}"


def test_mutex_blocks_second_instance_and_releases(qapp):
    m, p = _names()
    g1 = SingleInstanceGuard(m, p)
    g2 = SingleInstanceGuard(m, p)
    assert g1.try_acquire() is True
    try:
        assert g2.try_acquire() is False
    finally:
        g1.release()
    assert g2.try_acquire() is True
    g2.release()


def test_second_instance_notifies_first_and_gets_shown(qapp):
    m, p = _names()
    first = SingleInstanceGuard(m, p)
    assert first.try_acquire() is True
    got: list[str] = []
    assert first.start_server(got.append) is True
    try:
        # 真实场景里第二个实例在另一个进程：用子进程发起通知，主进程泵事件循环充当首个实例
        import subprocess

        src = str(Path(__file__).resolve().parents[1] / "src")
        code = (
            f"import sys; sys.path.insert(0, {src!r})\n"
            "from voicework.single_instance import SingleInstanceGuard\n"
            f"g = SingleInstanceGuard({m!r}, {p!r})\n"
            "print('acquired=', g.try_acquire())\n"
            "print('notified=', g.notify_existing('show:chat', timeout=3.0))\n"
        )
        proc = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        deadline = time.time() + 8.0
        while proc.poll() is None and time.time() < deadline:
            qapp.processEvents()
            time.sleep(0.01)
        # 子进程退出前可能还有最后一批事件待处理
        for _ in range(30):
            qapp.processEvents()
            if got:
                break
            time.sleep(0.01)
        out, err = proc.communicate(timeout=5)
        assert proc.returncode == 0, err
        assert "acquired= False" in out and "notified= True" in out, out
        assert got == ["show:chat"]
    finally:
        first.release()


def test_notify_without_server_returns_false(qapp):
    _m, p = _names()
    g = SingleInstanceGuard(f"Local\\voicework-test-unused-{uuid.uuid4().hex[:8]}", p)
    assert g.notify_existing("show", timeout=0.3) is False
