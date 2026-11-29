from __future__ import annotations
from datetime import datetime, timedelta, timezone
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from app.db import db, txn
from app.services.common import emit, now_iso, row_to_dict, rows_to_list
from app.services.feed_state import (
    MODE_PRESTAGE,
    board_feed_posture,
    feed_latch_mode,
    setting,
)
from app.services import feedtrip_shade

router = APIRouter(tags=["复位闩"])


class TripIn(BaseModel):
    board_id: int
    reason: str = "超时未喂"


@router.get("/闩事件")
def list_latch_events(board_id: int | None = None):
    with db() as conn:
        if board_id is None:
            rows = conn.execute("SELECT * FROM latch_events ORDER BY id DESC LIMIT 80").fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM latch_events WHERE board_id=? ORDER BY id DESC LIMIT 80",
                (board_id,),
            ).fetchall()
        return rows_to_list(rows)


def _panel_trip_impl(body: TripIn):
    with txn() as conn:
        b = conn.execute("SELECT * FROM boards WHERE id=?", (body.board_id,)).fetchone()
        if not b:
            raise HTTPException(404, "板不存在")
        if b["latch_state"] == "已扳闩":
            raise HTTPException(409, "已经扳闩")
        now = now_iso()
        gen = b["feed_generation"]
        conn.execute(
            "UPDATE boards SET latch_state='已扳闩' WHERE id=?",
            (body.board_id,),
        )
        cur = conn.execute(
            "INSERT INTO latch_events(board_id, action, generation, at, detail) VALUES (?,?,?,?,?)",
            (body.board_id, "扳闩", gen, now, body.reason),
        )
        win_sec = int(setting(conn, "reset_window_sec", "20"))
        closes = (datetime.now(timezone.utc) + timedelta(seconds=win_sec)).replace(microsecond=0).isoformat()
        wcur = conn.execute(
            "INSERT INTO reset_windows(board_id, status, opened_at, closes_at, forbid_write) VALUES (?,?,?,?,1)",
            (body.board_id, "开窗", now, closes),
        )

        mode = feed_latch_mode(conn)
        red_id = None
        if mode == MODE_PRESTAGE:
            # 先成臂：闩一扳，若该世代已有喂狗且尚无红账，必须同事务补挂红闩账。
            # 这样「先落绿再挂红闩账」在任何读侧快照上都不会出现无红账的绿。
            tick = conn.execute(
                "SELECT * FROM feed_ticks WHERE board_id=? AND generation=? ORDER BY id DESC LIMIT 1",
                (body.board_id, gen),
            ).fetchone()
            if tick is not None:
                open_red = conn.execute(
                    "SELECT * FROM miss_ledgers WHERE board_id=? AND status='待补' AND red_feed=1 "
                    "ORDER BY id LIMIT 1",
                    (body.board_id,),
                ).fetchone()
                if open_red is None:
                    lcur = conn.execute(
                        "INSERT INTO miss_ledgers(board_id, status, opened_at, detail, red_feed) "
                        "VALUES (?,?,?,?,1)",
                        (body.board_id, "待补", now,
                         f"先成臂红闩账：扳闩时已落绿，世代{gen}"),
                    )
                    red_id = lcur.lastrowid
                else:
                    red_id = open_red["id"]
                # 把该世代最近一条已落喂裁决标红，使节拍页旁读可见红闩。
                conn.execute(
                    "UPDATE feed_verdicts SET verdict=?, red_ledger_id=?, "
                    "reason=? WHERE id=(SELECT id FROM feed_verdicts WHERE board_id=? AND "
                    "generation=? AND tick_id IS NOT NULL ORDER BY id DESC LIMIT 1)",
                    ("先成挂红", red_id,
                     f"扳闩后补记红闩，红账#{red_id}", body.board_id, gen),
                )
                conn.execute(
                    "UPDATE miss_ledgers SET feed_verdict_id=(SELECT id FROM feed_verdicts "
                    "WHERE board_id=? AND generation=? ORDER BY id DESC LIMIT 1) WHERE id=?",
                    (body.board_id, gen, red_id),
                )
        else:
            # 绑闩臂：该世代已有的喂狗节拍不得再算已喂——写一条可核否决裁决，
            # 让节拍页与对读屏重放出「被扳闩否决」而不是亮绿。
            tick = conn.execute(
                "SELECT * FROM feed_ticks WHERE board_id=? AND generation=? ORDER BY id DESC LIMIT 1",
                (body.board_id, gen),
            ).fetchone()
            if tick is not None:
                conn.execute(
                    "INSERT INTO feed_verdicts(board_id, generation, tick_id, verdict, reason, mode, "
                    "latch_state, red_ledger_id, at) VALUES (?,?,?,?,?,?,?,?,?)",
                    (body.board_id, gen, tick["id"], "被扳闩否决",
                     "扳闩与喂狗同窗：闩已扳，整笔不标已喂", mode, "已扳闩", None, now),
                )

        if setting(conn, "miss_auto_open", "1") == "1":
            conn.execute(
                "INSERT INTO miss_ledgers(board_id, status, opened_at, detail) VALUES (?,?,?,?)",
                (body.board_id, "待补", now, f"扳闩触发漏喂缺口：{body.reason}"),
            )
        emit(
            conn, "扳闩",
            f"板#{body.board_id} {body.reason}，开复位窗{win_sec}s"
            + (f"，红账#{red_id}" if red_id else ""),
            str(cur.lastrowid),
        )
        return {
            "latch": row_to_dict(conn.execute("SELECT * FROM latch_events WHERE id=?", (cur.lastrowid,)).fetchone()),
            "window": row_to_dict(conn.execute("SELECT * FROM reset_windows WHERE id=?", (wcur.lastrowid,)).fetchone()),
            "board": row_to_dict(conn.execute("SELECT * FROM boards WHERE id=?", (body.board_id,)).fetchone()),
            "已喂灯": board_feed_posture(conn, body.board_id, mode=mode),
        }


