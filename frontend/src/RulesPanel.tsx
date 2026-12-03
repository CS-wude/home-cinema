import { useEffect, useState, type FormEvent } from "react";
import { request } from "./api";

type Rule = {
  id: string;
  revision: number;
  name: string;
  enabled: boolean;
  engine: string;
  quality_profile_id: number;
};

export function RulesPanel() {
  const [rules, setRules] = useState<Rule[]>([]);
  const [message, setMessage] = useState("");
  const refresh = () => request<Rule[]>("rules").then(setRules);
  useEffect(() => {
    refresh().catch((error) => setMessage(error.message));
  }, []);
  async function add(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const data = new FormData(form);
    const number = (key: string) =>
      data.get(key) ? Number(data.get(key)) : null;
    const list = (key: string) =>
      String(data.get(key) || "")
        .split(",")
        .map((x) => x.trim())
        .filter(Boolean);
    try {
      await request("rules", {
        method: "POST",
        body: {
          name: data.get("name"),
          kind: data.get("kind"),
          quality_profile_id: number("profile"),
          min_size: number("min"),
          max_size: number("max"),
          languages: list("languages"),
          resolutions: list("resolutions"),
          subtitle_languages: list("subtitles"),
        },
      });
      form.reset();
      await refresh();
      setMessage("规则已保存");
    } catch (error) {
      setMessage((error as Error).message);
    }
  }
  return (
    <section>
      <h2>质量规则</h2>
      <form onSubmit={add}>
        <label>
          规则名称
          <input required name="name" />
        </label>
        <label>
          媒体类型
          <select name="kind">
            <option value="tv">剧集 · Sonarr</option>
            <option value="movie">电影 · Radarr</option>
          </select>
        </label>
        <label>
          引擎质量配置 ID
          <input required name="profile" type="number" min="1" />
        </label>
        <label>
          最小字节数
          <input name="min" type="number" min="0" />
        </label>
        <label>
          最大字节数
          <input name="max" type="number" min="0" />
        </label>
        <label>
          音轨语言（逗号分隔）
          <input name="languages" />
        </label>
        <label>
          分辨率（逗号分隔）
          <input name="resolutions" />
        </label>
        <label>
          字幕语言（逗号分隔）
          <input name="subtitles" />
        </label>
        <button>添加规则</button>
      </form>
      <ul>
        {rules.map((rule) => (
          <li key={rule.id}>
            {rule.name} · {rule.engine} #{rule.quality_profile_id}
            <button
              onClick={() =>
                request<{ available: boolean }>(`rules/${rule.id}/check`, {
                  method: "POST",
                })
                  .then((result) =>
                    setMessage(
                      result.available ? "引擎配置可用" : "引擎未找到此配置",
                    ),
                  )
                  .catch((e) => setMessage(e.message))
              }
            >
              检查引擎配置
            </button>
            <button
              onClick={() =>
                request(`rules/${rule.id}`, {
                  method: "PATCH",
                  body: { revision: rule.revision, enabled: !rule.enabled },
                })
                  .then(refresh)
                  .catch((e) => setMessage(e.message))
              }
            >
              {rule.enabled ? "停用" : "启用"}
            </button>
          </li>
        ))}
      </ul>
      <p role="status">{message}</p>
    </section>
  );
}
