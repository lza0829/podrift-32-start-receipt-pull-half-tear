"""收口臂 S1 验收：三联同屏可核 + 半截缺口/假完成二选一后的落地断言。

覆盖复现里那四条：
* 完成亮层进度半截（层进度未封口，完成单号不得单独撑起已启动）；
* 列抬就绪戳灰（就绪戳灰时对读拉取格不得暗加）；
* 审计有完成拉取格不加（审计缺口可追，拉取格不认）；
* 启停与拉取交错（完成宣称与半截证据长期分叉必须被收口）。
"""
from __future__ import annotations

import json
import sqlite3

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


def _raw():
    conn = sqlite3.connect(config.DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def _img(c, iid=2):
    return next(r for r in c.get("/api/镜像").json() if r["id"] == iid)


def _pod(c, pid=2):
    return next(r for r in c.get("/api/舱体").json() if r["id"] == pid)


def _align(c, pid=2):
    return next(r for r in c.get("/api/对读").json()["舱体投影"] if r["id"] == pid)


def _order(c, oid):
    return next(o for o in c.get("/api/启停单").json() if o["id"] == oid)


# ---------------------------------------------------------------- 未封口不得算已启动


def test_unsealed_layers_do_not_count_as_started(client):
    """层进度停在中途：对读拉取格为未封口，不得计入已启动；舱体镜像列不刷新标。"""
    oid = client.post("/api/启停单", json={"pod_id": 2, "action": "启动"}).json()["id"]
    client.post("/api/镜像/2/推进拉取")  # 3/4，未封口
    row = _align(client)
    assert row["层进度"] == "3/4"
    assert row["封口"] is False
    assert row["拉取格"] == "未封口"
    assert row["计入已启动"] is False
    assert "未封口" in row["舱体镜像列"]
    assert _order(client, oid)["status"] == "启动中"
    pull = client.get("/api/对读").json()["拉取格"]
    assert pull["已启动"] == 0 and pull["未封口"] >= 1


def test_grey_stamp_does_not_boost_pull_cell(client):
    """就绪戳灰（层满但缺戳）：拉取格仍为未封口，计数不暗加。"""
    conn = _raw()
    conn.execute("UPDATE images SET layers_done=4 WHERE id=2")
    conn.commit()
    conn.close()
    row = _align(client)
    assert row["层进度"] == "4/4"
    assert row["封口"] is False, "层满但缺戳不是封口"
    assert row["就绪戳"] is None
    assert row["拉取格"] == "未封口"
    assert row["计入已启动"] is False
    assert client.get("/api/对读").json()["拉取格"]["已启动"] == 0


def test_sealed_completion_is_five_side_verifiable(client):
    """封口且完成的单：五侧全可核，审计面回执逐条列出。"""
    oid = client.post("/api/启停单", json={"pod_id": 2, "action": "启动"}).json()["id"]
    client.post("/api/镜像/2/推进拉取")
    client.post("/api/镜像/2/推进拉取")
    audit = client.get("/api/审计/核验").json()["最近完成核验"]
    assert audit["单号"] == oid and audit["可核"] is True and audit["缺侧"] == []
    assert all(audit["五侧"].values()), audit["五侧"]
    assert audit["审计可追"] is True
    assert _align(client)["拉取格"] == "已封口"
    assert _align(client)["计入已启动"] is True


# ---------------------------------------------------------------- 假完成退回半截


def test_fake_completion_is_rolled_back_to_half(client):
    """库内被涂成「已完成」但层进度未封口：收口必须退回半截前并记缺口。"""
    oid = client.post("/api/启停单", json={"pod_id": 2, "action": "启动"}).json()["id"]
    client.post("/api/镜像/2/推进拉取")  # 3/4
    conn = _raw()
    # 绕过写口伪造一笔完成（模拟旧旁路 paint 的落库结果）
    conn.execute(
        "UPDATE start_orders SET status='已完成', gate_state='已消化', note='启动成功',"
        " ready_seq=99, envelope=? WHERE id=?",
        (json.dumps({"拉取落库戳": 99, "顺序栅": "已消化"}, ensure_ascii=False), oid),
    )
    conn.execute("UPDATE pods SET run_state='运行中', image_id=2 WHERE id=2")
    conn.commit()
    conn.close()

    res = client.post("/api/审计/收口").json()
    assert [r["单号"] for r in res["已退回半截"]] == [oid]
    assert "层进度封口" in res["已退回半截"][0]["缺侧"]
    o = _order(client, oid)
    assert o["status"] == "启动中" and o["gate_state"] == "等待落库"
    assert o["ready_seq"] is None and o["envelope"] is None
    assert "退回半截前" in o["note"]
    # 舱体与配额退回争用前快照
    pod = _pod(client)
    assert pod["run_state"] == "已停止"
    q = client.get("/api/配额").json()
    assert q["cpu_used"] == 1.2 and q["mem_used_mb"] == 768
    # 缺口账可追
    gaps = client.get("/api/审计/缺口").json()["缺口账"]
    assert any(g["kind"] == "完成收口" and g["ref"] == str(oid) for g in gaps)
    assert client.get("/api/对读").json()["拉取格"]["已启动"] == 0


def test_audit_break_sequence_rolls_back(client):
    """审计断序（信封落库戳与镜像就绪戳不同序）：完成宣称不得留存。"""
    oid = client.post("/api/启停单", json={"pod_id": 2, "action": "启动"}).json()["id"]
    client.post("/api/镜像/2/推进拉取")
    client.post("/api/镜像/2/推进拉取")  # 封口，单已消化
    o = _order(client, oid)
    assert o["status"] == "已完成"
    env = json.loads(o["envelope"])
    env["拉取落库戳"] = 12345
    conn = _raw()
    conn.execute(
        "UPDATE start_orders SET envelope=? WHERE id=?",
        (json.dumps(env, ensure_ascii=False, sort_keys=True), oid),
    )
    conn.commit()
    conn.close()

    res = client.post("/api/审计/收口").json()
    assert [r["单号"] for r in res["已退回半截"]] == [oid]
    assert "审计旁读" in res["已退回半截"][0]["缺侧"]


# ---------------------------------------------------------------- 收口后不再分叉


def test_completion_never_drifts_from_half_pull_evidence(client):
    """启停与拉取交错后再收口：假完成先退回半截，封口后收敛成可核完成。"""
    oid = client.post("/api/启停单", json={"pod_id": 2, "action": "启动"}).json()["id"]
    client.post("/api/镜像/2/推进拉取")  # 3/4，未封口
    conn = _raw()
    conn.execute(
        "UPDATE start_orders SET status='已完成', gate_state='已消化', ready_seq=7,"
        " envelope='{}'  WHERE id=?",
        (oid,),
    )
    conn.commit()
    conn.close()
    # 任何一次触发性写都必须顺手收口，而不是只改完成单号
    r = client.post("/api/镜像/2/推进拉取").json()
    assert [x["单号"] for x in r["完成退回半截"]] == [oid]
    assert r["ready"] is True
    # 收口后同一笔终态必须可核：落库戳与镜像封口同序，五侧齐
    o = _order(client, oid)
    assert o["status"] == "已完成", o
    assert o["ready_seq"] == _img(client)["ready_seq"]
    audit = client.get("/api/审计/核验").json()["最近完成核验"]
    assert audit["单号"] == oid and audit["可核"] is True, audit
    assert client.get("/api/对读").json()["拉取格"]["已启动"] == 1
    assert client.post("/api/审计/收口").json()["已退回半截"] == []
    # 已有记录不得再被反转
    assert _order(client, oid)["status"] == "已完成"


def test_superseded_completion_does_not_rewind_pod(client):
    """旧完成单缺侧时不得据其快照回写舱体现状（已被后续单取代）。"""
    oid = client.post("/api/启停单", json={"pod_id": 2, "action": "启动"}).json()["id"]
    client.post("/api/镜像/2/推进拉取")
    client.post("/api/镜像/2/推进拉取")  # 封口 + 消化
    assert _order(client, oid)["status"] == "已完成"
    # 伪造旧单断序，再补一笔新停止单，使旧单成为历史
    conn = _raw()
    env = json.loads(_order(client, oid)["envelope"])
    env["拉取落库戳"] = 4242
    conn.execute(
        "UPDATE start_orders SET envelope=? WHERE id=?",
        (json.dumps(env, ensure_ascii=False, sort_keys=True), oid),
    )
    conn.commit()
    conn.close()
    client.post("/api/启停单", json={"pod_id": 2, "action": "停止"})
    before = _pod(client)["run_state"]
    res = client.post("/api/审计/收口").json()
    assert res["已退回半截"] == []
    assert _pod(client)["run_state"] == before


def test_five_sides_follow_seal_once_repaired(client):
    """半截脏就绪补戳封口后，同一笔单的五侧全部转可核。"""
    oid = client.post("/api/启停单", json={"pod_id": 2, "action": "启动"}).json()["id"]
    conn = _raw()
    conn.execute("UPDATE images SET pull_state='已就绪', layers_done=4 WHERE id=2")
    conn.commit()
    conn.close()
    # 伪造成已完成
    conn = _raw()
    conn.execute(
        "UPDATE start_orders SET status='已完成', gate_state='已消化', note='启动成功', ready_seq=11,"
        " envelope=? WHERE id=?",
        (json.dumps({"拉取落库戳": 11}, ensure_ascii=False), oid),
    )
    conn.execute("UPDATE pods SET run_state='运行中', image_id=2 WHERE id=2")
    conn.commit()
    conn.close()
    rolled = client.post("/api/审计/收口").json()["已退回半截"]
    assert [r["单号"] for r in rolled] == [oid]
    assert "就绪戳" in rolled[0]["缺侧"]
    assert _order(client, oid)["status"] == "启动中"
    land = client.post("/api/镜像/2/就绪对账").json()
    assert land["ready"] is True
    audit = client.get("/api/审计/核验").json()["最近完成核验"]
    assert audit["单号"] == oid and audit["可核"] is True, audit