def _panel_recover_impl(body: TripIn):
    with txn() as conn:
        b = conn.execute("SELECT * FROM boards WHERE id=?", (body.board_id,)).fetchone()
        if not b:
            raise HTTPException(404, "板不存在")
        if b["latch_state"] != "已扳闩":
            raise HTTPException(409, "当前未扳闩")
        now = now_iso()
        new_gen = b["feed_generation"] + 1
        conn.execute(
            "UPDATE boards SET latch_state='开闩', feed_generation=?, last_feed_at=? WHERE id=?",
            (new_gen, now, body.board_id),
        )
        conn.execute(
            "UPDATE reset_windows SET status='关窗', closes_at=? WHERE board_id=? AND status='开窗'",
            (now, body.board_id),
        )
        cur = conn.execute(
            "INSERT INTO latch_events(board_id, action, generation, at, detail) VALUES (?,?,?,?,?)",
            (body.board_id, "恢复", new_gen, now, body.reason or "人工恢复"),
        )
        emit(conn, "恢复", f"板#{body.board_id} 世代→{new_gen}", str(cur.lastrowid))
        return {
            "board": row_to_dict(conn.execute("SELECT * FROM boards WHERE id=?", (body.board_id,)).fetchone()),
            "已喂灯": board_feed_posture(conn, body.board_id, mode=feed_latch_mode(conn)),
        }

@router.post("/闩/扳闩")
def trip_latch(body: TripIn):
    out = _panel_trip_impl(body)
    if not isinstance(out, dict):
        return out
    if out.get("错误") or out.get("ok") is False:
        return out
    with db() as _sc:
        return feedtrip_shade.after_action(_sc, out)

@router.post("/闩/恢复")
def recover_latch(body: TripIn):
    out = _panel_recover_impl(body)
    if not isinstance(out, dict):
        return out
    if out.get("错误") or out.get("ok") is False:
        return out
    with db() as _sc:
        return feedtrip_shade.after_action(_sc, out)

