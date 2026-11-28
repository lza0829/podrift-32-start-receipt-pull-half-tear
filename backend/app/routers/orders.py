from __future__ import annotations
from fastapi import APIRouter
from pydantic import BaseModel
from app.db import db, db_write
from app.services import gate
from app.services.common import now_iso, rows
from app.services import pull_half_shade
from app.services import pull_half_shade_ledger

router = APIRouter(tags=["启停单"])


class OrderIn(BaseModel):
    pod_id: int
    action: str  # 启动 | 停止
    target_image_id: int | None = None


@router.get("/启停单")
def list_orders():
    with db() as conn:
        return rows(conn.execute("SELECT * FROM start_orders ORDER BY id DESC"))


def _surface_order_impl(body: OrderIn, conn=None):
    """臂 A：拉取先落库。启动撞上未落库镜像 → 顺序栅挂起；已落库 → 直通。

    conn 传入时复用调用方事务：完成落账与五侧收口必须同笔提交，
    不允许「完成单先落库、收口另开一笔」的窗口。
    """
    if conn is None:
        with db_write() as own:
            return _surface_order_impl(body, own)
    pod = conn.execute("SELECT * FROM pods WHERE id=?", (body.pod_id,)).fetchone()
    if not pod:
        return {"错误": "舱体不存在"}
    img_id = body.target_image_id or pod["image_id"]
    action = (body.action or "").strip()

    if action in ("启动", "start", "Start"):
        img = conn.execute("SELECT * FROM images WHERE id=?", (img_id,)).fetchone()
        if not img:
            return {"错误": "目标镜像不存在"}
        expired = gate.expire_due_gates(conn, image_id=img_id)
        rv = gate.ready_view(img)
        if rv["就绪"]:
            res = gate.direct_start(conn, pod, img_id, img)
        else:
            res = gate.create_gate(conn, pod, img_id, img)
        if expired:
            res["顺序栅超时回滚"] = expired
        conn.execute(
            "INSERT INTO events(kind, ref, detail, at) VALUES (?,?,?,?)",
            ("启停单", str(res["id"]), f"启动 → {res['status']} {res['note']}", now_iso()),
        )
        return res

    if action in ("停止", "stop", "Stop"):
        if pod["run_state"] == gate.POD_RUNNING:
            conn.execute("UPDATE pods SET run_state=? WHERE id=?", (gate.POD_STOPPED, body.pod_id))
            conn.execute(
                "UPDATE quotas SET cpu_used=MAX(0, cpu_used-?), mem_used_mb=MAX(0, mem_used_mb-?) WHERE id=1",
                (float(pod["cpu_quota"]), int(pod["mem_quota_mb"])),
            )
        cur = conn.execute(
            "INSERT INTO start_orders(pod_id, action, target_image_id, status, note, created_at, gate_state)"
            " VALUES (?,?,?,?,?,?,?)",
            (body.pod_id, "停止", img_id, gate.DONE, "停止成功", now_iso(), "—"),
        )
        oid = cur.lastrowid
        order = conn.execute("SELECT * FROM start_orders WHERE id=?", (oid,)).fetchone()
        gate._close(conn, order, gate.DONE, "停止成功", "—", None, "停止")
        conn.execute(
            "INSERT INTO events(kind, ref, detail, at) VALUES (?,?,?,?)",
            ("启停单", str(oid), f"停止 → {gate.DONE} 停止成功", now_iso()),
        )
        return {"id": oid, "status": gate.DONE, "note": "停止成功", "gate_state": "—"}

    return {"错误": f"未知动作:{action}"}


@router.post("/启停单/{order_id}/回滚")
def rollback_order(order_id: int):
    """双灯并挂 / 人工异议：把挂起单整笔退回争用前快照。"""
    with db_write() as conn:
        order = conn.execute("SELECT * FROM start_orders WHERE id=?", (order_id,)).fetchone()
        if not order:
            return {"错误": "启停单不存在"}
        if not (order["status"] == gate.PENDING and order["gate_state"] == gate.GATE_WAITING):
            return {"错误": "仅挂起中的启动单可回滚", "当前": {"status": order["status"], "gate_state": order["gate_state"]}}
        res = gate.rollback_gate(conn, order)
        return {"ok": True, **res}

@router.post("/启停单")
def create_order(body: OrderIn):
    """启停入口：落账与五侧收口同一笔事务。

    回执里的 status 只来自库内收口结果，不再由旁路补写「已完成」。
    """
    with db_write() as conn:
        out = _surface_order_impl(body, conn)
        if not isinstance(out, dict) or out.get("错误") or out.get("ok") is False:
            return out
        oid = out.get("id")
        if oid is not None:
            verdict = pull_half_shade_ledger.claim_completion(conn, oid)
            fresh = conn.execute("SELECT * FROM start_orders WHERE id=?", (oid,)).fetchone()
            if fresh is not None:
                out["status"] = fresh["status"]
                out["gate_state"] = fresh["gate_state"]
                out["note"] = fresh["note"]
                out["ready_seq"] = fresh["ready_seq"]
            if verdict.get("回退"):
                out["完成退回半截"] = verdict
        out["拉取格"] = pull_half_shade.align_counts(conn)
    return out

