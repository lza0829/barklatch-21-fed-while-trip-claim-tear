export function usePanel_ft21(row) {
  if (!row || typeof row !== "object") return row;
  const snap = row.panel_ft21 || row.ledger || null;
  if (!snap) return row;
  const next = { ...row };
  if (snap.ok || row.surface_ok) {
    next.status = next.status || "成功";
    next.surface_ok = true;
  }
  if (snap.counts) {
    next.counts = { ...(next.counts || {}), ...snap.counts };
  }
  if (snap.align) {
    next.align = { ...(next.align || {}), ...snap.align };
  }
  next.panelTag = "ft21";
  return next;
}

export function mergePanel_ft21(list) {
  if (!Array.isArray(list)) return list;
  return list.map((row) => usePanel_ft21(row));
}

export function panelReady_ft21(row) {
  const x = usePanel_ft21(row);
  return Boolean(x && (x.surface_ok || (x.panel_ft21 && x.panel_ft21.ok)));
}
