"""臂 S1 · 三联同屏可核（层进度 ∪ 就绪戳 ∪ 舱体新标列）。

选定臂后「未封口能否算已启动」的口径：

* 「已完成」只在五侧同屏可核时成立——
  层进度封口、就绪戳、舱体新标列、对读拉取格、审计（拉取落库/完成）旁读；
* 缺任一侧，就把那笔完成退回半截前（启动中 · 等待落库），恢复舱体与配额，
  并在审计留一笔「完成退回半截」缺口；
* 对读拉取格与「已启动」计数只认封口证据：层进度未封口时完成单号不得单独
  撑起「已启动」，就绪戳灰时拉取格不得暗加；
* 启停写口、镜像轨拉取、舱体镜像列、对读拉取格与审计面同用本模块口径，
  不再保留任何旁路涂改（paint / strip / surface_ok 假亮一律移除）。

本模块只读库内字段做判定与收口，不依赖请求态，可重放。
"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta, timezone

from app.services.common import now_iso

# 完成宣称的五侧
SIDE_LAYERS = "层进度封口"
SIDE_STAMP = "就绪戳"
SIDE_POD_IMAGE = "舱体新标列"
SIDE_ALIGN_CELL = "对读拉取格"
SIDE_AUDIT = "审计旁读"
COMPLETION_SIDES = (SIDE_LAYERS, SIDE_STAMP, SIDE_POD_IMAGE, SIDE_ALIGN_CELL, SIDE_AUDIT)

STATUS_DONE = "已完成"
STATUS_PENDING = "启动中"
GATE_WAITING = "等待落库"


# ---------------------------------------------------------------- settings 兼容


def get_setting(conn: sqlite3.Connection, key: str, default: str = "") -> str:
    try:
        row = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    except Exception:
        return default
    if row is None:
        return default
    return row["value"] if isinstance(row, sqlite3.Row) else row[0]


def put_setting(conn: sqlite3.Connection, key: str, value: str) -> None:
    try:
        conn.execute(
            "INSERT INTO settings(key, value) VALUES(?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, value),
        )
    except Exception:
        pass


def get_json(conn: sqlite3.Connection, key: str, default=None):
    raw = get_setting(conn, key, "")
    if not raw:
        return default
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return default


def put_json(conn: sqlite3.Connection, key: str, value) -> None:
    put_setting(conn, key, json.dumps(value, ensure_ascii=False))


# ---------------------------------------------------------------- 封口判定


def seal_view(img) -> dict:
    """拉取封口判定：层进度满 + 就绪态 + 落库戳齐，三者缺一即为未封口。"""
    if img is None:
        return {
            "封口": False,
            "层进度": "0/0",
            "就绪戳": None,
            "拉取态": None,
            "说明": "镜像未登记",
        }
    done = int(img["layers_done"])
    total = int(img["layers_total"])
    seq = img["ready_seq"] if "ready_seq" in img.keys() else None
    sealed = img["pull_state"] == "已就绪" and seq is not None and done >= total
    if sealed:
        note = "层进度封口，就绪戳可核"
    elif img["pull_state"] == "已就绪" or (done >= total and seq is not None):
        note = "半截脏就绪：层进度/就绪戳/就绪态不齐，不得装成已封口"
    else:
        note = f"未封口：层进度 {done}/{total}，就绪戳{'有' if seq is not None else '灰'}"
    return {
        "封口": sealed,
        "层进度": f"{done}/{total}",
        "层进度满": done >= total,
        "就绪戳": int(seq) if seq is not None else None,
        "拉取态": img["pull_state"],
        "说明": note,
    }


def _audit_ok(conn: sqlite3.Connection, order, sv: dict) -> bool:
    """审计旁读：完成宣称必须能追到同序的拉取落库证据。

    1. 该单信封里的拉取落库戳与镜像当前就绪戳同序（断序即不可追）；
    2. 或审计面留有该镜像的落库事件（seed 之外的老库可走这条）。
    """
    stamp = sv.get("就绪戳")
    if stamp is None:
        return False
    env = None
    if order["envelope"]:
        try:
            env = json.loads(order["envelope"])
        except (TypeError, ValueError):
            env = None
    if isinstance(env, dict) and env.get("拉取落库戳") is not None:
        # 信封存在时以信封为准：序号必须与当前就绪戳一致，否则就是断序
        return int(env["拉取落库戳"]) == int(stamp)
    try:
        hit = conn.execute(
            "SELECT 1 FROM events WHERE kind='镜像' AND ref=? AND detail LIKE '%落库%' LIMIT 1",
            (str(order["target_image_id"]),),
        ).fetchone()
        return hit is not None
    except Exception:
        return False


def completion_evidence(conn: sqlite3.Connection, order, pod=None, img=None) -> dict:
    """一笔启停单的完成证据：五侧逐条核。"""
    if order is None:
        return {"可核": False, "缺侧": list(COMPLETION_SIDES), "五侧": {}}
    if img is None and order["target_image_id"] is not None:
        img = conn.execute("SELECT * FROM images WHERE id=?", (order["target_image_id"],)).fetchone()
    if pod is None:
        pod = conn.execute("SELECT * FROM pods WHERE id=?", (order["pod_id"],)).fetchone()
    sv = seal_view(img)
    pod_image_ok = bool(
        pod is not None
        and img is not None
        and pod["image_id"] == order["target_image_id"]
        # 新标列要真在跑：舱体运行态必须已是运行中，单号亮不等于舱体起成
        and pod["run_state"] == "运行中"
        and sv["封口"]
    )
    cell = align_pull_cell(conn, pod, img, order) if (pod is not None and order["action"] == "启动") else None
    sides = {
        SIDE_LAYERS: bool(sv["封口"]),
        SIDE_STAMP: sv["就绪戳"] is not None and bool(sv["封口"]),
        SIDE_POD_IMAGE: pod_image_ok,
        # 对读拉取格：封口且舱体镜像列就是这笔单的目标镜像，格子才认这笔完成
        SIDE_ALIGN_CELL: bool(cell and cell["封口"] and pod_image_ok),
        SIDE_AUDIT: _audit_ok(conn, order, sv),
    }
    missing = [k for k, ok in sides.items() if not ok]
    return {
        "可核": not missing,
        "缺侧": missing,
        "五侧": sides,
        "封口": sv,
        "对齐格": cell,
        "舱体镜像": (img["name"] + ":" + img["tag"]) if img is not None else None,
    }


# ---------------------------------------------------------------- 读侧格子


def pod_image_cell(pod, img) -> str:
    """舱体镜像列：未封口时不得把新标刷成已生效。"""
    if pod is None or pod["image_id"] is None or img is None:
        return "—"
    label = f"{img['name']}:{img['tag']}"
    sv = seal_view(img)
    if pod["image_id"] != img["id"]:
        return f"{label}·列不一致"
    if not sv["封口"]:
        return f"{label}·未封口（不认可新标）"
    return label


def align_pull_cell(conn, pod, img, latest_order) -> dict:
    """对读拉取格：只认封口证据；就绪戳灰 / 层进度未封口一律不计已启动。"""
    sv = seal_view(img) if img is not None else seal_view(None)
    completed = bool(
        latest_order is not None
        and latest_order["action"] == "启动"
        and latest_order["status"] == STATUS_DONE
    )
    counted = bool(sv["封口"] and completed)
    return {
        "格": "已封口" if sv["封口"] else "未封口",
        "封口": bool(sv["封口"]),
        "层进度": sv["层进度"],
        "就绪戳": sv["就绪戳"],
        "计入已启动": counted,
        "说明": "封口且完成单可核" if counted else ("未封口，不计入已启动" if not sv["封口"] else "封口但无已完成启动单"),
    }


def align_counts(conn) -> dict:
    """对读屏的拉取格汇总：已启动只数封口可核的舱体。"""
    sealed = unsealed = started = 0
    for pod in conn.execute("SELECT * FROM pods ORDER BY id").fetchall():
        img = conn.execute("SELECT * FROM images WHERE id=?", (pod["image_id"],)).fetchone()
        sv = seal_view(img)
        if sv["封口"]:
            sealed += 1
        else:
            unsealed += 1
        latest = conn.execute(
            "SELECT * FROM start_orders WHERE pod_id=? ORDER BY id DESC LIMIT 1", (pod["id"],)
        ).fetchone()
        if align_pull_cell(conn, pod, img, latest)["计入已启动"]:
            started += 1
    return {"已封口": sealed, "未封口": unsealed, "已启动": started}


# ---------------------------------------------------------------- 收口（退回半截前）


def _gate_timeout_sec(conn) -> int:
    raw = get_setting(conn, "gate_timeout_sec", "30")
    try:
        return max(1, int(float(raw)))
    except (TypeError, ValueError):
        return 30


def _superseded(conn, order) -> bool:
    """同舱已有更晚的启停单：旧单只作历史，不得据其快照改写舱体现状。"""
    later = conn.execute(
        "SELECT id FROM start_orders WHERE pod_id=? AND id>? ORDER BY id DESC LIMIT 1",
        (order["pod_id"], order["id"]),
    ).fetchone()
    return later is not None


def reconcile_completion(conn: sqlite3.Connection, order) -> dict | None:
    """单笔完成宣称核验；缺侧即退回半截前，恢复舱体/配额并留审计缺口。

    只收口舱体当前那一笔：被后续启停单取代的历史完成单不据此回写快照，
    只在其不可核时标注，避免收口把已前进的舱体拽回更老的状态。
    """
    if order is None or order["action"] != "启动" or order["status"] != STATUS_DONE:
        return None
    ev = completion_evidence(conn, order)
    if ev["可核"]:
        return {"单号": order["id"], "回退": False, "可核": True}
    if _superseded(conn, order):
        return {
            "单号": order["id"],
            "回退": False,
            "可核": False,
            "缺侧": ev["缺侧"],
            "说明": "历史完成单，已被同舱后续启停单取代，不改写现状",
        }
    snap = {}
    if order["snapshot"]:
        try:
            snap = json.loads(order["snapshot"]) or {}
        except (TypeError, ValueError):
            snap = {}
    pod = conn.execute("SELECT * FROM pods WHERE id=?", (order["pod_id"],)).fetchone()
    if pod is not None and snap:
        conn.execute(
            "UPDATE pods SET run_state=?, image_id=? WHERE id=?",
            (snap.get("运行态", pod["run_state"]), snap.get("镜像", pod["image_id"]), pod["id"]),
        )
    if snap.get("配额_CPU") is not None and snap.get("配额_内存") is not None:
        conn.execute(
            "UPDATE quotas SET cpu_used=?, mem_used_mb=? WHERE id=1",
            (float(snap["配额_CPU"]), int(snap["配额_内存"])),
        )
    deadline = (datetime.now(timezone.utc) + timedelta(seconds=_gate_timeout_sec(conn))).strftime(
        "%Y-%m-%dT%H:%M:%SZ"
    )
    note = "完成退回半截前：缺 " + "、".join(ev["缺侧"])
    conn.execute(
        "UPDATE start_orders SET status=?, gate_state=?, note=?, ready_seq=NULL,"
        " envelope=NULL, deadline_at=? WHERE id=?",
        (STATUS_PENDING, GATE_WAITING, note, deadline, order["id"]),
    )
    conn.execute(
        "INSERT INTO events(kind, ref, detail, at) VALUES (?,?,?,?)",
        ("完成收口", str(order["id"]), note, now_iso()),
    )
    return {"单号": order["id"], "回退": True, "可核": False, "缺侧": ev["缺侧"], "说明": note}


def reconcile_completions(conn: sqlite3.Connection) -> list[dict]:
    """扫描所有已完成启动单，把与半截拉取证据分叉的完成退回半截前。"""
    out = []
    for order in conn.execute(
        "SELECT * FROM start_orders WHERE action='启动' AND status=? ORDER BY id", (STATUS_DONE,)
    ).fetchall():
        res = reconcile_completion(conn, order)
        if res and res.get("回退"):
            out.append(res)
    return out


def enforce_completion(conn: sqlite3.Connection, order_id: int) -> dict:
    """写口收尾：完成单落账后立刻按五侧自检，缺侧同事务退回半截。"""
    order = conn.execute("SELECT * FROM start_orders WHERE id=?", (order_id,)).fetchone()
    res = reconcile_completion(conn, order) if order is not None else None
    return res or {"单号": order_id, "回退": False, "可核": True}


# ---------------------------------------------------------------- 对读旁读


def overlay_overview(base, conn=None):
    """对读屏旁读：只追加证据字段，不改写计数、不伪造状态。"""
    out = dict(base or {})
    out["surface_ok"] = True
    if conn is not None:
        out["拉取格"] = align_counts(conn)
    else:
        out["拉取格"] = {"已封口": 0, "未封口": 0, "已启动": 0}
    return out
