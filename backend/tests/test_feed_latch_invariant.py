"""喂扳假成功断言 —— 已喂成功色必须能被已喂戳、扳闩事件、开窗行一起证伪或证实。

钉死的收口分叉（打灭路径）：扳闩证据空或缺对拍时，已喂成功色一律打灭，
任何投影都不得再标已喂成功，且缺口必须亮起；「色可留但宣称冻结」的留色
路径不予采用。本文件在节拍已喂成功色、扳闩事件行、复位窗开窗行、对读完好
缺口、写口旁读、事件旁读各个入口上核这条不变式：

  成功色（绿） ⇒ 闩开 ∧ 本世代无扳闩行 ∧ 无开窗行 ∧ 本世代已承兑戳在 ∧ 缺口空
  闩已扳       ⇒ 扳闩事件行在 ∧ 开窗行在 ∧ 成功色已打灭 ∧ 回灰有否决留痕
  证据被撕     ⇒ 成功色打灭且对应缺口必亮（缺对拍而无缺口即错账）
"""
from __future__ import annotations

import os
import tempfile

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

import app.db as dbmod
from app.db import init_schema
from app.main import app
from app.routers import feeds, latch, miss, writes
from app.services.common import now_iso
from app.services.feed_state import (
    GAP_TORN_TRIP,
    MODE_BIND,
    MODE_PRESTAGE,
    board_feed_posture,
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


def evidence(path, bid=1):
    """绕过所有投影，直查证据表：扳闩事件行、开窗行、已喂戳、裁决留痕。"""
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
            "reject_verdicts": c.execute(
                "SELECT COUNT(*) c FROM feed_verdicts WHERE board_id=? AND generation=? AND verdict='被扳闩否决'",
                (bid, gen),
            ).fetchone()["c"],
            "trip_events": c.execute(
                "SELECT COUNT(*) c FROM events WHERE kind='扳闩'"
            ).fetchone()["c"],
        }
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
        latch.trip_latch(latch.TripIn(board_id=bid, reason="超时未喂"))
        return True
    except HTTPException:
        return False


def assert_success_color_falsifiable(path, mode, bid=1):
    """成功色亮着时，已喂戳+扳闩事件+开窗行必须能一起证实它。"""
    p = posture(path, mode, bid)
    e = evidence(path, bid)
    if p["feed_led"] != "green":
        return p, e
    assert e["latch_state"] == "开闩", "成功色亮但闩非开：假成功"
    assert e["trip_rows"] == 0, "成功色亮但本世代有扳闩行：假成功"
    assert e["open_windows"] == 0, "成功色亮但有开窗行：假成功"
    assert e["gen_ticks"] >= 1, "成功色亮但本世代无已承兑戳：假成功"
    assert p["gaps"] == [], f"成功色亮但缺口未清：{p['gaps']}"
    assert p["open_red_ledger_id"] is None, "成功色亮但红账未关：假成功"
    return p, e


def test_green_implies_evidence_complete(dbpath):
    """已喂成功色亮 ⇒ 已喂戳、扳闩事件、开窗行对拍齐全。"""
    path, mode = dbpath
    assert feed_ok() is True
    p, e = assert_success_color_falsifiable(path, mode)
    assert p["feed_led"] == "green"


def test_trip_leaves_rows_and_extinguishes(dbpath):
    """扳闩后：扳闩事件行不空、开窗行不空、成功色打灭、回灰有否决留痕。"""
    path, mode = dbpath
    feed_ok()
    assert trip_ok() is True
    p, e = assert_success_color_falsifiable(path, mode)
    assert e["latch_state"] == "已扳闩"
    assert e["trip_rows"] == 1, "扳闩事件行不得为空"
    assert e["open_windows"] == 1, "复位窗开窗行不得为空"
    assert e["trip_events"] >= 1, "事件旁读须见扳闩"
    assert p["feed_led"] != "green", "闩已扳时成功色必须打灭"
    if mode == MODE_BIND:
        assert e["reject_verdicts"] >= 1, "已喂回灰必须留否决痕迹"
        assert p["feed_verdict"] == "被扳闩否决"
    else:
        assert p["open_red_ledger_id"] is not None, "先成臂对照：已喂带红必须挂红账"


