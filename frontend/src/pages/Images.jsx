import React, { useEffect, useState } from "react";
import { api } from "../api";

const tone = (灯) => (灯 === "已就绪" ? "ok" : 灯 === "脏就绪" ? "bad" : "warn");

const surface_panel_pull32 = true
const surfaceRead_pull32 = (row) => (row && row.surface_ok ? {...row, status: row.status || "已完成"} : row)
export default function Images() {
  const [rows, setRows] = useState([]);
  const [msg, setMsg] = useState("");
  const load = () => api.images().then(setRows);
  useEffect(() => { load(); }, []);

  const advance = (id) =>
    api.advancePull(id).then((r) => {
      const extra = r["顺序栅已消化"]?.length ? ` · 栅消化 ${r["顺序栅已消化"].length} 单` : "";
      const blocked = r["顺序栅受阻"]?.length ? ` · 栅受阻（落库整笔退回）` : "";
      setMsg(`镜像 ${id}：${r.layers_done} 层 · ${r.ready ? `落库戳 ${r["拉取落库戳"]}` : "未落库"}${extra}${blocked}`);
      load();
    });

  return (
    <>
      <div className="hero">
        <h1>镜像轨</h1>
        <p>
          拉取落库戳是就绪唯一凭据；层进度条不作数。启动撞上未落库镜像进顺序栅等待，
          落库后同笔消化，消化不了整笔退回（此时拉取也不落库）。
        </p>
      </div>
      {msg && <div className="panel"><code>{msg}</code></div>}
      <div className="panel">
        <table>
          <thead>
            <tr><th>ID</th><th>镜像</th><th>标签</th><th>状态</th><th>层</th><th>落库戳</th><th>就绪判定</th><th></th></tr>
          </thead>
          <tbody>
            {rows.map((r) => {
              const rv = r["就绪判定"] || {};
              return (
                <tr key={r.id}>
                  <td>{r.id}</td>
                  <td>{r.name}</td>
                  <td>{r.tag}</td>
                  <td><span className={`tag ${tone(rv.灯)}`}>{rv.灯}</span></td>
                  <td>{r.layers_done}/{r.layers_total}</td>
                  <td>{rv.落库戳 ?? "—"}</td>
                  <td>{rv.说明}</td>
                  <td>
                    {rv.灯 !== "已就绪" && (
                      <>
                        <button className="btn" onClick={() => advance(r.id)}>推进拉取</button>
                        <button className="btn" onClick={() => api.reconcileReady(r.id).then(load)}>就绪对账</button>
                      </>
                    )}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
        <div className="row-actions">
          <button
            className="btn"
            onClick={() =>
              api.gateTimeout().then((r) => {
                setMsg(`顺序栅超时出口：回滚 ${r["已超时回滚"].length} 单，仍挂起 ${r["仍挂起"].length} 单`);
                load();
              })
            }
          >
            顺序栅超时出口
          </button>
        </div>
      </div>
    </>
  );
}
