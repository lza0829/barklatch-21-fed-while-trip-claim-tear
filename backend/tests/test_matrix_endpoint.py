"""互证矩阵接口测试：两臂在同一叠发夹具下结论必须相反。"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services.feed_state import MODE_BIND, MODE_PRESTAGE


@pytest.fixture(scope="module")
def client():
    return TestClient(app)


def test_matrix_two_arms_opposite(client):
    r = client.get("/api/互证矩阵")
    assert r.status_code == 200
    d = r.json()
    assert d["叠发对照"]["结论相反"] is True
    assert d["叠发对照"][MODE_BIND]["已喂灯"] == "red"
    assert d["叠发对照"][MODE_PRESTAGE]["已喂灯"] == "amber"


def test_matrix_covers_all_scenarios(client):
    d = client.get("/api/互证矩阵").json()
    for name in ("叠发（先喂后扳）", "扳闩拒已喂", "半截无扳闩行",
                 "恢复开闩回填", "红闩已喂再试写", "红账关闭回填"):
        assert name in d["夹具"], name


def test_align_matrix_exposes_gaps_and_gate(client):
    d = client.get("/api/对读").json()
    assert "互证矩阵" in d
    assert "口径" in d
    for row in d["互证矩阵"]:
        assert set(("board_id", "已喂灯", "缺口", "写口闸")).issubset(row)