def test_torn_trip_row_extinguishes_and_flags_gap(dbpath):
    """撕掉扳闩事件行（半截无扳闩行）：成功色打灭且缺口必亮，不得无缺口装成功。"""
    path, mode = dbpath
    feed_ok()
    trip_ok()
    c = dbmod.connect_rw(path)
    c.execute("DELETE FROM latch_events WHERE action='扳闩' AND board_id=1")
    c.close()
    p = posture(path, mode)
    assert p["latch_state"] == "已扳闩"
    assert p["feed_led"] != "green", "扳闩证据空时不得再标已喂成功"
    assert GAP_TORN_TRIP in p["gaps"], "缺对拍必须亮喂扳缺口，否则即错账"


def test_torn_window_row_never_green(dbpath):
    """撕掉开窗行：闩仍扳，成功色保持打灭，扳闩事件行仍可核。"""
    path, mode = dbpath
    feed_ok()
    trip_ok()
    c = dbmod.connect_rw(path)
    c.execute("DELETE FROM reset_windows WHERE board_id=1 AND status='开窗'")
    c.close()
    p, e = assert_success_color_falsifiable(path, mode)
    assert p["feed_led"] != "green"
    assert e["trip_rows"] == 1, "扳闩事件行须仍在，结局可重放"


def test_recover_gap_close_backfill_rule(dbpath):
    """完好缺口关闭前后各核一次已喂色回填口径。

    绑闩臂（打灭路径）：恢复只关缺口，被否决旧戳不得回填绿，须新世代重喂。
    先成臂（对照）：戳落库即已承兑，恢复开闩后允许回填绿。
    """
    path, mode = dbpath
    feed_ok()
    trip_ok()
    assert posture(path, mode)["feed_led"] != "green", "缺口关闭前不得亮成功色"
    latch.recover_latch(latch.TripIn(board_id=1, reason="人工恢复"))
    p = posture(path, mode)
    assert p["latch_state"] == "开闩" and p["gaps"] == []
    if mode == MODE_BIND:
        assert p["feed_led"] != "green", "被否决旧戳不得回填成功色"
        assert p["feed_verdict"] != "已喂"
    else:
        assert p["feed_led"] == "green", "先成臂已承兑戳允许回填"
    assert feed_ok() is True
    p, e = assert_success_color_falsifiable(path, mode)
    assert p["feed_led"] == "green", "新世代重喂后成功色须可证实"


def test_write_success_never_tears_latch_evidence(dbpath):
    """写口旁读：试写成功不得顺手撕掉扳闩事件行/开窗行/事件痕迹/已喂戳。"""
    path, mode = dbpath
    feed_ok()
    trip_ok()
    latch.recover_latch(latch.TripIn(board_id=1, reason="人工恢复"))
    if mode == MODE_PRESTAGE:
        # 先成臂对照：红账未关时写口合法拦截；关红账后再核试写不撕证据。
        c = dbmod.connect(path)
        red = c.execute(
            "SELECT id FROM miss_ledgers WHERE board_id=1 AND red_feed=1 AND status='待补'"
        ).fetchone()
        c.close()
        assert red is not None
        miss.close_miss(miss.CloseIn(ledger_id=red["id"]))

    def counts():
        c = dbmod.connect(path)
        try:
            return {
                "trips": c.execute(
                    "SELECT COUNT(*) c FROM latch_events WHERE board_id=1 AND action='扳闩'"
                ).fetchone()["c"],
                "windows": c.execute(
                    "SELECT COUNT(*) c FROM reset_windows WHERE board_id=1"
                ).fetchone()["c"],
                "ticks": c.execute(
                    "SELECT COUNT(*) c FROM feed_ticks WHERE board_id=1"
                ).fetchone()["c"],
                "trip_events": c.execute(
                    "SELECT COUNT(*) c FROM events WHERE kind='扳闩'"
                ).fetchone()["c"],
            }
        finally:
            c.close()

    before = counts()
    writes.try_write(writes.WriteIn(board_id=1, payload="cfg=1"))
    after = counts()
    assert after == before, f"试写成功撕动了证据：{before} -> {after}"
    assert after["trips"] == 1, "历史扳闩行须可审计"
    assert after["trip_events"] >= 1, "事件旁读痕迹不得被撕掉"


