from __future__ import annotations
from fastapi import APIRouter
from app.db import db, db_write
from app.services import gate
from app.services.common import now_iso, rows
from app.services import pull_half_shade

router = APIRouter(tags=["镜像轨"])


@router.get("/镜像")
def list_images():
    with db() as conn:
        out = []
        for r in rows(conn.execute("SELECT * FROM images ORDER BY id")):
            rv = gate.ready_view(r)
            r["就绪判定"] = rv
            r["封口判定"] = pull_half_shade.seal_view(r)
            out.append(r)
        return out


def _surface_pull_impl(image_id: int):
    """推进一层。写事务（BEGIN IMMEDIATE）内先落库再消化栅内启动，
    两路抢序时必然一方先拿到写锁，另一方随后看到已提交状态，不会双结论并存。"""
    with db_write() as conn:
        img = conn.execute("SELECT * FROM images WHERE id=?", (image_id,)).fetchone()
        if not img:
            return {"错误": "镜像不存在"}
        sealed = pull_half_shade.seal_view(img)
        if sealed["封口"]:
            # 已封口镜像不再重复落库：重戳会与既有完成单的落库戳断序
            return {
                "ok": True,
                "layers_done": int(img["layers_done"]),
                "ready": True,
                "拉取落库戳": sealed["就绪戳"],
                "顺序栅已消化": [],
                "顺序栅受阻": [],
                "已封口": True,
                "说明": "镜像已封口，推进拉取为空操作",
            }
        total = int(img["layers_total"])
        done = min(int(img["layers_done"]) + 1, total)
        expired = gate.expire_due_gates(conn, image_id=image_id)  # 抢序前先清到点挂起
        landed = done >= total
        if landed:
            land = gate.land_and_consume(conn, image_id)
            done = total if land["landed"] else done
            result = {
                "ok": True,
                "layers_done": done,
                "ready": land["landed"],
                "拉取落库戳": land["落库戳"],
                "顺序栅已消化": land["已消化"],
                "顺序栅受阻": land["受阻"],
            }
        else:
            conn.execute(
                "UPDATE images SET layers_done=?, pull_state=?, ready_at=NULL, ready_seq=NULL WHERE id=?",
                (done, gate.STATE_PULLING, image_id),
            )
            conn.execute(
                "INSERT INTO events(kind, ref, detail, at) VALUES (?,?,?,?)",
                ("镜像", str(image_id), f"拉取推进到 {done}/{total}（未落库）", now_iso()),
            )
            result = {"ok": True, "layers_done": done, "ready": False, "拉取落库戳": None}
        if expired:
            result["顺序栅超时回滚"] = expired
        return result


@router.post("/镜像/{image_id}/就绪对账")
def reconcile_ready(image_id: int):
    """半截脏就绪的收口：层满但缺落库戳的镜像补戳（或强制重戳）。

    补戳后立即按五侧核验本镜像相关完成单：与半截证据分叉的一并退回。
    """
    with db_write() as conn:
        img = conn.execute("SELECT * FROM images WHERE id=?", (image_id,)).fetchone()
        if not img:
            return {"错误": "镜像不存在"}
        land = gate.land_and_consume(conn, image_id)
        rolled = pull_half_shade.reconcile_completions(conn)
        return {"ok": True, "ready": land["landed"], "拉取落库戳": land["落库戳"],
                "顺序栅已消化": land["已消化"], "顺序栅受阻": land["受阻"],
                "完成退回半截": rolled, "拉取格": pull_half_shade.align_counts(conn)}


@router.post("/镜像/顺序栅超时")
def gate_timeout():
    """顺序栅超时出口：对所有到点挂起单退回争用前快照（幂等）。"""
    with db_write() as conn:
        rolled = gate.expire_due_gates(conn, force=False)
        pending = [
            {"id": r["id"], "舱体": r["pod_id"], "镜像": r["target_image_id"], "截止": r["deadline_at"]}
            for r in gate.pending_gates(conn)
        ]
        return {"ok": True, "已超时回滚": rolled, "仍挂起": pending}

@router.post("/镜像/{image_id}/推进拉取")
def advance_pull(image_id: int):
    """推进一层；未封口前完成宣称不得单独成立，写口收尾即做五侧收口。"""
    out = _surface_pull_impl(image_id)
    if not isinstance(out, dict):
        return out
    if out.get("错误") or out.get("ok") is False:
        return out
    with db_write() as _sc:
        # 落库后逐笔核验所有完成单；与半截拉取证据分叉的退回半截前
        rolled = pull_half_shade.reconcile_completions(_sc)
        if rolled:
            out["完成退回半截"] = rolled
            # 退回半截的单可能落在本已封口的镜像上：原地补消化，不重发落库戳
            topup = gate.consume_pending_for_landed(_sc, image_id)
            if topup.get("已消化"):
                out["退回后半截补消化"] = topup["已消化"]
        out["拉取格"] = pull_half_shade.align_counts(_sc)
    return out

