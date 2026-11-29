from __future__ import annotations
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from app.db import db, txn
from app.services.common import emit, now_iso, row_to_dict, rows_to_list
from app.services.feed_state import (
    VERDICT_FED,
    adjudicate_feed,
    board_feed_posture,
    feed_latch_mode,
    open_red_ledger,
    open_window,
    scope_trip,
)
from app.services import feedtrip_shade
from app.services import feedtrip_shade_ledger

router = APIRouter(tags=["喂狗节拍"])


class FeedIn(BaseModel):
    board_id: int
    source: str = Field(default="人工")


def _panel_ticks_impl(board_id: int | None = None):
    with db() as conn:
        if board_id is None:
            rows = conn.execute(
                "SELECT * FROM feed_ticks ORDER BY id DESC LIMIT 80"
            ).fetchall()
            verdicts = conn.execute(
                "SELECT * FROM feed_verdicts ORDER BY id DESC LIMIT 80"
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM feed_ticks WHERE board_id=? ORDER BY id DESC LIMIT 80",
                (board_id,),
            ).fetchall()
            verdicts = conn.execute(
                "SELECT * FROM feed_verdicts WHERE board_id=? ORDER BY id DESC LIMIT 80",
                (board_id,),
            ).fetchall()
        return {"节拍": rows_to_list(rows), "裁决": rows_to_list(verdicts)}


@router.get("/节拍/灯")
def feed_light(board_id: int):
    """节拍页已喂灯：与对读屏共用 board_feed_posture。"""
    with db() as conn:
        posture = board_feed_posture(conn, board_id, mode=feed_latch_mode(conn))
        if not posture:
            raise HTTPException(404, "板不存在")
        return posture


def _panel_feed_impl(body: FeedIn):
    rejected: str | None = None
    result: dict | None = None
    with txn() as conn:
        b = conn.execute("SELECT * FROM boards WHERE id=?", (body.board_id,)).fetchone()
        if not b:
            raise HTTPException(404, "板不存在")

        mode = feed_latch_mode(conn)
        gen = b["feed_generation"]
        trip = scope_trip(conn, body.board_id, gen)
        win = open_window(conn, body.board_id)
        red = open_red_ledger(conn, body.board_id, gen)

        decision = adjudicate_feed(
            mode=mode,
            latch_state=b["latch_state"],
            has_trip=trip is not None,
            has_window=win is not None,
            has_red_ledger=red is not None,
            red_ledger_id=red["id"] if red else None,
        )

        now = now_iso()

        if not decision.accept_tick:
            # 绑闩臂整笔否决：不落节拍、不动 last_feed_at，只留可核否决行。
            cur = conn.execute(
                "INSERT INTO feed_verdicts(board_id, generation, tick_id, verdict, reason, mode, "
                "latch_state, red_ledger_id, at) VALUES (?,?,?,?,?,?,?,?,?)",
                (body.board_id, gen, None, decision.verdict, decision.reason, mode,
                 b["latch_state"], None, now),
            )
            emit(
                conn, "喂狗否决",
                f"板#{body.board_id} 世代{gen} {decision.verdict}：{decision.reason}",
                str(cur.lastrowid),
            )
            rejected = decision.reason
        else:
            cur = conn.execute(
                "INSERT INTO feed_ticks(board_id, generation, at, source) VALUES (?,?,?,?)",
                (body.board_id, gen, now, body.source),
            )
            tick_id = cur.lastrowid

            # 先成臂：闩已扳必须先挂红账，红账与本笔同事务落库，杜绝「先绿后红」缺口。
            red_id = decision.red_ledger_id
            if decision.needs_red_ledger:
                lcur = conn.execute(
                    "INSERT INTO miss_ledgers(board_id, status, opened_at, detail, red_feed) "
                    "VALUES (?,?,?,?,1)",
                    (body.board_id, "待补", now,
                     f"先成臂红闩账：喂狗与扳闩叠发（世代{gen}）"),
                )
                red_id = lcur.lastrowid

            vcur = conn.execute(
                "INSERT INTO feed_verdicts(board_id, generation, tick_id, verdict, reason, mode, "
                "latch_state, red_ledger_id, at) VALUES (?,?,?,?,?,?,?,?,?)",
                (body.board_id, gen, tick_id, decision.verdict, decision.reason, mode,
                 b["latch_state"], red_id, now),
            )
            if red_id is not None:
                conn.execute(
                    "UPDATE miss_ledgers SET feed_verdict_id=? WHERE id=?",
                    (vcur.lastrowid, red_id),
                )

            # 绑闩臂已喂必然带开闩：只在该前提下刷新 last_feed_at。
            if decision.verdict == VERDICT_FED:
                conn.execute("UPDATE boards SET last_feed_at=? WHERE id=?", (now, body.board_id))

            emit(
                conn, "喂狗",
                f"板#{body.board_id} 世代{gen} 来源{body.source} → {decision.verdict}"
                + (f"（红账#{red_id}）" if red_id else ""),
                str(tick_id),
            )
            tick = row_to_dict(
                conn.execute("SELECT * FROM feed_ticks WHERE id=?", (tick_id,)).fetchone()
            )
            verdict = row_to_dict(
                conn.execute("SELECT * FROM feed_verdicts WHERE id=?", (vcur.lastrowid,)).fetchone()
            )
            result = {
                "节拍": tick,
                "裁决": verdict,
                "已喂灯": board_feed_posture(conn, body.board_id, mode=mode),
            }
    # 事务已提交（含否决行），此时再抛业务拒绝——否决留痕不会丢。
    if rejected is not None:
        raise HTTPException(409, rejected)
    return result

@router.post("/节拍/喂狗")
def feed(body: FeedIn):
    out = _panel_feed_impl(body)
    if not isinstance(out, dict):
        return out
    if out.get("错误") or out.get("ok") is False:
        return out
    with db() as _sc:
        return feedtrip_shade_ledger.mirror_receipt(_sc, feedtrip_shade.after_action(_sc, out))

@router.get("/节拍")
def list_ticks(board_id: int | None = None):
    out = _panel_ticks_impl(board_id)
    with db() as _sc:
        return feedtrip_shade.overlay_overview(out, _sc)

