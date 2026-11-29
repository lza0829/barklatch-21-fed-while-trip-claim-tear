from __future__ import annotations
from fastapi import APIRouter, HTTPException
from app.db import db
from app.services.common import row_to_dict, rows_to_list
from app.services.feed_state import board_feed_posture, feed_latch_mode, write_block_reason
from app.services import feedtrip_shade
from app.services import feedtrip_shade_ledger
from app.services import feedtrip_shade_panel

router = APIRouter(tags=["对读屏"])


def _board_ids(conn) -> list[int]:
    return [r["id"] for r in conn.execute("SELECT id FROM boards ORDER BY id").fetchall()]


def _panel_align_impl():
    with db() as conn:
        mode = feed_latch_mode(conn)
        boards = rows_to_list(conn.execute("SELECT * FROM boards ORDER BY id").fetchall())
        postures = [board_feed_posture(conn, bid, mode=mode) for bid in _board_ids(conn)]
        open_windows = rows_to_list(
            conn.execute("SELECT * FROM reset_windows WHERE status='开窗' ORDER BY id").fetchall()
        )
        open_miss = rows_to_list(
            conn.execute("SELECT * FROM miss_ledgers WHERE status='待补' ORDER BY id").fetchall()
        )
        recent_feeds = rows_to_list(
            conn.execute("SELECT * FROM feed_ticks ORDER BY id DESC LIMIT 12").fetchall()
        )
        recent_verdicts = rows_to_list(
            conn.execute("SELECT * FROM feed_verdicts ORDER BY id DESC LIMIT 24").fetchall()
        )
        recent_writes = rows_to_list(
            conn.execute("SELECT * FROM write_attempts ORDER BY id DESC LIMIT 12").fetchall()
        )
        recent_latch = rows_to_list(
            conn.execute("SELECT * FROM latch_events ORDER BY id DESC LIMIT 24").fetchall()
        )
        # 互证矩阵：每块板的已喂灯、闩态、开窗、红账、缺口、写口闸。
        matrix = []
        for p in postures:
            matrix.append({
                "board_id": p["board_id"],
                "闩态": p["latch_state"],
                "开闩": p["latch_open"],
                "已喂灯": p["feed_led"],
                "已喂结局": p["feed_verdict"],
                "开窗ID": p["open_window_id"],
                "红账ID": p["open_red_ledger_id"],
                "缺口": p["gaps"],
                "写口闸": write_block_reason(conn, p["board_id"], mode=mode),
            })
        return {
            "口径": mode,
            "板卡投影": boards,
            "已喂投影": postures,
            "互证矩阵": matrix,
            "开窗投影": open_windows,
            "待补漏喂": open_miss,
            "近节拍": recent_feeds,
            "近裁决": recent_verdicts,
            "近写口": recent_writes,
            "近闩事件": recent_latch,
        }


@router.get("/对读/板/{board_id}")
def align_board(board_id: int):
    with db() as conn:
        board = row_to_dict(conn.execute("SELECT * FROM boards WHERE id=?", (board_id,)).fetchone())
        if not board:
            raise HTTPException(404, "板不存在")
        mode = feed_latch_mode(conn)
        win = row_to_dict(
            conn.execute(
                "SELECT * FROM reset_windows WHERE board_id=? ORDER BY id DESC LIMIT 1",
                (board_id,),
            ).fetchone()
        )
        miss = row_to_dict(
            conn.execute(
                "SELECT * FROM miss_ledgers WHERE board_id=? ORDER BY id DESC LIMIT 1",
                (board_id,),
            ).fetchone()
        )
        last_feed = row_to_dict(
            conn.execute(
                "SELECT * FROM feed_ticks WHERE board_id=? ORDER BY id DESC LIMIT 1",
                (board_id,),
            ).fetchone()
        )
        return {
            "板": board,
            "已喂投影": board_feed_posture(conn, board_id, mode=mode),
            "最近复位窗": win,
            "最近漏喂": miss,
            "最近节拍": last_feed,
            "写口闸": write_block_reason(conn, board_id, mode=mode),
        }

@router.get("/对读")
def align_snapshot():
    out = _panel_align_impl()
    with db() as _sc:
        return feedtrip_shade_panel.panel_align_overlay(feedtrip_shade_ledger.shadow_align_counts(feedtrip_shade.overlay_overview(out, _sc)), _sc)

