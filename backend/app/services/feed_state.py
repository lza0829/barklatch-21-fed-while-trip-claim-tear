"""已喂判定 —— 全局唯一口径（单一定义，两臂共读）。

产品路由已认领为「绑闩臂」（默认）：
  已喂必须带着开闩。闩一扳，整笔不标已喂；完好缺口（缺扳闩行）不得把扳闩后的
  喂狗算成功；读侧已喂灯跟开闩。

「先成臂」仅作为同一夹具下的对照臂存在（板规 feed_latch_mode 切换，只用于互证
矩阵，不改变默认产品语义）：
  可先落已喂，闩暂扳，但必须挂红闩账；红账对读屏与节拍页可核，红账关闭前写口
  须能看见红闩。

两臂共用本模块的裁决 / 重放 / 缺口 / 写闸函数，保证「算不算喂切成」不在不同屏
上分叉。
"""
from __future__ import annotations

from dataclasses import dataclass

# --- 口径常量 ----------------------------------------------------------------

MODE_BIND = "绑闩臂"
MODE_PRESTAGE = "先成臂"
MODES = (MODE_BIND, MODE_PRESTAGE)

LATCH_OPEN = "开闩"
LATCH_TRIPPED = "已扳闩"

VERDICT_FED = "已喂"
VERDICT_LATCHED = "被扳闩否决"
VERDICT_PRESTAGED_RED = "先成挂红"
VERDICT_PRESTAGED_OK = "先成正常"
VERDICT_PRESTAGED_HOLD = "先成待复闩"   # 红账已关但闩未复：灯不回填绿
VERDICT_NONE = "未喂"

# 缺口代码（对读屏互证用）
GAP_TORN_TRIP = "半截无扳闩行"       # 闩已扳但本世代无扳闩行
GAP_TORN_OPEN = "半截开闩留残窗"     # 闩已开但仍有未关复位窗/本世代扳闩行
GAP_RED_MISSING = "红闩已喂缺红账"   # 先成臂：闩已扳却无红账可核
GAP_MODE_MISMATCH = "两臂口径混用"   # 同一板出现两种臂的裁决行


def setting(conn, key: str, default: str) -> str:
    row = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return row["value"] if row else default


def feed_latch_mode(conn) -> str:
    mode = setting(conn, "feed_latch_mode", MODE_BIND)
    return mode if mode in MODES else MODE_BIND


# --- 世代作用域 --------------------------------------------------------------
# 扳闩不改世代；恢复才 +1。故「本世代」= 上次恢复之后，喂狗只与其世代内的扳闩
# 行/复位窗同窗。恢复前的扳闩不否决恢复后的喂。

def scope_trip(conn, board_id: int, generation: int) -> dict | None:
    row = conn.execute(
        "SELECT * FROM latch_events WHERE board_id=? AND generation=? AND action='扳闩' "
        "ORDER BY id DESC LIMIT 1",
        (board_id, generation),
    ).fetchone()
    return dict(row) if row else None


def open_window(conn, board_id: int) -> dict | None:
    row = conn.execute(
        "SELECT * FROM reset_windows WHERE board_id=? AND status='开窗' ORDER BY id DESC LIMIT 1",
        (board_id,),
    ).fetchone()
    return dict(row) if row else None


def open_red_ledger(conn, board_id: int, generation: int | None = None) -> dict | None:
    if generation is None:
        row = conn.execute(
            "SELECT * FROM miss_ledgers WHERE board_id=? AND status='待补' AND red_feed=1 "
            "ORDER BY id DESC LIMIT 1",
            (board_id,),
        ).fetchone()
    else:
        row = conn.execute(
            "SELECT m.* FROM miss_ledgers m JOIN feed_verdicts v ON v.id=m.feed_verdict_id "
            "WHERE m.board_id=? AND m.status='待补' AND m.red_feed=1 AND v.generation=? "
            "ORDER BY m.id DESC LIMIT 1",
            (board_id, generation),
        ).fetchone()
    return dict(row) if row else None


