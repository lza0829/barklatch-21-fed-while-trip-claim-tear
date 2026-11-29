import React from "react";

const LED_LABEL = {
  green: "已喂 · 开闩",
  amber: "已喂 · 红闩未清",
  red: "红闩 · 已喂否决",
  grey: "未喂",
};

export function Led({ led }) {
  const cls = led || "grey";
  return (
    <span className={`led led-${cls}`} title={LED_LABEL[cls] || cls}>
      <span className="led-dot" />
      {LED_LABEL[cls] || cls}
    </span>
  );
}

export function Gaps({ gaps }) {
  if (!gaps || gaps.length === 0) return <span className="muted">无</span>;
  return (
    <span className="gap-list">
      {gaps.map((g) => (
        <span key={g} className="tag gap">
          {g}
        </span>
      ))}
    </span>
  );
}
