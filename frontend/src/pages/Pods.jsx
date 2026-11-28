import React, { useEffect, useState } from "react";
import { api } from "../api";

export default function Pods() {
  const [rows, setRows] = useState([]);
  useEffect(() => { api.pods().then(setRows); }, []);
  return (
    <>
      <div className="hero">
        <h1>舱体</h1>
        <p>
          主舱登记、旁挂 sidecar、运行态与探针旁读。镜像列只按封口证据显示：
          层进度未封口或就绪戳灰时，不得把新标刷成已生效。
        </p>
      </div>
      <div className="panel">
        <table>
          <thead>
            <tr><th>舱</th><th>镜像列</th><th>层进度</th><th>拉取格</th><th>运行</th><th>sidecar</th><th>配额</th><th>探针</th></tr>
          </thead>
          <tbody>
            {rows.map((r) => (
              <tr key={r.id}>
                <td>{r.name}</td>
                <td><span className={`tag ${r.封口 ? "ok" : "warn"}`}>{r["镜像列"]}</span></td>
                <td>{r["层进度"]}</td>
                <td>{r["拉取格"]}{r["计入已启动"] ? " · 计入已启动" : " · 不计入"}</td>
                <td><span className={`tag ${r.run_state === "运行中" ? "ok" : "warn"}`}>{r.run_state}</span></td>
                <td>{r.sidecar || "—"}</td>
                <td>{r.cpu_quota}c / {r.mem_quota_mb}MB</td>
                <td><span className={`tag ${r.probe_color === "绿" ? "ok" : "bad"}`}>{r.probe_color} · {r.fail_streak}</span></td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </>
  );
}