def closed_red_ledger(conn, board_id: int, generation: int | None = None) -> dict | None:
    if generation is None:
        row = conn.execute(
            "SELECT * FROM miss_ledgers WHERE board_id=? AND status='已补' AND red_feed=1 "
            "ORDER BY id DESC LIMIT 1",
            (board_id,),
        ).fetchone()
    else:
        row = conn.execute(
            "SELECT m.* FROM miss_ledgers m JOIN feed_verdicts v ON v.id=m.feed_verdict_id "
            "WHERE m.board_id=? AND m.status='已补' AND m.red_feed=1 AND v.generation=? "
            "ORDER BY m.id DESC LIMIT 1",
            (board_id, generation),
        ).fetchone()
    return dict(row) if row else None


def latest_tick(conn, board_id: int, generation: int | None = None) -> dict | None:
    if generation is None:
        row = conn.execute(
            "SELECT * FROM feed_ticks WHERE board_id=? ORDER BY id DESC LIMIT 1", (board_id,)
        ).fetchone()
    else:
        row = conn.execute(
            "SELECT * FROM feed_ticks WHERE board_id=? AND generation=? ORDER BY id DESC LIMIT 1",
            (board_id, generation),
        ).fetchone()
    return dict(row) if row else None


def latest_verdict(conn, board_id: int, generation: int | None = None) -> dict | None:
    if generation is None:
        row = conn.execute(
            "SELECT * FROM feed_verdicts WHERE board_id=? ORDER BY id DESC LIMIT 1", (board_id,)
        ).fetchone()
    else:
        row = conn.execute(
            "SELECT * FROM feed_verdicts WHERE board_id=? AND generation=? ORDER BY id DESC LIMIT 1",
            (board_id, generation),
        ).fetchone()
    return dict(row) if row else None


# --- 裁决（喂狗落账时用） ----------------------------------------------------

@dataclass
class FeedDecision:
    verdict: str
    accept_tick: bool          # 是否落成有效节拍
    reason: str
    mode: str
    latch_state: str
    needs_red_ledger: bool = False
    red_ledger_id: int | None = None


def adjudicate_feed(
    *,
    mode: str,
    latch_state: str,
    has_trip: bool,
    has_window: bool,
    has_red_ledger: bool,
    red_ledger_id: int | None,
) -> FeedDecision:
    """喂狗落到「已喂」时的唯一裁决。

    bind：作用域内有扳闩行/开窗/闩已扳 -> 整笔否决，不落有效节拍。
    prestage：先落已喂；闩已扳即须挂红账，红账在则已喂灯带红。
    """
    latched = latch_state == LATCH_TRIPPED
    dirty = has_trip or has_window or latched

    if mode == MODE_BIND:
        if dirty:
            return FeedDecision(
                verdict=VERDICT_LATCHED, accept_tick=False,
                reason="闩已扳或作用域内有扳闩行/复位窗，整笔不标已喂",
                mode=mode, latch_state=latch_state,
            )
        return FeedDecision(
            verdict=VERDICT_FED, accept_tick=True,
            reason="开闩且无扳闩行，标已喂",
            mode=mode, latch_state=latch_state,
        )

    if has_red_ledger:
        return FeedDecision(
            verdict=VERDICT_PRESTAGED_RED, accept_tick=True,
            reason="先落已喂；红闩账未关，已喂灯带红，写口须拒写",
            mode=mode, latch_state=latch_state, red_ledger_id=red_ledger_id,
        )
    if dirty:
        return FeedDecision(
            verdict=VERDICT_PRESTAGED_OK, accept_tick=True,
            reason="先落已喂；闩已扳，补挂红闩账",
            mode=mode, latch_state=latch_state, needs_red_ledger=True,
        )
    return FeedDecision(
        verdict=VERDICT_PRESTAGED_OK, accept_tick=True,
        reason="先成臂开闩放行",
        mode=mode, latch_state=latch_state,
    )


