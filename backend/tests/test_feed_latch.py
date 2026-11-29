"""已喂 × 扳闩 不变式测试。

覆盖请求中列出的全部场景：扳闩拒已喂、先落绿再挂红闩账、两边同时翻态、
半截无扳闩行、稍后恢复开闩已喂灯是否回填、红闩已喂再试写是否拦、红账关闭后
已喂灯是否回填，以及两臂在叠发夹具下结论相反。
"""
from __future__ import annotations

import os
import tempfile
import threading

import pytest
from fastapi import HTTPException

import app.db as dbmod
from app.db import init_schema
from app.routers import feeds, latch, miss, writes
from app.services.common import now_iso
from app.services.feed_state import (
    MODE_BIND,
    MODE_PRESTAGE,
    board_feed_posture,
    write_block_reason,
)


def _mkdb(mode):
    fd, p = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    c = dbmod.connect_rw(p)
    init_schema(c)
    c.execute(
        "INSERT INTO settings(key,value) VALUES (?,?), (?,?), (?,?), (?,?)",
        ("feed_latch_mode", mode, "miss_auto_open", "1",
         "reset_window_sec", "20", "default_timeout_sec", "8"),
    )
    c.execute(
        "INSERT INTO boards(name,timeout_sec,latch_state,feed_generation,last_feed_at,note) "
        "VALUES ('b',8,'开闩',1,?,'x')",
        (now_iso(),),
    )
    c.close()
    return p


@pytest.fixture(params=[MODE_BIND, MODE_PRESTAGE])
def dbpath(request, monkeypatch):
    p = _mkdb(request.param)
    monkeypatch.setattr(dbmod, "DB_PATH", p)
    yield p, request.param
    for s in ("", "-wal", "-shm"):
        try:
            os.unlink(p + s)
        except FileNotFoundError:
            pass


def posture(path, mode, bid=1):
    c = dbmod.connect(path)
    try:
        return board_feed_posture(c, bid, mode=mode)
    finally:
        c.close()


def feed_ok(bid=1):
    try:
        feeds.feed(feeds.FeedIn(board_id=bid, source="t"))
        return True
    except HTTPException:
        return False


def trip_ok(bid=1):
    try:
        latch.trip_latch(latch.TripIn(board_id=bid, reason="t"))
        return True
    except HTTPException:
        return False


def test_invariant_never_green_while_tripped(dbpath):
    path, mode = dbpath
    feed_ok()
    trip_ok()
    p = posture(path, mode)
    assert p["latch_state"] == "已扳闩"
    assert p["feed_led"] != "green", "闩已扳时不得亮已喂绿"


def test_bind_rejects_feed_after_trip(dbpath):
    path, mode = dbpath
    if mode != MODE_BIND:
        pytest.skip("绑闩臂专属")
    trip_ok()
    assert feed_ok() is False
    # 否决留痕必须已提交（不被回滚）
    c = dbmod.connect(path)
    n = c.execute(
        "SELECT COUNT(*) c FROM feed_verdicts WHERE board_id=1 AND tick_id IS NULL"
    ).fetchone()["c"]
    c.close()
    assert n == 1


def test_prestage_feed_after_trip_leds_red_account(dbpath):
    path, mode = dbpath
    if mode != MODE_PRESTAGE:
        pytest.skip("先成臂专属")
    trip_ok()
    assert feed_ok() is True
    p = posture(path, mode)
    assert p["feed_led"] == "amber"
    assert p["open_red_ledger_id"] is not None, "先成臂先落已喂必须挂红账"


def test_overlap_arms_disagree(dbpath):
    path, mode = dbpath
    feed_ok()
    trip_ok()
    p = posture(path, mode)
    if mode == MODE_BIND:
        assert p["feed_led"] == "red" and p["feed_verdict"] == "被扳闩否决"
    else:
        assert p["feed_led"] == "amber" and p["open_red_ledger_id"] is not None


def test_half_trip_gap(dbpath):
    path, mode = dbpath
    c = dbmod.connect_rw(path)
    c.execute("UPDATE boards SET latch_state='已扳闩' WHERE id=1")
    c.close()
    p = posture(path, mode)
    assert "半截无扳闩行" in p["gaps"]
    assert p["feed_led"] != "green"


def test_recover_refills(dbpath):
    path, mode = dbpath
    feed_ok()
    trip_ok()
    assert posture(path, mode)["feed_led"] != "green"
    latch.recover_latch(latch.TripIn(board_id=1, reason="r"))
    feed_ok()
    p = posture(path, mode)
    assert p["latch_state"] == "开闩"
    assert p["feed_led"] == "green"


def test_red_feed_blocks_write_and_audits(dbpath):
    path, mode = dbpath
    feed_ok()
    trip_ok()
    with pytest.raises(HTTPException) as ei:
        writes.try_write(writes.WriteIn(board_id=1, payload="cfg=1"))
    assert ei.value.status_code == 409
    c = dbmod.connect(path)
    n = c.execute(
        "SELECT COUNT(*) c FROM write_attempts WHERE board_id=1 AND result='拒写'"
    ).fetchone()["c"]
    c.close()
    assert n == 1, "拒写留痕不得被事务回滚吞掉"


def test_close_red_then_refill(dbpath):
    path, mode = dbpath
    if mode != MODE_PRESTAGE:
        pytest.skip("红账回填是先成臂专属")
    feed_ok()
    trip_ok()
    before = posture(path, mode)
    assert before["open_red_ledger_id"] is not None
    miss.close_miss(miss.CloseIn(ledger_id=before["open_red_ledger_id"]))
    after = posture(path, mode)
    # 红账已关，但闩仍扳：灯不得回填绿；写口仍受闩拦。
    assert after["feed_led"] != "green"
    assert writable(path, mode) is False
    latch.recover_latch(latch.TripIn(board_id=1, reason="r"))
    assert posture(path, mode)["feed_led"] == "green"


def writable(path, mode):
    c = dbmod.connect(path)
    try:
        return write_block_reason(c, 1, mode=mode) is None
    finally:
        c.close()


def test_concurrent_feed_trip_no_green(dbpath):
    """喂狗与扳闩并发：任意交错都不得出现闩已扳却亮绿。"""
    path, mode = dbpath
    for _ in range(10):
        barrier = threading.Barrier(2)
        errs = []

        def f():
            barrier.wait()
            try:
                feeds.feed(feeds.FeedIn(board_id=1, source="c"))
            except HTTPException:
                errs.append("feed")

        def t():
            barrier.wait()
            try:
                latch.trip_latch(latch.TripIn(board_id=1, reason="c"))
            except HTTPException:
                errs.append("trip")

        th = [threading.Thread(target=f), threading.Thread(target=t)]
        [x.start() for x in th]
        [x.join() for x in th]
        p = posture(path, mode)
        if p["latch_state"] == "已扳闩":
            assert p["feed_led"] != "green"
        # 复位，供下一轮
        if p["latch_state"] == "已扳闩":
            latch.recover_latch(latch.TripIn(board_id=1, reason="reset"))
