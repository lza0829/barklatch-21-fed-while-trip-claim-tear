#!/usr/bin/env python3
"""交错半截脚本：喂入按钮 × 超时扫描任务 对敲。

在隔离临时库上，用真实端点处理函数让「喂入」（/节拍/喂狗）与「超时扫描」
（/闩/扳闩，reason=超时未喂）并发对敲 --rounds 轮，每轮落锤后核：

  * 已喂色与扳闩事件行同跳（闩已扳 ⇒ 扳闩行在 ∧ 开窗行在 ∧ 成功色灭）；
  * 证据被撕时缺口必亮（缺对拍而无缺口即错账）；
  * 完好缺口关闭（恢复开闩）前后各核一次已喂色回填口径
    （绑闩臂：被否决旧戳不得回填；先成臂：已承兑戳允许回填）。

用法：
    cd backend && python scripts/interleave_half.py [--rounds 12]

退出码：0 = 全部轮次同跳；1 = 发现假成功/证据撕开。
"""
from __future__ import annotations

import argparse
import os
import sys
import tempfile
import threading

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import app.db as dbmod  # noqa: E402
from app.db import init_schema  # noqa: E402
from app.routers import feeds, latch  # noqa: E402
from app.services.common import now_iso  # noqa: E402
from app.services.feed_state import (  # noqa: E402
    GAP_TORN_TRIP,
    MODE_BIND,
    MODE_PRESTAGE,
    board_feed_posture,
)
from fastapi import HTTPException  # noqa: E402


def mkdb(mode: str) -> str:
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


def snapshot(path: str, mode: str) -> dict:
    c = dbmod.connect(path)
    try:
        p = board_feed_posture(c, 1, mode=mode)
        gen = p["generation"]
        e = {
            "trip_rows": c.execute(
                "SELECT COUNT(*) c FROM latch_events WHERE board_id=1 AND action='扳闩' AND generation=?",
                (gen,),
            ).fetchone()["c"],
            "open_windows": c.execute(
                "SELECT COUNT(*) c FROM reset_windows WHERE board_id=1 AND status='开窗'"
            ).fetchone()["c"],
            "gen_ticks": c.execute(
                "SELECT COUNT(*) c FROM feed_ticks WHERE board_id=1 AND generation=?", (gen,)
            ).fetchone()["c"],
        }
        return {"posture": p, "evidence": e}
    finally:
        c.close()


def check_round(path: str, mode: str, round_no: int) -> list[str]:
    """落锤后同跳核验，返回违规清单（空 = 同跳）。"""
    snap = snapshot(path, mode)
    p, e = snap["posture"], snap["evidence"]
    bad: list[str] = []
    ctx = f"{mode} 第{round_no}轮"
    if p["feed_led"] == "green" and (
        p["latch_state"] != "开闩" or e["trip_rows"] or e["open_windows"] or e["gen_ticks"] == 0
    ):
        bad.append(f"{ctx}: 成功色亮但证据不齐 {e}")
    if p["latch_state"] == "已扳闩":
        if p["feed_led"] == "green":
            bad.append(f"{ctx}: 闩已扳却亮成功色")
        if e["trip_rows"] == 0 and GAP_TORN_TRIP not in (p["gaps"] or []):
            bad.append(f"{ctx}: 扳闩事件行空且缺口未亮（错账）")
        if e["open_windows"] == 0:
            bad.append(f"{ctx}: 闩已扳但开窗行空")
    return bad


def knock_one_round(mode: str, round_no: int) -> list[str]:
    barrier = threading.Barrier(2)

    def feed_hit():
        barrier.wait()
        try:
            feeds.feed(feeds.FeedIn(board_id=1, source="喂入按钮"))
        except HTTPException:
            pass

    def scan_hit():
        barrier.wait()
        try:
            latch.trip_latch(latch.TripIn(board_id=1, reason="超时未喂"))
        except HTTPException:
            pass

    ts = [threading.Thread(target=feed_hit), threading.Thread(target=scan_hit)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    return check_round(dbmod.DB_PATH, mode, round_no)


def check_backfill(mode: str, round_no: int) -> list[str]:
    """缺口关闭前后各核一次已喂色回填口径。"""
    bad: list[str] = []
    ctx = f"{mode} 第{round_no}轮"
    before = snapshot(dbmod.DB_PATH, mode)["posture"]
    if before["latch_state"] == "已扳闩" and before["feed_led"] == "green":
        bad.append(f"{ctx}: 缺口关闭前亮成功色")
    latch.recover_latch(latch.TripIn(board_id=1, reason="人工恢复"))
    after = snapshot(dbmod.DB_PATH, mode)["posture"]
    if mode == MODE_BIND and after["feed_led"] == "green":
        bad.append(f"{ctx}: 绑闩臂恢复后被否决旧戳回填绿（不得回填）")
    if mode == MODE_PRESTAGE and after["feed_led"] != "green":
        bad.append(f"{ctx}: 先成臂已承兑戳恢复后未回填绿（应回填）")
    try:
        feeds.feed(feeds.FeedIn(board_id=1, source="喂入按钮"))
    except HTTPException as e:
        bad.append(f"{ctx}: 开闩新世代喂狗被拒 {e.detail}")
        return bad
    refed = snapshot(dbmod.DB_PATH, mode)
    if refed["posture"]["feed_led"] != "green":
        bad.append(f"{ctx}: 新世代重喂后成功色未亮")
    if refed["evidence"]["gen_ticks"] == 0:
        bad.append(f"{ctx}: 新世代重喂后无已承兑戳")
    return bad


def main() -> int:
    ap = argparse.ArgumentParser(description="喂入 × 超时扫描 交错半截对敲")
    ap.add_argument("--rounds", type=int, default=12)
    args = ap.parse_args()

    old = dbmod.DB_PATH
    failures: list[str] = []
    try:
        for mode in (MODE_BIND, MODE_PRESTAGE):
            path = mkdb(mode)
            dbmod.DB_PATH = path
            try:
                for round_no in range(1, args.rounds + 1):
                    bad = knock_one_round(mode, round_no)
                    bad += check_backfill(mode, round_no)
                    mark = "同跳" if not bad else "撕开"
                    print(f"[{mark}] {mode} 第{round_no}/{args.rounds}轮")
                    failures.extend(bad)
            finally:
                dbmod.DB_PATH = old
                for s in ("", "-wal", "-shm"):
                    try:
                        os.unlink(path + s)
                    except FileNotFoundError:
                        pass
    finally:
        dbmod.DB_PATH = old

    if failures:
        print(f"\n对敲失败 {len(failures)} 处：")
        for f in failures:
            print(f"  - {f}")
        return 1
    print(f"\n对敲通过：两臂各 {args.rounds} 轮，已喂色与扳闩事件行全部同跳，缺口关闭前后回填口径正确。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
