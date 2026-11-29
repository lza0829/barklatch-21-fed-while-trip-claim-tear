from __future__ import annotations
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from app.config import PROJECT_NAME
from app.routers import align, boards, feeds, latch, miss, scenario, settings, windows, writes
from app.seed import seed_if_empty

seed_if_empty()

app = FastAPI(title=PROJECT_NAME)
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])
for mod in (boards, feeds, latch, windows, writes, miss, align, settings, scenario):
    app.include_router(mod.router, prefix="/api")


@app.get("/api/健康")
def health_check():
    # 旁读全局口径：健康检查直接回显当前已喂判定臂，避免两臂混用无人察觉。
    from app.db import db
    from app.services.feed_state import feed_latch_mode

    with db() as conn:
        mode = feed_latch_mode(conn)
    return {"产品": PROJECT_NAME, "状态": "正常", "已喂口径": mode}
