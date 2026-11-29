"""已喂 × 扳闩 互证矩阵。

在隔离的共享内存库上，用真实的端点处理函数跑同一组夹具，两臂（绑闩臂 / 先成臂）
各跑一遍，产出可对读的矩阵。所有判定都走 services.feed_state 的唯一口径，
不在这里复刻任何业务规则。
"""
from __future__ import annotations

import os
import threading

import app.db as dbmod
from app.db import init_schema, txn
from app.routers import feeds, latch, miss, writes
from app.services.feed_state import (
    MODE_BIND,
    MODE_PRESTAGE,
    board_feed_posture,
    write_block_reason,
)
from app.services.common import now_iso
from fastapi import HTTPException

_RUN_LOCK = threading.Lock()
_KEEPERS: dict[str, object] = {}
_seq = [0]


def _fresh_db(mode: str) -> str:
    """建一块隔离的共享内存库，返回其 URI。

    用 file:...?mode=memory&cache=shared 取代临时文件：每场景一次 schema 建立
    在纯内存里是毫秒级，且无需清理落盘文件。keeper 常驻保持库存活，所有经
    dbmod.connect*() 的新连接共用同一块内存库。
    """
    _seq[0] += 1
    uri = f"file:barklatch-sim-{os.getpid()}-{_seq[0]}?mode=memory&cache=shared"
    keeper = dbmod.connect_rw(uri)
    init_schema(keeper)
    keeper.execute(
        "INSERT INTO settings(key, value) VALUES (?,?),(?,?),(?,?),(?,?)",
        ("default_timeout_sec", "8", "reset_window_sec", "20",
         "miss_auto_open", "1", "feed_latch_mode", mode),
    )
    keeper.execute(
        "INSERT INTO boards(name, timeout_sec, latch_state, feed_generation, last_feed_at, note) "
        "VALUES (?,?,?,?,?,?)",
        ("夹具板", 8, "开闩", 1, now_iso(), "scenario"),
    )
    _KEEPERS[uri] = keeper
    return uri


def _drop_db(uri: str) -> None:
    k = _KEEPERS.pop(uri, None)
    if k is not None:
        k.close()


def _call(fn, body=None, **kw):
    """调用真实处理函数，返回 (ok, payload)。HTTPException 视为业务拒绝。"""
    try:
        if body is not None:
            return True, fn(body)
        return True, fn(**kw)
    except HTTPException as e:
        return False, {"status": e.status_code, "detail": e.detail}


def _posture(conn_path: str, mode: str, board_id: int = 1) -> dict:
    with txn(conn_path) as conn:
        p = board_feed_posture(conn, board_id, mode=mode)
        p["写口闸"] = write_block_reason(conn, board_id, mode=mode)
        return p


def _short(p: dict) -> dict:
    return {
        "已喂灯": p.get("feed_led"),
        "已喂结局": p.get("feed_verdict"),
        "闩态": p.get("latch_state"),
        "开窗ID": p.get("open_window_id"),
        "红账ID": p.get("open_red_ledger_id"),
        "缺口": p.get("gaps"),
        "写口闸": p.get("写口闸"),
    }


def _scenario_overlap(mode: str, path: str) -> dict:
    """叠发夹具：先喂狗（开闩），随即同窗扳闩。"""
    ok_feed, feed_res = _call(feeds.feed, feeds.FeedIn(board_id=1, source="夹具"))
    ok_trip, trip_res = _call(latch.trip_latch, latch.TripIn(board_id=1, reason="超时未喂"))
    after = _posture(path, mode)
    return {
        "先喂狗": "成功" if ok_feed else f"拒 {feed_res.get('status')}",
        "后扳闩": "成功" if ok_trip else f"拒 {trip_res.get('status')}",
        "叠发后": _short(after),
    }


def _scenario_trip_then_feed(mode: str, path: str) -> dict:
    """扳闩拒已喂：先扳闩，再喂狗。"""
    _call(latch.trip_latch, latch.TripIn(board_id=1, reason="超时未喂"))
    ok_feed, res = _call(feeds.feed, feeds.FeedIn(board_id=1, source="夹具"))
    after = _posture(path, mode)
    return {
        "扳闩后喂狗": "成功" if ok_feed else f"拒 {res.get('status')}",
        "喂狗返回": res.get("detail") if not ok_feed else "落账",
        "状态": _short(after),
    }


def _scenario_half_trip(mode: str, path: str) -> dict:
    """半截无扳闩行：闩已扳但库里没有扳闩行。"""
    with txn(path) as conn:
        conn.execute("UPDATE boards SET latch_state='已扳闩' WHERE id=1")
    after = _posture(path, mode)
    return {"状态": _short(after)}


