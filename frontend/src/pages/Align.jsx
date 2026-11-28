import React, { useEffect, useState } from "react";
import { api } from "../api";
import { cellWording, evidenceWording } from "../usePanel_pull32";

export default function Align() {
  const [data, setData] = useState(null);
  const load = () => api.align().then(setData);
  useEffect(() => { load(); }, []);
  if (!data) return null;
  const env = (o) => o?.信封;
  const cell = data["拉取格"] || {};

  return (
    <>
      <div className="hero">
        <h1>对读屏</h1>
        <p>
          臂：{data.臂} · 收口臂：{data.收口臂}。就绪灯只看落库戳，启动灯只看启停单栅位；
          三联同屏可核：层进度封口 ∪ 就绪戳 ∪ 舱体新标列，缺一侧完成宣称即退回半截前。
          拉取格只数封口可核的舱体——未封口一律不计入已启动。
        </p>
      </div>
      <div className="stat-strip">
        <div className="stat"><div className="k">已封口</div><div className="v">{cell["已封口"] ?? 0}</div></div>
        <div className="stat"><div className="k">未封口</div><div className="v">{cell["未封口"] ?? 0}</div></div>
        <div className="stat"><div className="k">已启动（封口可核）</div><div className="v">{cell["已启动"] ?? 0}</div></div>
      </div>
      <div className="panel">
        <table>
          <thead>
            <tr><th>舱</th><th>运行</th><th>就绪灯</th><th>层进度</th><th>落库戳</th><th>舱体镜像列</th><th>拉取格</th><th>启动灯</th><th>双灯并挂</th><th>最近启停</th></tr>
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
                  <td>{r["层进度"] ?? "—"}</td>
                  <td>{r.落库戳 ?? "—"}</td>
                  <td>{r["舱体镜像列"] ?? "—"}</td>
                  <td>
                    <span className={`tag ${r["计入已启动"] ? "ok" : "warn"}`}>{cellWording(r["拉取格"])}</span>
                  </td>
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
        <h2>最近完成核验</h2>
        {data["最近完成核验"] ? (
          <table>
            <thead><tr><th>单</th><th>状态</th><th>落库戳</th><th>可核</th><th>缺侧</th><th>五侧</th></tr></thead>
            <tbody>
              <tr>
                <td>{data["最近完成核验"].单号}</td>
                <td>{data["最近完成核验"].状态}</td>
                <td>{data["最近完成核验"].落库戳 ?? "—"}</td>
                <td><span className={`tag ${data["最近完成核验"].可核 ? "ok" : "bad"}`}>{data["最近完成核验"].可核 ? "可核" : "缺侧"}</span></td>
                <td>{data["最近完成核验"].缺侧.join("、") || "—"}</td>
                <td className="muted">{evidenceWording(data["最近完成核验"].五侧)}</td>
              </tr>
            </tbody>
          </table>
        ) : (
          <p className="muted">暂无完成单</p>
        )}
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