# --- 重放（读侧用：同一笔喂狗结局必须可重放） --------------------------------

def replay_bind(
    *, latch_state: str, has_trip: bool, has_tick: bool, has_window: bool,
    has_rejection: bool,
) -> tuple[str, str]:
    """绑闩臂重放：当前世代是否存在扳闩行。

    与提交顺序无关——只要本世代落过扳闩行/开窗，或闩已扳，且确实有过喂狗
    （有效节拍或被否决的尝试），该世代喂狗一律重放为「被扳闩否决」。
    「喂狗与扳闩叠发」由此得到确定结论，不依赖谁先提交。

    has_tick 必须是**本世代**的已承兑戳：世代边界只能由恢复产生，而恢复前
    必经扳闩，故任何跨世代的旧戳都属于被否决世代——从被否决旧戳回填绿，
    就是已喂成功色被自己留下的否决裁决证伪（错账）。缺口关闭（恢复开闩）
    后已喂色不得回填，须新世代重新喂狗才亮绿。

    闩已扳但既无节拍也无可核否决（半截无扳闩行）时，灯不谎报已喂，留灰由缺口
    标记；绝不在闩已扳时亮绿——读侧已喂灯须跟开闩。
    """
    latched = latch_state == LATCH_TRIPPED
    dirty = has_trip or has_window or latched
    if dirty and (has_tick or has_rejection):
        return VERDICT_LATCHED, "red"
    if latched:
        return VERDICT_NONE, "grey"
    if has_tick:
        return VERDICT_FED, "green"
    return VERDICT_NONE, "grey"


def replay_prestage(
    *, latch_state: str, red_open: bool, red_closed: bool, has_tick: bool
) -> tuple[str, str]:
    """先成臂重放：绿 = 有已喂 且 开闩 且 无开红账。

    红账关闭刷新红闩标记（写口放行），但已喂灯回填绿仍须开闩；仅关账不开闩，
    灯保持琥珀并注明「闩未复」——读侧已喂灯跟开闩这一不变式两臂共用。
    """
    if not has_tick:
        return VERDICT_NONE, "grey"
    latch_open = latch_state == LATCH_OPEN
    if not latch_open:
        return (VERDICT_PRESTAGED_RED if red_open else VERDICT_PRESTAGED_HOLD), "amber"
    if red_open:
        return VERDICT_PRESTAGED_RED, "amber"
    return VERDICT_PRESTAGED_OK, "green"


# --- 读侧统一投影 ------------------------------------------------------------

