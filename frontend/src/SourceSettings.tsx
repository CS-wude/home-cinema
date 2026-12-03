import { useEffect, useState } from "react";
import { request } from "./api";
type Source = {
  id: string;
  name: string;
  type: string;
  revision: number;
  enabled: boolean;
  allowed_roles: string[];
};
export function SourceSettings() {
  const [items, setItems] = useState<Source[]>([]),
    [error, setError] = useState(""),
    [busy, setBusy] = useState(false),
    [revision, setRevision] = useState(0);
  const [name, setName] = useState(""),
    [type, setType] = useState("torznab"),
    [url, setUrl] = useState(""),
    [secret, setSecret] = useState(""),
    [username, setUsername] = useState("");
  const [edit, setEdit] = useState<Source | null>(null),
    [roles, setRoles] = useState(["admin", "member"]),
    [title, setTitle] = useState(""),
    [link, setLink] = useState(""),
    [protocol, setProtocol] = useState("torrent");
  function open(source: Source | null) {
    setEdit(source);
    setName(source?.name ?? "");
    setType(source?.type ?? "torznab");
    setRoles(source?.allowed_roles ?? ["admin", "member"]);
    setUsername("");
    setSecret("");
    setUrl("");
    setLink("");
    setTitle("");
    setProtocol("torrent");
  }
  useEffect(() => {
    const c = new AbortController();
    request<Source[]>("sources", { signal: c.signal })
      .then(setItems)
      .catch((e) => {
        if (!c.signal.aborted) setError(e.message);
      });
    return () => c.abort();
  }, [revision]);
  async function add(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError("");
    try {
      const config = {
        ...(url ? { [type === "local" ? "root" : "url"]: url } : {}),
        ...(username && type === "webdav" ? { username } : {}),
        ...(secret
          ? { [type === "webdav" ? "password" : "api_key"]: secret }
          : {}),
        ...(type === "manual" && link
          ? { links: [{ title, url: link, protocol }] }
          : {}),
      };
      await request(edit ? `sources/${edit.id}` : "sources", {
        method: edit ? "PATCH" : "POST",
        body: {
          name,
          allowed_roles: roles,
          config,
          ...(edit ? { revision: edit.revision } : { type }),
        },
      });
      open(null);
      setRevision((x) => x + 1);
    } catch (e) {
      setError(e instanceof Error ? e.message : "保存失败");
    } finally {
      setBusy(false);
    }
  }
  async function toggle(source: Source) {
    setBusy(true);
    setError("");
    try {
      await request(`sources/${source.id}`, {
        method: "PATCH",
        body: { revision: source.revision, enabled: !source.enabled },
      });
      setRevision((x) => x + 1);
    } catch (e) {
      setError(e instanceof Error ? e.message : "保存失败");
    } finally {
      setBusy(false);
    }
  }
  return (
    <section className="setup">
      <h2>资源来源</h2>
      <p>
        来源凭据加密保存在服务端。仅配置你有权访问的来源；配置不会自动同步到专业引擎。
      </p>
      {error && (
        <p role="alert" className="error">
          {error}
        </p>
      )}
      {items.map((source) => (
        <div className="row" key={source.id}>
          <div>
            <b>{source.name}</b>
            <small>
              {source.type} · {source.enabled ? "已启用" : "已停用"}
            </small>
          </div>
          <button disabled={busy} onClick={() => open(source)}>
            编辑 {source.name}
          </button>
          <button disabled={busy} onClick={() => void toggle(source)}>
            {source.enabled ? "停用" : "启用"}
          </button>
        </div>
      ))}
      <form onSubmit={(e) => void add(e)}>
        <fieldset disabled={busy}>
          <label>
            来源名称
            <input
              required
              maxLength={100}
              value={name}
              onChange={(e) => setName(e.target.value)}
            />
          </label>
          <label>
            类型
            <select
              disabled={!!edit}
              value={type}
              onChange={(e) => {
                setType(e.target.value);
                setSecret("");
              }}
            >
              {[
                "torznab",
                "newznab",
                "jackett",
                "prowlarr",
                "webdav",
                "local",
                "manual",
              ].map((x) => (
                <option key={x}>{x}</option>
              ))}
            </select>
          </label>
          <label>
            {type === "local" ? "服务器上的绝对目录" : "来源接口地址"}
            <input
              required={!edit && type !== "manual"}
              value={url}
              onChange={(e) => setUrl(e.target.value)}
              placeholder={
                edit
                  ? "留空保留原设置"
                  : type === "local"
                    ? "/data/media"
                    : "https://source.example/api"
              }
            />
          </label>
          {type === "webdav" && (
            <label>
              用户名
              <input
                value={username}
                onChange={(e) => setUsername(e.target.value)}
                autoComplete="off"
              />
            </label>
          )}
          {type === "manual" && (
            <>
              <label>
                资源标题
                <input
                  required={!edit || !!link}
                  value={title}
                  onChange={(e) => setTitle(e.target.value)}
                />
              </label>
              <label>
                资源链接（保存时替换链接列表）
                <input
                  required={!edit || !!title}
                  value={link}
                  onChange={(e) => setLink(e.target.value)}
                />
              </label>
              <label>
                协议
                <select
                  value={protocol}
                  onChange={(e) => setProtocol(e.target.value)}
                >
                  {["torrent", "http", "usenet"].map((p) => (
                    <option key={p}>{p}</option>
                  ))}
                </select>
              </label>
            </>
          )}
          {["member", "admin"].map((role) => (
            <label key={role}>
              <input
                type="checkbox"
                checked={roles.includes(role)}
                onChange={(e) =>
                  setRoles(
                    e.target.checked
                      ? [...roles, role]
                      : roles.filter((r) => r !== role),
                  )
                }
              />
              {role === "admin" ? "管理员可用" : "成员可用"}
            </label>
          ))}
          {type !== "manual" && type !== "local" && (
            <label>
              {type === "webdav" ? "密码" : "API Key（公开来源可留空）"}
              <input
                type="password"
                value={secret}
                onChange={(e) => setSecret(e.target.value)}
                autoComplete="new-password"
              />
            </label>
          )}
          <button className="primary" disabled={busy}>
            {busy ? "保存中…" : edit ? "保存修改" : "添加来源"}
          </button>
          {edit && (
            <button type="button" onClick={() => open(null)}>
              取消编辑
            </button>
          )}
        </fieldset>
      </form>
    </section>
  );
}
