const j = async (url, opt) => {
  const r = await fetch(url, {
    headers: { "Content-Type": "application/json" },
    ...opt,
  });
  return r.json();
};

export const api = {
  health: () => j("/api/健康"),
  images: () => j("/api/镜像"),
  advancePull: (id) => j(`/api/镜像/${id}/推进拉取`, { method: "POST" }),
  reconcileReady: (id) => j(`/api/镜像/${id}/就绪对账`, { method: "POST" }),
  gateTimeout: () => j("/api/镜像/顺序栅超时", { method: "POST" }),
  rollbackOrder: (id) => j(`/api/启停单/${id}/回滚`, { method: "POST" }),
  pods: () => j("/api/舱体"),
  orders: () => j("/api/启停单"),
  createOrder: (body) => j("/api/启停单", { method: "POST", body: JSON.stringify(body) }),
  reconcileCompletions: () => j("/api/审计/收口", { method: "POST" }),
  auditEvidence: () => j("/api/审计/核验"),
  auditGaps: () => j("/api/审计/缺口"),
  probes: () => j("/api/探针"),
  setProbe: (podId, body) => j(`/api/探针/${podId}`, { method: "POST", body: JSON.stringify(body) }),
  quota: () => j("/api/配额"),
  policy: () => j("/api/重启策"),
  setPolicy: (body) => j("/api/重启策", { method: "POST", body: JSON.stringify(body) }),
  align: () => j("/api/对读"),
  settings: () => j("/api/舱规"),
  events: () => j("/api/事件"),
};
