import React, { useEffect, useState } from "react";
import { api } from "../api";
import { Led, Gaps } from "../components/FeedLight";

export default function Miss() {
  const [rows, setRows] = useState([]);
  const [light, setLight] = useState(null);
  const [err, setErr] = useState("");
  const [msg, setMsg] = useState("");

  const load = async () => {
    setErr("");
    try {
      setRows(await api.miss());
    } catch (e) {
      setErr(String(e.message || e));
    }
  };

  useEffect(() => {
    load();
  }, []);

  const close = async (id, boardId) => {
    setErr("");
    setMsg("");
    try {
      const r = await api.closeMiss({ ledger_id: id, note: "已补" });
      setMsg(`台账#${id} 已关闭`);
      if (r.已喂灯) setLight({ ...r.已喂灯, boardId });
      await load();
    } catch (e) {
      setErr(String(e.message || e));
    }
  };

  return (
    <div className="page">
      <h1>漏喂台账</h1>
      <p className="sub">扳闩可自动挂待补缺口。红闩标记的台账须与对读屏红账投影对齐，关闭前写口须能看见红闩。</p>
      <div className="panel">
        <div className="row">
          <button className="ghost" onClick={load}>
            刷新
          </button>
          {light && <Led led={light.feed_led} />}
        </div>
        {light && (
          <div className="posture-line">
            <span>板 <b className="mono">#{light.boardId}</b></span>
            <span>红账 <b className="mono">{light.open_red_ledger_id ?? "—"}</b></span>
            <span>缺口 <Gaps gaps={light.gaps} /></span>
          </div>
        )}
        {err && <div className="err">{err}</div>}
        {msg && <div className="ok">{msg}</div>}
        <table>
          <thead>
            <tr>
              <th>ID</th>
              <th>板</th>
              <th>状态</th>
              <th>红闩</th>
              <th>详情</th>
              <th>开立</th>
              <th>关闭</th>
              <th></th>
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => (
              <tr key={r.id}>
                <td className="mono">{r.id}</td>
                <td className="mono">{r.board_id}</td>
                <td>
                  <span className={`tag ${r.status === "待补" ? "tripped" : "open"}`}>{r.status}</span>
                </td>
                <td>{r.red_feed ? <span className="tag amber">红闩</span> : <span className="muted">—</span>}</td>
                <td>{r.detail}</td>
                <td className="mono">{r.opened_at}</td>
                <td className="mono">{r.closed_at || "-"}</td>
                <td>
                  {r.status === "待补" && (
                    <button className="ghost" onClick={() => close(r.id, r.board_id)}>
                      关闭
                    </button>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
