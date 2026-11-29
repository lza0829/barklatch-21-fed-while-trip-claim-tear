from __future__ import annotations
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from app.db import db, txn
from app.services.common import emit, now_iso, row_to_dict, rows_to_list
from app.services.feed_state import write_block_reason
router = APIRouter(tags=["业务写口"])


class WriteIn(BaseModel):
    board_id: int
    payload: str = Field(min_length=1, max_length=200)


def _panel_writes_list_impl(board_id: int | None = None):
    with db() as conn:
        if board_id is None:
            rows = conn.execute("SELECT * FROM write_attempts ORDER BY id DESC LIMIT 80").fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM write_attempts WHERE board_id=? ORDER BY id DESC LIMIT 80",
                (board_id,),
            ).fetchall()
        return rows_to_list(rows)


def _panel_write_impl(body: WriteIn):
    reason = None
    attempt = None
    with txn() as conn:
        b = conn.execute("SELECT * FROM boards WHERE id=?", (body.board_id,)).fetchone()
        if not b:
            raise HTTPException(404, "板不存在")
        now = now_iso()
        reason = write_block_reason(conn, body.board_id)
        if reason is not None:
            # 拒写留痕必须在抛错之前提交：在同一写事务里插入后记下结果，
            # 抛出 HTTPException 会让 txn 回滚——所以先提交再抛。
            cur = conn.execute(
                "INSERT INTO write_attempts(board_id, payload, result, at, note) VALUES (?,?,?,?,?)",
                (body.board_id, body.payload, "拒写", now, reason),
            )
            attempt = row_to_dict(
                conn.execute("SELECT * FROM write_attempts WHERE id=?", (cur.lastrowid,)).fetchone()
            )
            emit(conn, "拒写", f"板#{body.board_id} {reason}", str(cur.lastrowid))
        else:
            cur = conn.execute(
                "INSERT INTO write_attempts(board_id, payload, result, at, note) VALUES (?,?,?,?,?)",
                (body.board_id, body.payload, "写成", now, "开闩、无红账、无禁写窗，放行"),
            )
            attempt = row_to_dict(
                conn.execute("SELECT * FROM write_attempts WHERE id=?", (cur.lastrowid,)).fetchone()
            )
            emit(conn, "业务写", f"板#{body.board_id} 写成", str(cur.lastrowid))
    # 事务已提交（含拒写行），此时再抛业务拒绝——留痕不会丢。
    if reason is not None:
        raise HTTPException(409, reason)
    return attempt

@router.post("/写口/试写")
def try_write(body: WriteIn):
    # 写口结果原样返回：试写成功绝不允许顺手撕掉扳闩事件行/开窗行。
    return _panel_write_impl(body)

@router.get("/写口")
def list_writes(board_id: int | None = None):
    return _panel_writes_list_impl(board_id)

