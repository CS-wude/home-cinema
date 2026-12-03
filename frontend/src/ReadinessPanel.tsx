import { useEffect, useState } from "react";
import { api } from "./api";
type Readiness = {
  engines: {
    id: string;
    label: string;
    checks: { label: string; ready: boolean }[];
    error: string | null;
  }[];
  play_url_configured: boolean;
  note: string;
};
export function ReadinessPanel({ token }: { token: string }) {
  const [result, setResult] = useState<Readiness | null>(null),
    [error, setError] = useState(""),
    [revision, setRevision] = useState(0);
  useEffect(() => {
    const c = new AbortController();
    api<Readiness>(token, "readiness", undefined, c.signal)
      .then((v) => {
        setResult(v);
        setError("");
      })
      .catch((e) => {
        if (!c.signal.aborted) setError(e.message);
      });
    return () => c.abort();
  }, [token, revision]);
  return (
    <section className="setup">
      <div className="section-title">
        <h2>链路配置检查</h2>
        <button onClick={() => setRevision((x) => x + 1)}>重新检查</button>
      </div>
      {error && <p role="alert">{error}</p>}
      {!result && !error && <p>正在检查配置…</p>}
      {result && (
        <>
          {result.engines.map((engine) => (
            <div key={engine.id}>
              <h3>{engine.label}</h3>
              {engine.error ? (
                <p>{engine.error}</p>
              ) : (
                engine.checks.map((check) => (
                  <p key={check.label}>
                    {check.ready ? "✓" : "○"} {check.label} ·{" "}
                    {check.ready ? "已配置" : "待配置"}
                  </p>
                ))
              )}
            </div>
          ))}
          <p>{result.play_url_configured ? "✓" : "○"} 播放访问地址</p>
          <small>{result.note}</small>
        </>
      )}
    </section>
  );
}
