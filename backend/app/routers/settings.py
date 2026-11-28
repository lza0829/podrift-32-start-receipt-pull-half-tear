from __future__ import annotations
from fastapi import APIRouter
from pydantic import BaseModel
from app.db import db, db_write
from app.services.common import rows
from app.services import pull_half_shade
from app.services import pull_half_shade_ledger
from app.services import pull_half_shade_panel

router = APIRouter(tags=["舱规"])


class SettingIn(BaseModel):
    key: str
    value: str


@router.get("/舱规")
def list_settings():
    with db() as conn:
        return rows(conn.execute("SELECT * FROM settings ORDER BY key"))


@router.post("/舱规")
def set_setting(body: SettingIn):
    with db_write() as conn:
        conn.execute(
            "INSERT INTO settings(key, value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (body.key, body.value),
        )
        return {"ok": True}


@router.get("/事件")
def list_events():
    with db() as conn:
        return rows(conn.execute("SELECT * FROM events ORDER BY id DESC LIMIT 80"))


@router.post("/审计/收口")
def reconcile_completions():
    """完成宣称收口：缺侧即退回半截前（幂等）。"""
    with db_write() as conn:
        rolled = pull_half_shade.reconcile_completions(conn)
        return {
            "臂": "S1 · 三联同屏可核",
            "已退回半截": rolled,
            "拉取格": pull_half_shade.align_counts(conn),
            "缺口账": pull_half_shade_ledger.gap_ledger(conn),
        }


@router.get("/审计/核验")
def audit_evidence():
    """审计面：最近完成单五侧核验 + 面板旁读。"""
    with db() as conn:
        last_done = conn.execute(
            "SELECT * FROM start_orders WHERE action='启动' AND status=? ORDER BY id DESC LIMIT 1",
            (pull_half_shade.STATUS_DONE,),
        ).fetchone()
        return {
            "臂": "S1 · 三联同屏可核",
            "最近完成核验": pull_half_shade_ledger.completion_receipt(conn, last_done),
            "面板": pull_half_shade_panel.panel_health_hint(conn),
        }

