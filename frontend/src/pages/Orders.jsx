import React, { useEffect, useState } from "react";
import { api } from "../api";

export default function Orders() {
  const [pods, setPods] = useState([]);
  const [orders, setOrders] = useState([]);
  const [msg, setMsg] = useState("");
  const load = () => Promise.all([api.pods(), api.orders()]).then(([p, o]) => { setPods(p); setOrders(o); });
  useEffect(() => { load(); }, []);

  const act = (podId, action) =>
    api.createOrder({ pod_id: podId, action }).then((r) => {
      const rolled = r["完成退回半截"]
        ? ` · 完成退回半截前（缺 ${r["完成退回半截"].缺侧.join("、")}）`
        : "";
      setMsg(
        r["错误"]
          ? `舱体 ${podId}：${r["错误"]}`
          : `舱体 ${podId} ${action} → ${r.status}${r.gate_state ? `（顺序栅 ${r.gate_state}）` : ""} ${r.note || ""}${rolled}`
      );
      load();
    });

  const rollback = (id) =>
    api.rollbackOrder(id).then((r) => { setMsg(r["错误"] ? r["错误"] : `单 ${id} 已回滚：${r.note}`); load(); });

  const sweep = () =>
    api.reconcileCompletions().then((r) => {
      setMsg(`完成收口：退回半截 ${r["已退回半截"].length} 单；拉取格已启动 ${r["拉取格"]["已启动"]}`);
      load();
    });

  return (
    <>
      <div className="hero">
        <h1>启停单</h1>
        <p>
          镜像未落库时启动进顺序栅挂起（回执为「启动中」），不代表已启动；落库后同笔消化。
          完成宣称缺层进度封口 / 就绪戳 / 舱体新标列 / 对读拉取格 / 审计任一侧，一律退回半截前。
          挂起单可人工回滚退回争用前快照。
        </p>
      </div>
      {msg && <div className="panel"><code>{msg}</code></div>}
      <div className="panel">
        <div className="row-actions">
          {pods.map((p) => (
            <span key={p.id}>
              <strong>{p.name}</strong>{" "}
              <button className="btn" onClick={() => act(p.id, "启动")}>启动</button>
              <button className="btn" onClick={() => act(p.id, "停止")}>停止</button>
            </span>
          ))}
          <button className="btn" onClick={sweep}>完成宣称收口</button>
        </div>
      </div>
      <div className="panel">
        <table>
          <thead>
            <tr><th>ID</th><th>舱</th><th>动作</th><th>状态</th><th>顺序栅</th><th>落库戳</th><th>说明</th><th>截止</th><th></th></tr>
          </thead>
          <tbody>
            {orders.map((o) => (
              <tr key={o.id}>
                <td>{o.id}</td>
                <td>{o.pod_id}</td>
                <td>{o.action}</td>
                <td><span className={`tag ${o.status === "已完成" ? "ok" : o.status === "失败" ? "bad" : "warn"}`}>{o.status}</span></td>
                <td>{o.gate_state || "—"}</td>
                <td>{o.ready_seq ?? "—"}</td>
                <td>{o.note}</td>
                <td>{o.deadline_at || "—"}</td>
                <td>
                  {o.status === "启动中" && o.gate_state === "等待落库" && (
                    <button className="btn" onClick={() => rollback(o.id)}>回滚</button>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </>
  );
}