def _scenario_recover_refill(mode: str, path: str) -> dict:
    """先喂绿 -> 扳闩 -> 恢复开闩：已喂灯是否回填。"""
    _call(feeds.feed, feeds.FeedIn(board_id=1, source="夹具"))
    before_trip = _posture(path, mode)
    _call(latch.trip_latch, latch.TripIn(board_id=1, reason="超时未喂"))
    after_trip = _posture(path, mode)
    _call(latch.recover_latch, latch.TripIn(board_id=1, reason="人工恢复"))
    after_recover = _posture(path, mode)
    _call(feeds.feed, feeds.FeedIn(board_id=1, source="恢复后再喂"))
    after_feed = _posture(path, mode)
    return {
        "喂后未扳": _short(before_trip),
        "扳闩后": _short(after_trip),
        "恢复未再喂": _short(after_recover),
        "恢复且再喂": _short(after_feed),
    }


def _scenario_red_then_write(mode: str, path: str) -> dict:
    """红闩已喂再试写是否拦。"""
    _call(feeds.feed, feeds.FeedIn(board_id=1, source="夹具"))
    _call(latch.trip_latch, latch.TripIn(board_id=1, reason="超时未喂"))
    ok_w, wres = _call(writes.try_write, writes.WriteIn(board_id=1, payload="cfg=1"))
    with txn(path) as conn:
        n = conn.execute(
            "SELECT COUNT(*) AS c FROM write_attempts WHERE board_id=1 AND result='拒写'"
        ).fetchone()["c"]
    return {
        "试写": "成功" if ok_w else f"拒 {wres.get('status')}",
        "拒写原因": wres.get("detail") if not ok_w else None,
        "拒写留痕数": n,
        "状态": _short(_posture(path, mode)),
    }


def _scenario_close_red_refill(mode: str, path: str) -> dict:
    """红账关闭后已喂灯是否回填。"""
    _call(feeds.feed, feeds.FeedIn(board_id=1, source="夹具"))
    _call(latch.trip_latch, latch.TripIn(board_id=1, reason="超时未喂"))
    before = _posture(path, mode)
    with txn(path) as conn:
        red = conn.execute(
            "SELECT * FROM miss_ledgers WHERE board_id=1 AND red_feed=1 AND status='待补' "
            "ORDER BY id DESC LIMIT 1"
        ).fetchone()
    closed = None
    if red:
        ok_c, cres = _call(miss.close_miss, miss.CloseIn(ledger_id=red["id"], note="已补"))
        closed = "成功" if ok_c else f"拒 {cres.get('status')}"
    after = _posture(path, mode)
    return {
        "红账ID": red["id"] if red else None,
        "关红账": closed,
        "关前": _short(before),
        "关后": _short(after),
    }


def run_matrix() -> dict:
    """两臂在同一组夹具下各跑一遍。"""
    with _RUN_LOCK:
        old = dbmod.DB_PATH
        scenarios = {
            "叠发（先喂后扳）": _scenario_overlap,
            "扳闩拒已喂": _scenario_trip_then_feed,
            "半截无扳闩行": _scenario_half_trip,
            "恢复开闩回填": _scenario_recover_refill,
            "红闩已喂再试写": _scenario_red_then_write,
            "红账关闭回填": _scenario_close_red_refill,
        }
        out = {}
        try:
            for name, fn in scenarios.items():
                row = {}
                for mode in (MODE_BIND, MODE_PRESTAGE):
                    # 各场景自建隔离内存库；把模块级 DB_PATH 指向它，使真实处理函数
                    # 内部无参 txn()/db() 读写同一份夹具。
                    uri = _fresh_db(mode)
                    dbmod.DB_PATH = uri
                    try:
                        row[mode] = fn(mode, uri)
                    finally:
                        dbmod.DB_PATH = old
                        _drop_db(uri)
                out[name] = row
        finally:
            dbmod.DB_PATH = old

    # 叠发对照：两臂结论必须相反。
    overlap = out["叠发（先喂后扳）"]
    bind_v = overlap[MODE_BIND]["叠发后"]["已喂结局"]
    pre_v = overlap[MODE_PRESTAGE]["叠发后"]["已喂结局"]
    bind_led = overlap[MODE_BIND]["叠发后"]["已喂灯"]
    pre_led = overlap[MODE_PRESTAGE]["叠发后"]["已喂灯"]
    return {
        "夹具": out,
        "叠发对照": {
            "绑闩臂": {"已喂结局": bind_v, "已喂灯": bind_led},
            "先成臂": {"已喂结局": pre_v, "已喂灯": pre_led},
            "结论相反": bind_led != pre_led or bind_v != pre_v,
            "说明": "绑闩臂不得标已喂（红）；先成臂可标已喂但必须挂红账（琥珀）。",
        },
    }
