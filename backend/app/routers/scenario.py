from __future__ import annotations
from fastapi import APIRouter
from app.services.scenarios import run_matrix

router = APIRouter(tags=["互证矩阵"])


@router.get("/互证矩阵")
def mutual_matrix():
    """在同一「已喂与扳闩叠发」夹具下跑两臂，返回可对读的矩阵。"""
    return run_matrix()
