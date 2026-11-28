from __future__ import annotations
from fastapi import APIRouter
from app.db import db
from app.services.common import rows
from app.services import pull_half_shade_panel

router = APIRouter(tags=["舱体"])


@router.get("/舱体")
def list_pods():
    """舱体页：镜像列只按封口证据显示，未封口不得刷成新标。"""
    with db() as conn:
        out = []
        for p in rows(
            conn.execute(
                """
                SELECT p.*, i.name AS image_name, i.tag AS image_tag, i.pull_state,
                       i.ready_seq, i.layers_done, i.layers_total,
                       pr.color AS probe_color, pr.fail_streak
                FROM pods p
                LEFT JOIN images i ON i.id = p.image_id
                LEFT JOIN probes pr ON pr.pod_id = p.id
                ORDER BY p.id
                """
            )
        ):
            view = pull_half_shade_panel.pod_row_view(conn, p)
            p["镜像列"] = view["镜像列"]
            p["封口"] = view["封口"]
            p["层进度"] = view["层进度"]
            p["就绪戳"] = view["就绪戳"]
            p["拉取格"] = view["拉取格"]
            p["计入已启动"] = view["计入已启动"]
            p["封口说明"] = view["说明"]
            out.append(p)
        return out

