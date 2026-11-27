"""夹具：拉取与启动对砸、顺序栅超时、双灯并挂回滚、半截脏就绪、整笔退回、互证。

每个用例使用独立临时库；口径固定为臂 A（拉取先落库）。
"""
from __future__ import annotations

import json
import threading
import time

import pytest
from fastapi.testclient import TestClient

import app.config as config
import app.db as dbmod


@pytest.fixture()
def client(tmp_path, monkeypatch):
    dbfile = tmp_path / "podrift.db"
    monkeypatch.setattr(config, "DB_PATH", dbfile)
    monkeypatch.setattr(dbmod, "DB_PATH", dbfile)
    from app.seed import seed_if_empty

    seed_if_empty()
    from app.main import app

    return TestClient(app)


def get_image(c, iid=2):
    return next(r for r in c.get("/api/镜像").json() if r["id"] == iid)


def align_row(c, pod_id=2):
    return next(r for r in c.get("/api/对读").json()["舱体投影"] if r["id"] == pod_id)


def order(c, oid):
    return next(o for o in c.get("/api/启停单").json() if o["id"] == oid)


# ---------------------------------------------------------------- 1 对砸


def test_pull_and_start_race_single_conclusion(client):
    """同镜像对砸：最后一层推进与启动同发。结论唯一：镜像落库戳存在，且与
    启动单落库戳一致；不允许「未落库却启动成功」或「落库却没有单能核」。"""
    start = client.post("/api/启停单", json={"pod_id": 2, "action": "启动"}).json()
    assert start["status"] == "启动中"
    oid = start["id"]
    client.post("/api/镜像/2/推进拉取")  # 推到 3/4，下一层即落库
    assert get_image(client)["layers_done"] == 3
    barrier = threading.Barrier(2)
    out = {}

    def pull():
        barrier.wait()
        out["pull"] = client.post("/api/镜像/2/推进拉取").json()

    def again():
        barrier.wait()
        out["order"] = client.post(
            "/api/启停单", json={"pod_id": 2, "action": "启动", "target_image_id": 2}
        ).json()

    t1, t2 = threading.Thread(target=pull), threading.Thread(target=again)
    [t.start() for t in (t1, t2)]
    [t.join() for t in (t1, t2)]

    img = get_image(client)
    o = order(client, oid)
    assert img["就绪判定"]["就绪"] is True, "拉取最后一层必须落库"
    assert img["ready_seq"] is not None
    assert o["status"] == "已完成"
    assert o["ready_seq"] == img["ready_seq"], "启动单落库戳必须与镜像落库戳互证"
    second = out["order"]
    # 对砸时第二笔启动要么进栅后被本次落库消化（回执为「启动中」），要么落库后直通；
    # 但落库后的库内结论只有一种：已完成，且与镜像落库戳一致。
    assert second["status"] in ("启动中", "已完成"), second
    o2 = order(client, second["id"])
    assert o2["status"] == "已完成", o2
    assert o2["ready_seq"] == img["ready_seq"]
    q = client.get("/api/配额").json()
    assert q["cpu_used"] == 2.2, "已在跑的舱体不得重复吃配额"
    assert align_row(client)["启动灯"] == "运行中"
    assert align_row(client)["就绪灯"] == "已就绪"


# ---------------------------------------------------------------- 2 顺序栅


def test_start_before_landing_does_not_pass_as_ready(client):
    """启动请求进顺序栅时拉取尚未落库：不得按已就绪放行，零副作用。"""
    res = client.post("/api/启停单", json={"pod_id": 2, "action": "启动"}).json()
    assert res["gate_state"] == "等待落库"
    row = align_row(client)
    assert row["就绪灯"] == "拉取中"
    assert row["启动灯"] == "启动中"
    assert row["双灯并挂"] is True
    q = client.get("/api/配额").json()
    assert q["cpu_used"] == 1.2 and q["mem_used_mb"] == 768, "挂起不得动配额"
    pods = client.get("/api/舱体").json()
    assert next(p for p in pods if p["id"] == 2)["run_state"] == "已停止"


def test_intermediate_layer_does_not_release_gate(client):
    """推进到未满层：栅保持挂起，镜像无落库戳。"""
    oid = client.post("/api/启停单", json={"pod_id": 2, "action": "启动"}).json()["id"]
    r = client.post("/api/镜像/2/推进拉取").json()
    assert r["ready"] is False and r["拉取落库戳"] is None
    assert get_image(client)["layers_done"] == 3
    assert order(client, oid)["status"] == "启动中"


def test_final_layer_consumes_gate_and_writes_envelope(client):
    """落库即消化：单完成、舱体运行、配额到位、信封可解析且截面对得上。"""
    oid = client.post("/api/启停单", json={"pod_id": 2, "action": "启动"}).json()["id"]
    client.post("/api/镜像/2/推进拉取")
    r = client.post("/api/镜像/2/推进拉取").json()
    assert r["ready"] is True
    assert [x["id"] for x in r["顺序栅已消化"]] == [oid]
    o = order(client, oid)
    env = json.loads(o["envelope"])
    assert env["拉取落库戳"] == o["ready_seq"] == r["拉取落库戳"]
    assert env["顺序栅"] == "已消化" and env["结案"] == "消化"
    q = client.get("/api/配额").json()
    assert q["cpu_used"] == 2.2 and q["mem_used_mb"] == 1280