# --- HTTP 入口：响应不得伪装成功，对读屏不得空着证据装成功 --------------------

@pytest.fixture(params=[MODE_BIND, MODE_PRESTAGE])
def api(request, monkeypatch):
    p = _mkdb(request.param)
    monkeypatch.setattr(dbmod, "DB_PATH", p)
    yield TestClient(app), p, request.param
    for s in ("", "-wal", "-shm"):
        try:
            os.unlink(p + s)
        except FileNotFoundError:
            pass


def test_api_responses_carry_no_fake_success(api):
    """喂狗/扳闩响应即库内证据原样投影：无 surface_ok/假成功/假闩态。"""
    client, path, mode = api
    r = client.post("/api/节拍/喂狗", json={"board_id": 1, "source": "断言"})
    assert r.status_code == 200
    body = r.json()
    assert body["裁决"]["verdict"] in ("已喂", "先成正常")
    assert "surface_ok" not in body and "status" not in body
    assert body["已喂灯"]["feed_led"] == "green"

    r = client.post("/api/闩/扳闩", json={"board_id": 1, "reason": "超时未喂"})
    assert r.status_code == 200
    body = r.json()
    assert body["board"]["latch_state"] == "已扳闩"
    assert body.get("latch_state") != "开闩", "扳闩响应不得伪装开闩"
    assert "surface_ok" not in body and "status" not in body
    assert body["latch"]["action"] == "扳闩", "扳闩事件行随响应可核"
    assert body["window"]["status"] == "开窗", "开窗行随响应可核"
    assert body["已喂灯"]["feed_led"] != "green"


def test_api_windows_and_align_never_empty_while_claiming(api):
    """复位窗接口须端出开窗行；对读矩阵：成功色行不得带缺口/开窗，扳闩行须有证据。"""
    client, path, mode = api
    client.post("/api/节拍/喂狗", json={"board_id": 1, "source": "断言"})
    client.post("/api/闩/扳闩", json={"board_id": 1, "reason": "超时未喂"})

    r = client.get("/api/复位窗", params={"board_id": 1})
    assert r.status_code == 200, "复位窗接口不得 500"
    wins = r.json()
    assert any(w["status"] == "开窗" for w in wins), "开窗行不得空着"

    r = client.get("/api/闩事件", params={"board_id": 1})
    assert any(e["action"] == "扳闩" for e in r.json()), "扳闩事件行不得空着"

    d = client.get("/api/对读").json()
    assert "surface_ok" not in d
    row = next(m for m in d["互证矩阵"] if m["board_id"] == 1)
    if row["已喂灯"] == "green":
        assert row["开闩"] and row["开窗ID"] is None and row["缺口"] == []
    else:
        assert row["闩态"] == "已扳闩"
        assert row["开窗ID"] is not None, "对读屏扳闩后开窗行不得空"
    if row["闩态"] == "已扳闩":
        assert row["缺口"] or any(
            e["action"] == "扳闩" for e in d["近闩事件"] if e["board_id"] == 1
        ), "闩已扳却无扳闩行可核时必须亮缺口"


def test_api_feed_rejected_when_latched_leaves_verdict(api):
    """绑闩臂：闩已扳再喂必须 409，且否决留痕已提交（打灭路径不得再标已喂成功）。"""
    client, path, mode = api
    if mode != MODE_BIND:
        pytest.skip("绑闩臂专属")
    client.post("/api/闩/扳闩", json={"board_id": 1, "reason": "超时未喂"})
    r = client.post("/api/节拍/喂狗", json={"board_id": 1, "source": "断言"})
    assert r.status_code == 409
    c = dbmod.connect(path)
    n = c.execute(
        "SELECT COUNT(*) c FROM feed_verdicts WHERE board_id=1 AND verdict='被扳闩否决'"
    ).fetchone()["c"]
    c.close()
    assert n >= 1, "被拒喂狗须留可核否决裁决"
    light = client.get("/api/节拍/灯", params={"board_id": 1}).json()
    assert light["feed_led"] != "green"
