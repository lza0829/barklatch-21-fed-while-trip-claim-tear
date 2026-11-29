"""喂入按钮 × 超时扫描任务 对敲自动化 —— 交错半截不得出现假成功。

喂入（POST /节拍/喂狗）与超时扫描任务（POST /闩/扳闩，reason=超时未喂）在
同一块板上并发对敲多轮。每轮落锤后核：

  * 已喂色与扳闩事件行必须同跳：闩已扳 ⇒ 扳闩事件行在 ∧ 开窗行在 ∧ 成功色灭；
    成功色亮 ⇒ 闩开 ∧ 无扳闩行 ∧ 无开窗 ∧ 本世代已承兑戳在。
  * 同屏不得无缺口装成功：闩已扳而证据行缺失时，缺口必须亮起。
  * 完好缺口关闭（恢复开闩）前后各核一次已喂色回填口径：绑闩臂被否决旧戳
    不得回填绿，新世代重喂才绿；先成臂已承兑戳允许回填。
"""
from __future__ import annotations

import os
import tempfile
import threading

import pytest
from fastapi import HTTPException

import app.db as dbmod
from app.db import init_schema
from app.routers import feeds, latch
from app.services.common import now_iso
from app.services.feed_state import (
    GAP_TORN_OPEN,
    GAP_TORN_TRIP,
    MODE_BIND,
    MODE_PRESTAGE,
    board_feed_posture,
)

ROUNDS = 12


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


def _posture(path, mode, bid=1):
    c = dbmod.connect(path)
    try:
        return board_feed_posture(c, bid, mode=mode)
    finally:
        c.close()


def _evidence(path, bid=1):
    c = dbmod.connect(path)
    try:
        gen = c.execute("SELECT feed_generation g FROM boards WHERE id=?", (bid,)).fetchone()["g"]
        return {
            "generation": gen,
            "latch_state": c.execute("SELECT latch_state s FROM boards WHERE id=?", (bid,)).fetchone()["s"],
            "trip_rows": c.execute(
                "SELECT COUNT(*) c FROM latch_events WHERE board_id=? AND action='扳闩' AND generation=?",
                (bid, gen),
            ).fetchone()["c"],
            "open_windows": c.execute(
                "SELECT COUNT(*) c FROM reset_windows WHERE board_id=? AND status='开窗'", (bid,)
            ).fetchone()["c"],
            "gen_ticks": c.execute(
                "SELECT COUNT(*) c FROM feed_ticks WHERE board_id=? AND generation=?", (bid, gen)
            ).fetchone()["c"],
        }
    finally:
        c.close()


def check_jump_together(path, mode, round_no):
    """已喂色与扳闩事件行同跳核验；不同跳则同屏必须露缺口。"""
    p = _posture(path, mode)
    e = _evidence(path)
    ctx = f"[{mode} 第{round_no}轮] posture={p['feed_led']}/{p['feed_verdict']} evidence={e} gaps={p['gaps']}"
    if p["feed_led"] == "green":
        assert e["latch_state"] == "开闩", f"成功色亮但闩已扳：{ctx}"
        assert e["trip_rows"] == 0 and e["open_windows"] == 0, f"成功色亮但扳闩证据在场：{ctx}"
        assert e["gen_ticks"] >= 1, f"成功色亮但本世代无已承兑戳：{ctx}"
        assert p["gaps"] == [], f"成功色亮但缺口未清：{ctx}"
    if e["latch_state"] == "已扳闩":
        assert p["feed_led"] != "green", f"闩已扳却亮成功色：{ctx}"
        if e["trip_rows"] == 0:
            assert GAP_TORN_TRIP in p["gaps"], f"扳闩行缺失却未亮缺口：{ctx}"
        else:
            assert GAP_TORN_TRIP not in p["gaps"], f"扳闩行在却误报半截缺口：{ctx}"
        assert e["open_windows"] >= 1, f"闩已扳但开窗行空：{ctx}"
    if e["latch_state"] == "开闩" and (e["trip_rows"] or e["open_windows"]):
        assert GAP_TORN_OPEN in p["gaps"], f"开闩留残窗/残行未亮缺口：{ctx}"
    return p, e


def test_feed_button_vs_timeout_scan_knock(dbpath):
    """喂入 × 超时扫描并发对敲：任意交错都不得撕开已喂色与扳闩证据。"""
    path, mode = dbpath
    for round_no in range(1, ROUNDS + 1):
        barrier = threading.Barrier(2)

        def feed_hit():
            barrier.wait()
            try:
                feeds.feed(feeds.FeedIn(board_id=1, source="喂入按钮"))
            except HTTPException:
                pass  # 绑闩臂闩已扳时 409 是合法结局，留痕已核

        def scan_hit():
            barrier.wait()
            try:
                latch.trip_latch(latch.TripIn(board_id=1, reason="超时未喂"))
            except HTTPException:
                pass

        threads = [threading.Thread(target=feed_hit), threading.Thread(target=scan_hit)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        # 落锤后：已喂色与扳闩事件行必须同跳，否则缺口必亮。
        p, _ = check_jump_together(path, mode, round_no)
        assert p["latch_state"] == "已扳闩", "超时扫描每轮都应落闩"

        # 完好缺口关闭前：成功色不得亮。
        assert p["feed_led"] != "green"

        # 关闭缺口（恢复开闩，世代+1）后各核一次回填口径。
        latch.recover_latch(latch.TripIn(board_id=1, reason="人工恢复"))
        p = _posture(path, mode)
        assert p["gaps"] == [], f"恢复后不得残留缺口：{p['gaps']}"
        if mode == MODE_BIND:
            assert p["feed_led"] != "green", "绑闩臂：被否决旧戳不得回填成功色"
        else:
            assert p["feed_led"] == "green", "先成臂：已承兑戳允许回填"

        # 新世代重喂：成功色须与证据同跳亮起。
        try:
            feeds.feed(feeds.FeedIn(board_id=1, source="喂入按钮"))
        except HTTPException as e:  # pragma: no cover - 不应发生
            pytest.fail(f"开闩新世代喂狗被拒：{e.detail}")
        p, e = _posture(path, mode), _evidence(path)
        assert p["feed_led"] == "green", f"重喂后成功色须亮：{p}"
        assert e["gen_ticks"] >= 1 and e["trip_rows"] == 0 and e["open_windows"] == 0