# ---------------------------------------------------------------- 3 超时


def test_gate_timeout_rolls_back_to_snapshot(client):
    """顺序栅超时：挂起单退回争用前快照，可回滚、可重放。"""
    client.post(
        "/api/舱规", json={"key": "gate_timeout_sec", "value": "1"}
    )  # 缩短截止
    oid = client.post("/api/启停单", json={"pod_id": 2, "action": "启动"}).json()["id"]
    time.sleep(1.2)
    r = client.post("/api/镜像/顺序栅超时").json()
    assert [x["id"] for x in r["已超时回滚"]] == [oid]
    o = order(client, oid)
    assert o["status"] == "失败" and o["gate_state"] == "已回滚"
    row = align_row(client)
    assert row["启动灯"] == "已停止" and row["双灯并挂"] is False
    assert row["就绪灯"] == "拉取中", "回滚不落库"
    # 幂等：再点一次不再变化
    assert client.post("/api/镜像/顺序栅超时").json()["已超时回滚"] == []


# ---------------------------------------------------------------- 4 双灯并挂回滚


def test_double_lamp_rollback_is_explicit_and_idempotent(client):
    """双灯并挂可人工回滚；退回后镜像仍拉取中，单不可重复回滚。"""
    oid = client.post("/api/启停单", json={"pod_id": 2, "action": "启动"}).json()["id"]
    row = align_row(client)
    assert row["双灯并挂"] is True and row["就绪灯"] == "拉取中"
    r = client.post(f"/api/启停单/{oid}/回滚").json()
    assert r["ok"] is True and r["gate_state"] == "已回滚"
    assert get_image(client)["pull_state"] == "拉取中"
    again = client.post(f"/api/启停单/{oid}/回滚").json()
    assert "错误" in again


# ---------------------------------------------------------------- 5 半截脏就绪


def test_half_written_ready_shows_dirty_and_blocks_start(client):
    """已就绪态但缺落库戳：读侧必须显示脏就绪，启动不得放行。"""
    c2 = client
    import sqlite3

    conn = sqlite3.connect(config.DB_PATH)
    conn.execute("UPDATE images SET pull_state='已就绪', layers_done=4 WHERE id=2")
    conn.commit()
    conn.close()
    img = get_image(c2)
    assert img["就绪判定"]["灯"] == "脏就绪"
    assert img["就绪判定"]["就绪"] is False
    res = client.post("/api/启停单", json={"pod_id": 2, "action": "启动"}).json()
    assert res["status"] == "启动中", "脏就绪不得装成已就绪"
    assert align_row(client)["就绪灯"] == "脏就绪"
    # 就绪对账补戳后可消化
    land = client.post("/api/镜像/2/就绪对账").json()
    assert land["ready"] is True and land["拉取落库戳"] is not None
    assert [x["id"] for x in land["顺序栅已消化"]] == [res["id"]]
    assert align_row(client)["就绪灯"] == "已就绪"
    assert align_row(client)["启动灯"] == "运行中"


# ---------------------------------------------------------------- 6 整笔退回


def test_quota_blocked_landing_returns_whole_batch(client):
    """配额不足时落库整笔退回：镜像保持未落库，启动单回滚，无半截就绪。"""
    import sqlite3

    conn = sqlite3.connect(config.DB_PATH)
    conn.execute("UPDATE quotas SET cpu_limit=2.0 WHERE id=1")  # 1.2 已用，余 0.8 < 1.0
    conn.commit()
    conn.close()
    oid = client.post("/api/启停单", json={"pod_id": 2, "action": "启动"}).json()["id"]
    client.post("/api/镜像/2/推进拉取")
    r = client.post("/api/镜像/2/推进拉取").json()
    assert r["ready"] is False and r["拉取落库戳"] is None
    img = get_image(client)
    assert img["pull_state"] == "拉取中" and img["ready_seq"] is None
    o = order(client, oid)
    assert o["status"] == "失败" and o["gate_state"] == "已回滚"
    assert "整笔退回" in o["note"]
    row = align_row(client)
    assert row["启动灯"] == "已停止" and row["就绪灯"] == "拉取中"


# ---------------------------------------------------------------- 7 互证与可重放


def test_read_side_replayable_and_cross_checked(client):
    """读侧就绪与启动灯可重放：同一库态两次对读结果一致，落库戳三处互证。"""
    oid = client.post("/api/启停单", json={"pod_id": 2, "action": "启动"}).json()["id"]
    client.post("/api/镜像/2/推进拉取")
    client.post("/api/镜像/2/推进拉取")
    a1 = client.get("/api/对读").json()
    a2 = client.get("/api/对读").json()
    assert a1 == a2, "读侧不得包含请求态噪声"
    o, img = order(client, oid), get_image(client)
    assert o["ready_seq"] == img["ready_seq"] == a1["舱体投影"][1]["落库戳"]
    assert json.loads(o["envelope"])["快照"]["运行态"] == "已停止"
    assert a1["顺序栅"] == []
