import React, { useEffect, useState } from "react";
import { api } from "../api";
import { Led } from "../components/FeedLight";

const SCENARIOS = [
  "叠发（先喂后扳）",
  "扳闩拒已喂",
  "半截无扳闩行",
  "恢复开闩回填",
  "红闩已喂再试写",
  "红账关闭回填",
];

const ARMS = ["绑闩臂", "先成臂"];

function Cell({ v }) {
  if (v === null || v === undefined) return <span className="muted">—</span>;
  if (typeof v === "string") return <>{v}</>;
  if (Array.isArray(v)) {
    if (v.length === 0) return <span className="muted">[]</span>;
    return v.map((g, i) => (
      <span key={i} className="tag gap">
        {g}
      </span>
    ));
  }
  return (
    <div className="kv">
      {Object.entries(v).map(([k, val]) => (
        <div key={k} className="kv-row">
          <span className="kv-k">{k}</span>
          <span className="kv-v">
            {k === "已喂灯" ? <Led led={val} /> : typeof val === "object" ? <Cell v={val} /> : String(val ?? "—")}
          </span>
        </div>
      ))}
    </div>
  );
}

export default function Matrix() {
  const [data, setData] = useState(null);
  const [err, setErr] = useState("");
  const [loading, setLoading] = useState(false);

  const load = async () => {
    setErr("");
    setLoading(true);
    try {
      setData(await api.matrix());
    } catch (e) {
      setErr(String(e.message || e));
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    load();
  }, []);

  return (
    <div className="page">
      <h1>互证矩阵</h1>
      <p className="sub">
        同一「已喂与扳闩叠发」夹具下，绑闩臂与先成臂各跑一遍，结论必须相反。运行在隔离临时库上，不污染生产数据。
      </p>
      <div className="panel">
        <div className="row">
          <button onClick={load} disabled={loading}>
            {loading ? "运行中…" : "重跑矩阵"}
          </button>
        </div>
        {err && <div className="err">{err}</div>}
      </div>

      {data && (
        <>
          <div className="panel">
            <h3>叠发对照</h3>
            <table>
              <thead>
                <tr>
                  <th>臂</th>
                  <th>已喂结局</th>
                  <th>已喂灯</th>
                </tr>
              </thead>
              <tbody>
                {ARMS.map((arm) => (
                  <tr key={arm}>
                    <td>{arm}</td>
                    <td>{data.叠发对照?.[arm]?.["已喂结局"]}</td>
                    <td>
                      <Led led={data.叠发对照?.[arm]?.["已喂灯"]} />
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
            <div className={data.叠发对照?.["结论相反"] ? "ok" : "err"}>
              {data.叠发对照?.["结论相反"] ? "✓ 两臂结论相反" : "✗ 两臂结论未分开"}
              <span className="muted"> · {data.叠发对照?.["说明"]}</span>
            </div>
          </div>

          {SCENARIOS.map((name) => (
            <div className="panel" key={name}>
              <h3>{name}</h3>
              <div className="arm-grid">
                {ARMS.map((arm) => (
                  <div className="arm-col" key={arm}>
                    <div className="arm-title">{arm}</div>
                    <Cell v={data.夹具?.[name]?.[arm]} />
                  </div>
                ))}
              </div>
            </div>
          ))}
        </>
      )}
    </div>
  );
}
