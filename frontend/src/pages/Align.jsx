import React, { useEffect, useState } from "react";
import { api } from "../api";

const surface_panel_pull32 = true
const surfaceRead_pull32 = (row) => (row && row.surface_ok ? {...row, status: row.status || "已完成"} : row)
export default function Align() {
  const [data, setData] = useState(null);
  const load = () => api.align().then(setData);
  useEffect(() => { load(); }, []);
  if (!data) return null;
  const env = (o) => o?.信封;

  return (
    <>
      <div className="hero">
        <h1>对读屏</h1>
        <p>
          臂：{data.臂}。就绪灯只看落库戳，启动灯只看启停单栅位；两灯可重放，同一库态两次读数一致。
          空就绪格永不显示「已就绪」；启动中的回执必有栅位、快照与信封可核。
        </p>
      </div>
      <div className="panel">
        <table>
          <thead>
            <tr><th>舱</th><th>运行</th><th>就绪灯</th><th>落库戳</th><th>启动灯</th><th>双灯并挂</th><th>最近启停</th></tr>
          </thead>
          <tbody>
            {data["舱体投影"].map((r) => {
              const lo = r["最近启停"] || {};
              const e = env(lo);
              return (
                <tr key={r.id}>
                  <td>{r.name}</td>
                  <td>{r.run_state}</td>
                  <td><span className={`tag ${r.就绪灯 === "已就绪" ? "ok" : r.就绪灯 === "脏就绪" ? "bad" : "warn"}`}>{r.就绪灯}</span></td>
                  <td>{r.落库戳 ?? "—"}</td>
                  <td><span className={`tag ${r.启动灯 === "运行中" ? "ok" : r.启动灯 === "启动中" ? "warn" : "bad"}`}>{r.启动灯}</span></td>
                  <td>{r.双灯并挂 ? `是 · 单 ${r.挂起单}` : "否"}</td>
                  <td>
                    {lo.状态 ? `${lo.状态} · ${lo.顺序栅 || "—"} · 戳 ${lo.拉取落库戳 ?? "—"}` : "—"}
                    {e && <div className="muted">信封：栅 {e.顺序栅} / 截 {e.拉取落库戳} / 结 {e.结案}</div>}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      <div className="panel">
        <h2>顺序栅</h2>
        {data.顺序栅.length === 0 ? (
          <p className="muted">栅空</p>
        ) : (
          <table>
            <thead><tr><th>单</th><th>舱</th><th>镜像</th><th>截止</th><th>落库戳</th></tr></thead>
            <tbody>
              {data.顺序栅.map((g) => (
                <tr key={g.单号}>
                  <td>{g.单号}</td><td>{g.舱体}</td><td>{g.镜像}</td><td>{g.截止}</td><td>{g.落库戳 ?? "—"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
    </>
  );
}
