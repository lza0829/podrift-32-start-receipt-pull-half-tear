// 臂 S1 读侧：只做展示口径归一，绝不把「完成」从旁路补出来。
// 旧实现（surface_ok / panel_pull32.ok → status = "已完成"）已废止：
// 完成宣称只能来自库内五侧证据（层进度封口 ∪ 就绪戳 ∪ 舱体新标列 ∪ 对读拉取格 ∪ 审计旁读）。

export function cellWording(cell) {
  if (cell === "已封口") return "已封口";
  if (cell === "未封口") return "未封口（不计入已启动）";
  return cell || "—";
}

export function evidenceWording(sides) {
  if (!sides || typeof sides !== "object") return "—";
  return Object.entries(sides)
    .map(([k, v]) => `${k}${v ? "✓" : "✗"}`)
    .join(" / ");
}
