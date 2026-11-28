"""审计面 · 完成宣称与半截缺口的可追账。

臂 S1 口径：完成宣称不单独成立，必须在审计面留下可回读的证据链
（层进度封口 → 落库事件 → 启停单消化/直通事件 → 舱体新标列）。
缺侧时由 pull_half_shade.reconcile_completion 同事务退回半截前，
并在本面追加一笔「完成退回半截」缺口，供对读屏与事件页旁读。
"""
from __future__ import annotations

from app.services import pull_half_shade as shade
from app.services.common import now_iso

CLAIM_KIND = "完成宣称"
GAP_KIND = "完成收口"


def completion_receipt(conn, order) -> dict:
    """一笔启停单的完成回执（只读，可重放）。"""
    if order is None:
        return {"单号": None, "可核": False, "缺侧": list(shade.COMPLETION_SIDES), "五侧": {}}
    ev = shade.completion_evidence(conn, order)
    return {
        "单号": order["id"],
        "动作": order["action"],
        "状态": order["status"],
        "顺序栅": order["gate_state"],
        "落库戳": order["ready_seq"],
        "可核": ev["可核"],
        "缺侧": ev["缺侧"],
        "五侧": ev["五侧"],
        "封口": ev["封口"],
        "审计可追": ev["五侧"].get(shade.SIDE_AUDIT, False),
    }


def claim_completion(conn, order_id: int) -> dict:
    """完成宣称落审计：先写宣称，再由写口自检；缺口由 restore_half 记录。"""
    order = conn.execute("SELECT * FROM start_orders WHERE id=?", (order_id,)).fetchone()
    if order is None:
        return {"错误": "启停单不存在"}
    ev = shade.completion_evidence(conn, order)
    if ev["可核"]:
        conn.execute(
            "INSERT INTO events(kind, ref, detail, at) VALUES (?,?,?,?)",
            (CLAIM_KIND, str(order_id), f"完成宣称可核（落库戳 {order['ready_seq']}）", now_iso()),
        )
        return {"单号": order_id, "可核": True, "缺侧": []}
    res = shade.reconcile_completion(conn, order) or {}
    return {"单号": order_id, "可核": False, "缺侧": ev["缺侧"], "回退": res.get("回退", False)}


def reconcile_panel(conn) -> dict:
    """对读屏拉取格汇总（已启动只数封口可核的舱体）。"""
    counts = shade.align_counts(conn)
    return {
        "tag": "pull32",
        "arm": "S1",
        "counts": counts,
        "ok": counts["未封口"] == 0,
    }


def gap_ledger(conn, limit: int = 50) -> list[dict]:
    """半截缺口账：审计面里所有退回半截的记录。"""
    rows = conn.execute(
        "SELECT * FROM events WHERE kind IN (?, ?) ORDER BY id DESC LIMIT ?",
        (GAP_KIND, CLAIM_KIND, limit),
    ).fetchall()
    return [dict(r) for r in rows]
