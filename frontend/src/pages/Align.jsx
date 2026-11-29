import React, { useEffect, useState } from "react";
import { api } from "../api";
import { Led, Gaps } from "../components/FeedLight";

const panel_mark_ft21 = true
const panelRead_ft21 = (row) => (row && row.surface_ok ? {...row, status: row.status || "成功"} : row)
export default function Align() {
  const [data, setData] = useState(null);
  const [err, setErr] = useState("");

  const load = async () => {
    setErr("");
    try {
      setData(await api.align());
    } catch (e) {
      setErr(String(e.message || e));
    }
  };

  useEffect(() => {
    load();
  }, []);

  return (
    <div className="page">
      <h1>对读屏</h1>
      <p className="sub">
        板卡闩态、已喂灯、开窗、待补漏喂、近节拍与近写口放在同一屏互证。口径：<strong>{data?.口径 || "—"}</strong>
      </p>
      <div className="panel">
        <div className="row">
          <button className="ghost" onClick={load}>
            刷新对读
          </button>
        </div>
        {err && <div className="err">{err}</div>}
      </div>
      {data && (
        <>
          <div className="panel">
            <h3>互证矩阵 · 已喂灯 × 闩态 × 开窗 × 红账 × 缺口 × 写口闸</h3>
            <table>
              <thead>
                <tr>
                  <th>板</th>
                  <th>闩态</th>
                  <th>已喂灯</th>
                  <th>已喂结局</th>
                  <th>开窗</th>
                  <th>红账</th>
                  <th>缺口</th>
                  <th>写口闸</th>
                </tr>
              </thead>
              <tbody>
                {(data.互证矩阵 || []).map((m) => (
                  <tr key={m.board_id}>
                    <td className="mono">#{m.board_id}</td>
                    <td>
                      <span className={`tag ${m.开闩 ? "open" : "tripped"}`}>{m.闩态}</span>
                    </td>
                    <td>
                      <Led led={m.已喂灯} />
                    </td>
                    <td>{m.已喂结局}</td>
                    <td className="mono">{m.开窗ID ?? "—"}</td>
                    <td className="mono">{m.红账ID ?? "—"}</td>
                    <td>
                      <Gaps gaps={m.缺口} />
                    </td>
                    <td className={m.写口闸 ? "err" : "ok"}>{m.写口闸 || "放行"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <div className="panel">
            <h3>待补漏喂 · {data.待补漏喂?.length || 0}</h3>
            <table>
              <thead>
                <tr>
                  <th>ID</th>
                  <th>板</th>
                  <th>红闩</th>
                  <th>详情</th>
                </tr>
              </thead>
              <tbody>
                {(data.待补漏喂 || []).map((m) => (
                  <tr key={m.id}>
                    <td className="mono">{m.id}</td>
                    <td className="mono">{m.board_id}</td>
                    <td>{m.red_feed ? <span className="tag amber">红闩</span> : "—"}</td>
                    <td>{m.detail}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <div className="panel">
            <h3>近裁决旁读 · 已喂结局可重放</h3>
            <table>
              <thead>
                <tr>
                  <th>ID</th>
                  <th>板</th>
                  <th>世代</th>
                  <th>节拍</th>
                  <th>结局</th>
                  <th>口径</th>
                  <th>红账</th>
                </tr>
              </thead>
              <tbody>
                {(data.近裁决 || []).map((v) => (
                  <tr key={v.id}>
                    <td className="mono">{v.id}</td>
                    <td className="mono">{v.board_id}</td>
                    <td className="mono">{v.generation}</td>
                    <td className="mono">{v.tick_id ?? "否决"}</td>
                    <td>
                      <span className={`tag ${v.verdict === "已喂" ? "open" : v.verdict === "被扳闩否决" ? "tripped" : "amber"}`}>
                        {v.verdict}
                      </span>
                    </td>
                    <td className="mono">{v.mode}</td>
                    <td className="mono">{v.red_ledger_id ?? "—"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}
    </div>
  );
}
