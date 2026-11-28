"""顺序栅：拉取落库与启动落账的抢序仲裁（臂 A：拉取先落库）。

铁律：
1. 镜像没有「拉取落库戳」（ready_seq）就不算已就绪，启动不得按已就绪放行；
2. 启动请求撞上未落库镜像时进顺序栅挂起，不产生任何舱体/配额副作用；
3. 拉取落最后一层时在同一写事务内先落库、再消化栅内启动；消化不了则整笔
   退回争用前快照（镜像仍拉取中，启动仍挂起），由超时出口兜底，不形成死锁；
4. 栅内挂起只看落库戳，不看层进度条：半截脏就绪（已就绪态但缺戳）同样挂起。
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

# 舱体运行态
POD_RUNNING = "运行中"
POD_STOPPED = "已停止"

# 镜像态
STATE_READY = "已就绪"
STATE_PULLING = "拉取中"
STATE_DIRTY = "脏就绪"

# 启停单结案态
DONE = "已完成"
FAILED = "失败"
PENDING = "启动中"

# 顺序栅栅位
GATE_WAITING = "等待落库"
GATE_CONSUMED = "已消化"
GATE_ROLLED = "已回滚"
GATE_DIRECT = "直通"

READY_ARM = "拉取先落库"


def now_dt() -> datetime:
    return datetime.now(timezone.utc)


def to_iso(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def now_iso() -> str:
    return to_iso(now_dt())


def parse_iso(s: str | None) -> datetime | None:
    if not s:
        return None
    try:
        return datetime.strptime(s, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def setting_int(conn, key: str, default: int) -> int:
    row = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    if row is None:
        return default
    try:
        return int(float(row["value"]))
    except (TypeError, ValueError):
        return default


def gate_timeout_sec(conn) -> int:
    return max(1, setting_int(conn, "gate_timeout_sec", 30))


# ---------------------------------------------------------------- 就绪判定


def ready_view(img) -> dict:
    """读侧唯一的「就绪」判定。可重放：只依赖库内字段，不含请求态。"""
    if img is None:
        return {
            "灯": STATE_PULLING,
            "就绪": False,
            "可核": False,
            "落库戳": None,
            "说明": "镜像未登记",
        }
    done = int(img["layers_done"])
    total = int(img["layers_total"])
    seq = img["ready_seq"] if "ready_seq" in img.keys() else None
    if img["pull_state"] == STATE_READY and seq is not None and done >= total:
        return {
            "灯": STATE_READY,
            "就绪": True,
            "可核": True,
            "落库戳": int(seq),
            "说明": "拉取已落库，可就绪放行",
        }
    if img["pull_state"] == STATE_READY or (done >= total and seq is not None):
        return {
            "灯": STATE_DIRTY,
            "就绪": False,
            "可核": False,
            "落库戳": int(seq) if seq is not None else None,
            "说明": "半截脏就绪：就绪态与落库戳/层数不齐，不得装成已就绪",
        }
    return {
        "灯": STATE_PULLING,
        "就绪": False,
        "可核": False,
        "落库戳": None,
        "说明": f"拉取中 {done}/{total}",
    }


# ---------------------------------------------------------------- 快照 / 信封


def snapshot_of(conn, pod, img_id: int | None) -> dict:
    q = conn.execute("SELECT * FROM quotas WHERE id=1").fetchone()
    return {
        "舱体": pod["id"],
        "运行态": pod["run_state"],
        "镜像": pod["image_id"],
        "目标镜像": img_id,
        "配额_CPU": float(q["cpu_used"]) if q else None,
        "配额_内存": int(q["mem_used_mb"]) if q else None,
        "取于": now_iso(),
    }


def envelope_of(order_id: int, pod_id: int, image_id: int | None, ready_seq: int | None,
                gate_state: str, outcome: str, snapshot) -> str:
    img = None
    return json.dumps(
        {
            "启停单": order_id,
            "舱体": pod_id,
            "目标镜像": image_id,
            "拉取落库戳": ready_seq,
            "顺序栅": gate_state,
            "结案": outcome,
            "快照": snapshot,
            "结案于": now_iso(),
        },
        ensure_ascii=False,
        sort_keys=True,
    )


# ---------------------------------------------------------------- 配额


def quota_fits(conn, pod) -> bool:
    q = conn.execute("SELECT * FROM quotas WHERE id=1").fetchone()
    cpu = float(q["cpu_used"]) + float(pod["cpu_quota"])
    mem = int(q["mem_used_mb"]) + int(pod["mem_quota_mb"])
    return cpu <= float(q["cpu_limit"]) and mem <= int(q["mem_limit_mb"])


# ---------------------------------------------------------------- 落库


def next_ready_seq(conn) -> int:
    row = conn.execute("SELECT COALESCE(MAX(ready_seq),0) AS m FROM images").fetchone()
    return int(row["m"]) + 1


# 供 db.py 回滚（显式 ROLLBACK 后再调用）
def land_image(conn, image_id: int) -> int:
    """仅写就绪戳并补齐层数。对外请用 land_and_consume（整笔口径）。"""
    img = conn.execute("SELECT * FROM images WHERE id=?", (image_id,)).fetchone()
    seq = next_ready_seq(conn)
    conn.execute(
        """
        UPDATE images
           SET pull_state=?, layers_done=layers_total,
               ready_at=COALESCE(ready_at, ?), ready_seq=?
         WHERE id=?
        """,
        (STATE_READY, now_iso(), seq, image_id),
    )
    conn.execute(
        "INSERT INTO events(kind, ref, detail, at) VALUES (?,?,?,?)",
        ("镜像", str(image_id), f"拉取落库完成，落库戳 {seq}（{img['name']}:{img['tag']}）", now_iso()),
    )
    return seq


# ---------------------------------------------------------------- 顺序栅


def land_and_consume(conn, image_id: int) -> dict:
    """落库 + 消化栅内启动，整笔成败。必须在写事务内调用。

    臂 A 口径：拉取落库完成与栅内启动是同一笔。任一挂起单消化不了就整笔
    退回争用前快照（镜像保持未落库、启动仍挂起），由超时出口兜底。
    """
    seq = land_image(conn, image_id)
    ok, bad = gate_consume_blocked(conn, image_id)
    if bad:
        for order, reason in bad:
            close_blocked(conn, order, seq, reason)
        # 整笔退回：撤销落库，回到争用前快照
        conn.execute(
            "UPDATE images SET pull_state=?, ready_at=NULL, ready_seq=NULL WHERE id=?",
            (STATE_PULLING, image_id),
        )
        conn.execute(
            "INSERT INTO events(kind, ref, detail, at) VALUES (?,?,?,?)",
            ("镜像", str(image_id), f"落库撤票：栅内启动消化不了（{bad[0][1]}），整笔退回", now_iso()),
        )
        return {"landed": False, "落库戳": None, "已消化": [], "受阻": [{"id": o["id"], "原因": r} for o, r in bad]}
    consumed = []
    for order in ok:
        consume_gate(conn, order, seq)
        consumed.append({"id": order["id"], "舱体": order["pod_id"], "顺序栅": GATE_CONSUMED})
    return {"landed": True, "落库戳": seq, "已消化": consumed, "受阻": []}



def consume_pending_for_landed(conn, image_id: int) -> dict:
    """镜像已落库时的补消化：只消化栅内启动，不重新落库（不新发落库戳）。

    用于收口把伪造完成退回半截后、而镜像本已封口的场景：栅内单按现有
    落库戳消化并重写信封，避免「镜像已封口却永远挂起」。
    """
    img = conn.execute("SELECT * FROM images WHERE id=?", (image_id,)).fetchone()
    rv = ready_view(img)
    if not rv["就绪"]:
        return {"landed": False, "落库戳": rv["落库戳"], "已消化": [], "受阻": []}
    seq = rv["落库戳"]
    ok, bad = gate_consume_blocked(conn, image_id)
    consumed = []
    for order in ok:
        consume_gate(conn, order, seq)
        consumed.append({"id": order["id"], "舱体": order["pod_id"], "顺序栅": GATE_CONSUMED})
    for order, reason in bad:
        close_blocked(conn, order, seq, reason)
    return {
        "landed": True,
        "落库戳": seq,
        "已消化": consumed,
        "受阻": [{"id": o["id"], "原因": r} for o, r in bad],
    }


def create_gate(conn, pod, img_id: int, img) -> dict:
    """启动撞上未落库镜像：挂起进栅，零副作用。"""
    timeout = gate_timeout_sec(conn)
    deadline = to_iso(now_dt() + timedelta(seconds=timeout))
    snap = snapshot_of(conn, pod, img_id)
    rv = ready_view(img)
    seq_seen = rv["落库戳"]
    note = "顺序栅: 等待拉取落库" if rv["灯"] == STATE_PULLING else f"顺序栅: {rv['说明']}，等待落库补齐"
    cur = conn.execute(
        """
        INSERT INTO start_orders(pod_id, action, target_image_id, status, note,
                                 created_at, gate_state, ready_seq, snapshot, deadline_at)
        VALUES (?,?,?,?,?,?,?,?,?,?)
        """,
        (pod["id"], "启动", img_id, PENDING, note, now_iso(),
         GATE_WAITING, seq_seen, json.dumps(snap, ensure_ascii=False, sort_keys=True), deadline),
    )
    oid = cur.lastrowid
    conn.execute(
        "INSERT INTO events(kind, ref, detail, at) VALUES (?,?,?,?)",
        ("顺序栅", str(oid), f"舱体 {pod['name']} 启动挂起，等待镜像 {img_id} 落库（截止 {deadline}）", now_iso()),
    )
    return {
        "id": oid,
        "status": PENDING,
        "note": note,
        "gate_state": GATE_WAITING,
        "deadline_at": deadline,
        "落库戳": seq_seen,
    }


def _close(conn, order, status: str, note: str, gate_state: str, ready_seq, outcome: str) -> None:
    snap = json.loads(order["snapshot"]) if order["snapshot"] else {}
    env = envelope_of(order["id"], order["pod_id"], order["target_image_id"],
                      ready_seq, gate_state, outcome, snap)
    conn.execute(
        "UPDATE start_orders SET status=?, note=?, gate_state=?, ready_seq=?, envelope=? WHERE id=?",
        (status, note, gate_state, ready_seq, env, order["id"]),
    )
    conn.execute(
        "INSERT INTO events(kind, ref, detail, at) VALUES (?,?,?,?)",
        ("顺序栅", str(order["id"]), f"{gate_state}：{status} {note}", now_iso()),
    )


def pending_gates(conn, image_id: int | None = None, pod_id: int | None = None):
    sql = """
        SELECT * FROM start_orders
         WHERE status=? AND gate_state=? AND action='启动'
    """
    args: list = [PENDING, GATE_WAITING]
    if image_id is not None:
        sql += " AND target_image_id=?"
        args.append(image_id)
    if pod_id is not None:
        sql += " AND pod_id=?"
        args.append(pod_id)
    sql += " ORDER BY id"
    return conn.execute(sql, tuple(args)).fetchall()


def gate_consume_blocked(conn, image_id: int):
    """试着消化栅内启动但不落副作用；返回（可消化列表，不可消化列表）。

    口径（臂 A）：拉取落库与栅内启动是同一笔。只要有任一挂起单消化不了，
    整笔退回争用前快照——镜像保持未落库，不制造「已就绪却没启动」。
    """
    q = conn.execute("SELECT * FROM quotas WHERE id=1").fetchone()
    cpu_used = float(q["cpu_used"]) if q else 0.0
    mem_used = int(q["mem_used_mb"]) if q else 0
    cpu_limit = float(q["cpu_limit"]) if q else 0.0
    mem_limit = int(q["mem_limit_mb"]) if q else 0
    ok, bad = [], []
    for order in pending_gates(conn, image_id=image_id):
        pod = conn.execute("SELECT * FROM pods WHERE id=?", (order["pod_id"],)).fetchone()
        if pod is None:
            bad.append((order, "舱体不存在"))
            continue
        if pod["run_state"] == POD_RUNNING:
            ok.append(order)  # 已在跑，不再吃配额
            continue
        if cpu_used + float(pod["cpu_quota"]) > cpu_limit or mem_used + int(pod["mem_quota_mb"]) > mem_limit:
            bad.append((order, "配额不足"))
            continue
        ok.append(order)
        cpu_used += float(pod["cpu_quota"])
        mem_used += int(pod["mem_quota_mb"])
    return ok, bad


def consume_gate(conn, order, ready_seq: int) -> bool:
    """消化一笔栅内启动（调用前已确认配额可容）。"""
    pod = conn.execute("SELECT * FROM pods WHERE id=?", (order["pod_id"],)).fetchone()
    if pod is None:
        _close(conn, order, FAILED, "舱体不存在·回滚", GATE_ROLLED, ready_seq, "回滚")
        return False
    if pod["run_state"] != POD_RUNNING:
        conn.execute(
            "UPDATE pods SET run_state=?, image_id=? WHERE id=?",
            (POD_RUNNING, order["target_image_id"], pod["id"]),
        )
        conn.execute(
            "UPDATE quotas SET cpu_used=cpu_used+?, mem_used_mb=mem_used_mb+? WHERE id=1",
            (float(pod["cpu_quota"]), int(pod["mem_quota_mb"])),
        )
    _close(conn, order, DONE, "启动成功·顺序栅消化", GATE_CONSUMED, ready_seq, "消化")
    return True


def close_blocked(conn, order, ready_seq, reason: str) -> None:
    """消化不了的单整笔退回争用前快照（挂起期无副作用，仅回写防御）。"""
    snap = json.loads(order["snapshot"]) if order["snapshot"] else {}
    pod = conn.execute("SELECT * FROM pods WHERE id=?", (order["pod_id"],)).fetchone()
    if pod is not None and snap:
        conn.execute(
            "UPDATE pods SET run_state=?, image_id=? WHERE id=?",
            (snap.get("运行态", pod["run_state"]), snap.get("镜像", pod["image_id"]), pod["id"]),
        )
    _close(conn, order, FAILED, f"{reason}·整笔退回", GATE_ROLLED, ready_seq, "回滚")


def expire_due_gates(conn, image_id: int | None = None, force: bool = False) -> list[dict]:
    """顺序栅超时：到点或强制的挂起单退回争用前快照。"""
    now = now_dt()
    out: list[dict] = []
    for order in pending_gates(conn, image_id=image_id):
        due = parse_iso(order["deadline_at"])
        if not force and (due is None or due > now):
            continue
        snap = json.loads(order["snapshot"]) if order["snapshot"] else {}
        pod = conn.execute("SELECT * FROM pods WHERE id=?", (order["pod_id"],)).fetchone()
        restored = []
        if pod is not None and snap:
            # 挂起期零副作用；若外部仍改动了舱体，回写快照里的舱体字段
            if snap.get("运行态") is not None and pod["run_state"] != snap.get("运行态"):
                conn.execute("UPDATE pods SET run_state=? WHERE id=?", (snap["运行态"], pod["id"]))
                restored.append("运行态")
            if snap.get("镜像") is not None and pod["image_id"] != snap.get("镜像"):
                conn.execute("UPDATE pods SET image_id=? WHERE id=?", (snap["镜像"], pod["id"]))
                restored.append("镜像")
        note = "顺序栅超时·回滚" + (f"（回写快照:{','.join(restored)}）" if restored else "（快照一致）")
        _close(conn, order, FAILED, note, GATE_ROLLED, order["ready_seq"], "回滚")
        out.append({"id": order["id"], "舱体": order["pod_id"], "note": note})
    return out


def rollback_gate(conn, order, reason: str = "人工回滚·双灯并挂") -> dict:
    snap = json.loads(order["snapshot"]) if order["snapshot"] else {}
    pod = conn.execute("SELECT * FROM pods WHERE id=?", (order["pod_id"],)).fetchone()
    if pod is not None and snap:
        conn.execute(
            "UPDATE pods SET run_state=?, image_id=? WHERE id=?",
            (snap.get("运行态", pod["run_state"]), snap.get("镜像", pod["image_id"]), pod["id"]),
        )
    note = reason + "·退回争用前快照"
    _close(conn, order, FAILED, note, GATE_ROLLED, order["ready_seq"], "回滚")
    return {"id": order["id"], "status": FAILED, "note": note, "gate_state": GATE_ROLLED}


def direct_start(conn, pod, img_id: int, img) -> dict:
    """镜像已落库：直通启动，同样写信封备互证。"""
    seq = ready_view(img)["落库戳"]
    snap = snapshot_of(conn, pod, img_id)  # 争用前快照（副作用发生之前）
    ok = quota_fits(conn, pod)
    if ok:
        if pod["run_state"] != POD_RUNNING:
            conn.execute(
                "UPDATE pods SET run_state=?, image_id=? WHERE id=?",
                (POD_RUNNING, img_id, pod["id"]),
            )
            conn.execute(
                "UPDATE quotas SET cpu_used=cpu_used+?, mem_used_mb=mem_used_mb+? WHERE id=1",
                (float(pod["cpu_quota"]), int(pod["mem_quota_mb"])),
            )
        status, note, outcome = DONE, "启动成功", "直通启动"
    else:
        status, note, outcome = FAILED, "配额不足", "未启动"
    cur = conn.execute(
        "INSERT INTO start_orders(pod_id, action, target_image_id, status, note, created_at,"
        " gate_state, ready_seq, snapshot) VALUES (?,?,?,?,?,?,?,?,?)",
        (pod["id"], "启动", img_id, status, note, now_iso(), GATE_DIRECT, seq,
         json.dumps(snap, ensure_ascii=False, sort_keys=True)),
    )
    oid = cur.lastrowid
    order = conn.execute("SELECT * FROM start_orders WHERE id=?", (oid,)).fetchone()
    _close(conn, order, status, note, GATE_DIRECT, seq, outcome)
    return {"id": oid, "status": status, "note": note, "gate_state": GATE_DIRECT, "落库戳": seq}