def board_feed_posture(conn, board_id: int, *, mode: str | None = None) -> dict:
    """所有页面（节拍页、对读屏、板卡册）只读这一个函数。"""
    board = conn.execute("SELECT * FROM boards WHERE id=?", (board_id,)).fetchone()
    if not board:
        return {}
    mode = mode or feed_latch_mode(conn)
    gen = board["feed_generation"]
    trip = scope_trip(conn, board_id, gen)
    win = open_window(conn, board_id)
    tick = latest_tick(conn, board_id, None)

    if mode == MODE_BIND:
        # 绑闩臂的绿只认本世代已承兑戳（见 replay_bind 文档）；last_tick 仍按
        # 跨世代最近节拍投影，仅供展示，不参与已喂判定。
        gen_tick = latest_tick(conn, board_id, gen)
        rejection = conn.execute(
            "SELECT * FROM feed_verdicts WHERE board_id=? AND generation=? AND tick_id IS NULL "
            "ORDER BY id DESC LIMIT 1",
            (board_id, gen),
        ).fetchone()
        verdict, led = replay_bind(
            latch_state=board["latch_state"],
            has_trip=trip is not None,
            has_tick=gen_tick is not None,
            has_window=win is not None,
            has_rejection=rejection is not None,
        )
        red_open = None
        red_closed = None
    else:
        # 先成臂：已喂灯只看本世代的红账；跨世代的旧红账仍挂写口闸（见
        # write_block_reason，它用全局 open_red_ledger），但不回染新世代已喂灯。
        # 先成戳落库即已承兑（先成正常/先成挂红），故恢复开闩后允许从最近
        # 已承兑戳回填绿——与绑闩臂「被否决旧戳不得回填」相对照。
        red_open = open_red_ledger(conn, board_id, gen)
        red_closed = closed_red_ledger(conn, board_id, gen)
        verdict, led = replay_prestage(
            latch_state=board["latch_state"],
            red_open=red_open is not None,
            red_closed=red_closed is not None,
            has_tick=tick is not None,
        )

    gaps = reconcile_gaps(
        conn, board_id, mode=mode, latch_state=board["latch_state"],
        trip=trip, win=win, red=red_open,
    )
    return {
        "board_id": board_id,
        "generation": gen,
        "latch_state": board["latch_state"],
        "latch_open": board["latch_state"] == LATCH_OPEN,
        "feed_led": led,
        "feed_verdict": verdict,
        "last_feed_at": board["last_feed_at"],
        "last_tick": tick,
        "trip_id": trip["id"] if trip else None,
        "open_window_id": win["id"] if win else None,
        "open_red_ledger_id": red_open["id"] if red_open else None,
        "closed_red_ledger_id": red_closed["id"] if red_closed else None,
        "mode": mode,
        "gaps": gaps,
    }


def reconcile_gaps(conn, board_id: int, *, mode: str, latch_state: str,
                   trip: dict | None, win: dict | None, red: dict | None) -> list[str]:
    """半截态、红账缺口与两臂混用的可核缺口。"""
    gaps: list[str] = []
    latched = latch_state == LATCH_TRIPPED
    if latched and trip is None:
        gaps.append(GAP_TORN_TRIP)
    if not latched and (trip is not None or win is not None):
        gaps.append(GAP_TORN_OPEN)
    if mode == MODE_PRESTAGE and (trip is not None or win is not None) and red is None:
        # 只有该世代确实落过喂狗，缺红账才算「红闩已喂缺红账」；
        # 从没喂过的扳闩不该谎报缺账。
        gen = conn.execute("SELECT feed_generation FROM boards WHERE id=?", (board_id,)).fetchone()
        gen = gen["feed_generation"] if gen else None
        fed = conn.execute(
            "SELECT COUNT(*) AS c FROM feed_verdicts WHERE board_id=? AND generation=? "
            "AND tick_id IS NOT NULL",
            (board_id, gen),
        ).fetchone()["c"]
        closed = closed_red_ledger(conn, board_id, None)
        if fed and closed is None:
            gaps.append(GAP_RED_MISSING)
    modes = {r["mode"] for r in conn.execute(
        "SELECT DISTINCT mode FROM feed_verdicts WHERE board_id=?", (board_id,)
    ).fetchall()}
    if len(modes) > 1:
        gaps.append(GAP_MODE_MISMATCH)
    return gaps


# --- 写口闸 ----------------------------------------------------------------

def write_block_reason(conn, board_id: int, *, mode: str | None = None) -> str | None:
    """写口统一闸（所有写路径共用）。返回拒绝原因或 None。"""
    mode = mode or feed_latch_mode(conn)
    board = conn.execute("SELECT * FROM boards WHERE id=?", (board_id,)).fetchone()
    if not board:
        return "板不存在"
    win = open_window(conn, board_id)
    if win and win["forbid_write"]:
        return "复位窗内禁业务写"
    red = open_red_ledger(conn, board_id)
    if red is not None:
        return f"红闩已喂（红账#{red['id']}未关），禁业务写"
    if board["latch_state"] == LATCH_TRIPPED:
        return "已扳闩，禁止业务写"
    return None
