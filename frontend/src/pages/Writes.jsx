import React, { useEffect, useState } from "react";
import { api } from "../api";

export default function Writes() {
  const [boards, setBoards] = useState([]);
  const [rows, setRows] = useState([]);
  const [light, setLight] = useState(null);
  const [boardId, setBoardId] = useState(1);
  const [payload, setPayload] = useState("cfg=1");
  const [err, setErr] = useState("");
  const [msg, setMsg] = useState("");

  const load = async () => {
    setErr("");
    try {
      const b = await api.boards();
      setBoards(b);
      setRows(await api.writes());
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

  const tryWrite = async () => {
    setErr("");
    setMsg("");
    try {
      await api.tryWrite({ board_id: Number(boardId), payload });
      setMsg("写成");
      await load();
    } catch (e) {
      setErr(String(e.message || e));
      await load();
    }
  };

  return (
    <div className="page">
      <h1>业务写口</h1>
      <p className="sub">试探板侧业务写。复位窗禁写、红账未关或已扳闩时应拒写并留痕。</p>
      <div className="panel">
        <div className="row">
          <select value={boardId} onChange={(e) => selectBoard(Number(e.target.value))}>
            {boards.map((b) => (
              <option key={b.id} value={b.id}>
                #{b.id} {b.name}
              </option>
            ))}
          </select>
          <input value={payload} onChange={(e) => setPayload(e.target.value)} style={{ minWidth: 180 }} />
          <button onClick={tryWrite}>试写</button>
          <button className="ghost" onClick={load}>
            刷新
          </button>
        </div>
        {light && (
          <div className="posture-line">
            <span>闩态 <b className="mono">{light.latch_state}</b></span>
            <span>开窗 <b className="mono">{light.open_window_id ?? "—"}</b></span>
            <span>红账 <b className="mono">{light.open_red_ledger_id ?? "—"}</b></span>
            <span>写口闸 <b className={light.latch_open && !light.open_window_id && !light.open_red_ledger_id ? "ok" : "err"}>
              {light.latch_open && !light.open_window_id && !light.open_red_ledger_id ? "放行" : "拦截"}
            </b></span>
          </div>
        )}
        {err && <div className="err">{err}</div>}
        {msg && <div className="ok">{msg}</div>}
      </div>
      <div className="panel">
        <table>
          <thead>
            <tr>
              <th>ID</th>
              <th>板</th>
              <th>载荷</th>
              <th>结果</th>
              <th>备注</th>
              <th>时间</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => (
              <tr key={r.id}>
                <td className="mono">{r.id}</td>
                <td className="mono">{r.board_id}</td>
                <td className="mono">{r.payload}</td>
                <td>{r.result}</td>
                <td>{r.note}</td>
                <td className="mono">{r.at}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
