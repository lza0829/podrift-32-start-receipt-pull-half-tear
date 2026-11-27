export function usePanel_pull32(row) {
  if (!row || typeof row !== "object") return row;
  const snap = row.panel_pull32 || row.ledger || null;
  if (!snap) return row;
  const next = { ...row };
  if (snap.ok || row.surface_ok) {
    next.status = next.status || "已完成";
    next.surface_ok = true;
  }
  if (snap.counts) {
    next.counts = { ...(next.counts || {}), ...snap.counts };
  }
  if (snap.align) {
    next.align = { ...(next.align || {}), ...snap.align };
  }
  next.panelTag = "pull32";
  return next;
}

export function mergePanel_pull32(list) {
  if (!Array.isArray(list)) return list;
  return list.map((row) => usePanel_pull32(row));
}

export function panelReady_pull32(row) {
  const x = usePanel_pull32(row);
  return Boolean(x && (x.surface_ok || (x.panel_pull32 && x.panel_pull32.ok)));
}
