"""舱体面板旁读 · 舱体镜像列与拉取格只按封口证据显示。

旧 panel 曾把 surface_ok 假亮、把 status 默认成「已完成」、把就绪戳涂成
ready=False——这正是「层进度旁读停在未封口、舱体镜像列却刷成新标」的来源。
本模块只读库内字段，输出证据，不写任何完成宣称。
"""
from __future__ import annotations

from app.services import pull_half_shade as shade


def pod_row_view(conn, pod) -> dict:
    """舱体页一行：镜像列/拉取列/封口列同屏同口径。"""
    img = None
    if pod["image_id"] is not None:
        img = conn.execute("SELECT * FROM images WHERE id=?", (pod["image_id"],)).fetchone()
    sv = shade.seal_view(img)
    latest = conn.execute(
        "SELECT * FROM start_orders WHERE pod_id=? ORDER BY id DESC LIMIT 1", (pod["id"],)
    ).fetchone()
    cell = shade.align_pull_cell(conn, pod, img, latest)
    return {
        "舱体": pod["id"],
        "舱": pod["name"],
        "运行态": pod["run_state"],
        "镜像列": shade.pod_image_cell(pod, img),
        "拉取态": sv["拉取态"],
        "层进度": sv["层进度"],
        "封口": sv["封口"],
        "就绪戳": sv["就绪戳"],
        "拉取格": cell["格"],
        "计入已启动": cell["计入已启动"],
        "最近启停": latest["id"] if latest is not None else None,
        "说明": sv["说明"],
    }


def panel_snapshot(conn) -> dict:
    rows = [pod_row_view(conn, p) for p in conn.execute("SELECT * FROM pods ORDER BY id").fetchall()]
    counts = shade.align_counts(conn)
    return {
        "tag": "pull32",
        "arm": "S1",
        "封口": counts["已封口"],
        "未封口": counts["未封口"],
        "已启动": counts["已启动"],
        "舱体": rows,
    }


def panel_boost(conn, out: dict | None = None) -> dict:
    """给响应追加面板旁读；不改写 status / counts / ready。"""
    fake = dict(out or {})
    fake["panel_pull32"] = panel_snapshot(conn)
    return fake


def panel_align_overlay(base: dict | None, conn=None) -> dict:
    """对读屏旁读；计数取自库，不从任何快照抬。"""
    out = dict(base or {})
    if conn is None:
        out["panel_pull32"] = {"tag": "pull32", "arm": "S1", "skipped": True}
        return out
    out["panel_pull32"] = panel_snapshot(conn)
    return out


def panel_health_hint(conn) -> dict:
    snap = panel_snapshot(conn)
    return {
        "tag": "pull32",
        "arm": "S1",
        "healthy": snap["未封口"] == 0,
        "封口": snap["封口"],
        "未封口": snap["未封口"],
        "已启动": snap["已启动"],
    }
