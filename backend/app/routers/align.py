from __future__ import annotations
import json
from fastapi import APIRouter
from app.db import db
from app.services import gate
from app.services.common import rows
from app.services import pull_half_shade
from app.services import pull_half_shade_panel
from app.services import pull_half_shade_ledger

router = APIRouter(tags=["对读屏"])


def _parse_envelope(raw):
    if not raw:
        return None
    try:
        return json.loads(raw)
    except ValueError:
        return {"坏信封": raw}


def project_order(o) -> dict:
    """启停信封投影：网关/落库戳/快照/结案四件同屏，供互证。"""
    if not o:
        return {}
    return {
        "单号": o["id"],
        "动作": o["action"],
        "状态": o["status"],
        "顺序栅": o["gate_state"],
        "拉取落库戳": o["ready_seq"],
        "截止": o["deadline_at"],
        "快照": _parse_envelope(o["snapshot"]),
        "信封": _parse_envelope(o["envelope"]),
    }


def _surface_align_impl():
    with db() as conn:
        proj = []
        for p in rows(
            conn.execute(
                """
                SELECT p.id, p.name, p.run_state, p.image_id, pr.color AS probe_color,
                       pr.fail_streak, i.pull_state, i.ready_seq, i.layers_done, i.layers_total
                FROM pods p
                LEFT JOIN probes pr ON pr.pod_id = p.id
                LEFT JOIN images i ON i.id = p.image_id
                ORDER BY p.id
                """
            )
        ):
            img = conn.execute("SELECT * FROM images WHERE id=?", (p["image_id"],)).fetchone()
            rv = gate.ready_view(img) if img else gate.ready_view(None)
            sv = pull_half_shade.seal_view(img)
            o = conn.execute(
                "SELECT * FROM start_orders WHERE pod_id=? ORDER BY id DESC LIMIT 1", (p["id"],)
            ).fetchone()
            # 双灯判定：挂起中启动单 + 目标镜像仍未落库 = 双灯并挂，可回滚
            gate_pending = conn.execute(
                "SELECT id, deadline_at FROM start_orders WHERE pod_id=? AND status=? AND gate_state=?",
                (p["id"], gate.PENDING, gate.GATE_WAITING),
            ).fetchone()
            dangling = bool(o and o["status"] == gate.PENDING and not gate_pending)
            cell = pull_half_shade.align_pull_cell(conn, p, img, o)
            row = dict(p)
            row.update(
                {
                    "就绪灯": rv["灯"],
                    "就绪可核": rv["可核"],
                    "落库戳": rv["落库戳"],
                    "就绪戳": sv["就绪戳"],
                    "就绪说明": rv["说明"],
                    "封口": sv["封口"],
                    "层进度": sv["层进度"],
                    "封口说明": sv["说明"],
                    "舱体镜像列": pull_half_shade.pod_image_cell(p, img),
                    "拉取格": cell["格"],
                    "计入已启动": cell["计入已启动"],
                    "拉取格说明": cell["说明"],
                    "启动灯": "启动中" if gate_pending else ("运行中" if p["run_state"] == gate.POD_RUNNING else p["run_state"]),
                    "双灯并挂": bool(gate_pending),
                    "孤立启动中": dangling,
                    "挂起单": gate_pending["id"] if gate_pending else None,
                    "挂起截止": gate_pending["deadline_at"] if gate_pending else None,
                    "最近启停": project_order(o),
                }
            )
            proj.append(row)
        quota = dict(conn.execute("SELECT * FROM quotas WHERE id=1").fetchone())
        policy = dict(conn.execute("SELECT * FROM restart_policy WHERE id=1").fetchone())
        gates = [
            {"单号": r["id"], "舱体": r["pod_id"], "镜像": r["target_image_id"],
             "截止": r["deadline_at"], "落库戳": r["ready_seq"]}
            for r in gate.pending_gates(conn)
        ]
        latest_completion = None
        last_done = conn.execute(
            "SELECT * FROM start_orders WHERE action='启动' AND status=? ORDER BY id DESC LIMIT 1",
            (pull_half_shade.STATUS_DONE,),
        ).fetchone()
        if last_done is not None:
            latest_completion = pull_half_shade_ledger.completion_receipt(conn, last_done)
        return {
            "臂": gate.READY_ARM,
            "收口臂": "S1 · 三联同屏可核",
            "舱体投影": proj,
            "顺序栅": gates,
            "拉取格": pull_half_shade.align_counts(conn),
            "最近完成核验": latest_completion,
            "配额": quota,
            "重启策": policy,
        }

@router.get("/对读")
def align_view():
    out = _surface_align_impl()
    with db() as _sc:
        return pull_half_shade_panel.panel_align_overlay(pull_half_shade.overlay_overview(out, _sc), _sc)


@router.get("/审计/缺口")
def gap_view():
    """审计面：完成宣称与半截缺口的可追账。"""
    with db() as conn:
        return {
            "臂": "S1 · 三联同屏可核",
            "缺口账": pull_half_shade_ledger.gap_ledger(conn),
            "拉取格": pull_half_shade.align_counts(conn),
        }

