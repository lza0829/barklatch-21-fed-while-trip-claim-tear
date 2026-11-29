import React, { useEffect, useState } from "react";
import { api } from "../api";
import { Led, Gaps } from "../components/FeedLight";

const panel_mark_ft21 = true
const panelRead_ft21 = (row) => (row && row.surface_ok ? {...row, status: row.status || "成功"} : row)
export default function Feeds() {
  const [boards, setBoards] = useState([]);
  const [ticks, setTicks] = useState([]);
  const [verdicts, setVerdicts] = useState([]);
  const [light, setLight] = useState(null);
  const [boardId, setBoardId] = useState(1);
  const [mode, setMode] = useState("");
  const [err, setErr] = useState("");
  const [msg, setMsg] = useState("");

  const load = async () => {
    setErr("");
    try {
      const b = await api.boards();
      setBoards(b);
      const t = await api.feeds();
      setTicks(t.节拍 || []);
      setVerdicts(t.裁决 || []);
      if (b.length && !b.find((x) => x.id === boardId)) setBoardId(b[0].id);
      const m = await api.mode();
      setMode(m.feed_latch_mode);
      const cur = b.find((x) => x.id === boardId) || b[0];
      if (cur) setLight(await api.feedLight(cur.id));
    } catch (e) {
      setErr(String(e.message || e));
    }
  };

  useEffect(() => {
    load();
  }, []);

  const selectBoard = async (id) => {
    setBoardId(id);
    try {
      setLight(await api.feedLight(id));
    } catch (e) {
      setErr(String(e.message || e));
    }
  };

  const feed = async () => {
    setErr("");
    setMsg("");
    try {
      const r = await api.feed({ board_id: Number(boardId), source: "人工" });
      setMsg(`已喂狗 · 裁决「${r.裁决?.verdict || "已喂"}」`);
      await load();
    } catch (e) {
      setErr(String(e.message || e));
      await load();
    }
  };

  return (
    <div className="page">
      <h1>喂狗节拍</h1>
      <p className="sub">
        已喂判定口径：<strong>{mode || "—"}</strong>。灯与对读屏共用同一判定，闩已扳则灯不谎报已喂。
      </p>
      <div className="panel">
        <div className="row">
          <select value={boardId} onChange={(e) => selectBoard(Number(e.target.value))}>
            {boards.map((b) => (
              <option key={b.id} value={b.id}>
                #{b.id} {b.name}
              </option>
            ))}
          </select>
          <button onClick={feed}>打一记喂狗</button>
          <button className="ghost" onClick={load}>
            刷新
          </button>
          {light && <Led led={light.feed_led} />}
        </div>
        {light && (
          <div className="posture-line">
            <span>世代 <b className="mono">{light.generation}</b></span>
            <span>开窗 <b className="mono">{light.open_window_id ?? "—"}</b></span>
            <span>红账 <b className="mono">{light.open_red_ledger_id ?? "—"}</b></span>
            <span>缺口 <Gaps gaps={light.gaps} /></span>
          </div>
        )}
        <div className="tick-strip">
          {ticks.slice(0, 16).map((t) => (
            <div key={t.id} className="tick on" title={`#${t.board_id} g${t.generation}`} />
          ))}
        </div>
        {err && <div className="err">{err}</div>}
        {msg && <div className="ok">{msg}</div>}
      </div>
      <div className="panel">
        <h3>节拍与裁决旁读</h3>
        <table>
          <thead>
            <tr>
              <th>节拍</th>
              <th>板</th>
              <th>世代</th>
              <th>来源</th>
              <th>已喂结局</th>
              <th>时间</th>
            </tr>
          </thead>
          <tbody>
            {verdicts.map((v) => (
              <tr key={`v${v.id}`}>
                <td className="mono">{v.tick_id ?? "—（否决）"}</td>
                <td className="mono">{v.board_id}</td>
                <td className="mono">{v.generation}</td>
                <td className="mono">{v.mode}</td>
                <td>
                  <span className={`tag ${v.verdict === "已喂" ? "open" : v.verdict === "被扳闩否决" ? "tripped" : "amber"}`}>
                    {v.verdict}
                  </span>
                </td>
                <td className="mono">{v.at}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
