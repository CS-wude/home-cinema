import { useEffect, useState, type FormEvent } from "react";
import { request } from "../../api";
import { Sessions, type Principal } from "../account/Account";

type Member = Omit<Principal, "user_id"> & {
  id: string;
  username: string;
  active: boolean;
};
const roles = [
  ["member", "成员"],
  ["child", "儿童"],
  ["admin", "管理员"],
];

function RoleOptions() {
  return (
    <>
      {roles.map(([value, label]) => (
        <option key={value} value={value}>
          {label}
        </option>
      ))}
    </>
  );
}

export function Members({
  actor,
  onSignOut,
}: {
  actor: Principal;
  onSignOut: () => void;
}) {
  const [rows, setRows] = useState<Member[]>([]);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [selected, setSelected] = useState<Member | null>(null);
  const [sessions, setSessions] = useState<string | undefined>();
  const [message, setMessage] = useState("");
  useEffect(() => {
    const controller = new AbortController();
    request<Member[]>("members", { signal: controller.signal })
      .then(setRows)
      .catch((failure) => {
        if (!controller.signal.aborted) setError(failure.message);
      });
    return () => controller.abort();
  }, []);

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const data = new FormData(form);
    const policy = {
      role: data.get("role"),
      jellyfin_user_id: String(data.get("jellyfin")).trim() || null,
    };
    setBusy(true);
    setError("");
    setMessage("");
    try {
      if (!selected) {
        await request("members", {
          method: "POST",
          body: {
            ...policy,
            username: data.get("username"),
            password: data.get("password"),
          },
        });
        form.reset();
      } else {
        const updated = await request<Member>("members/" + selected.id, {
          method: "PATCH",
          body: {
            ...policy,
            active: data.get("active") === "on",
            timezone: String(data.get("timezone")).trim(),
            max_rating: Number(data.get("rating")),
            policy_revision: selected.policy_revision,
          },
        });
        if (
          updated.id === actor.user_id &&
          updated.policy_revision !== actor.policy_revision
        ) {
          onSignOut();
          return;
        }
        setSelected(null);
      }
      setRows(await request<Member[]>("members"));
      setMessage("成员已保存");
    } catch (failure) {
      setError((failure as Error).message);
    } finally {
      setBusy(false);
    }
  }
  return (
    <>
      <h1>家庭成员</h1>
      {error && (
        <p role="alert" className="error">
          {error}
        </p>
      )}
      {message && <p role="status">{message}</p>}
      {rows.map((member) => (
        <div className="row" key={member.id}>
          <span>
            {member.username}
            <small>
              {roles.find(([role]) => role === member.role)?.[1]} ·{" "}
              {member.active ? "启用" : "停用"}
            </small>
          </span>
          <div className="actions">
            <button disabled={busy} onClick={() => setSelected(member)}>
              编辑
            </button>
            <button disabled={busy} onClick={() => setSessions(member.id)}>
              设备会话
            </button>
          </div>
        </div>
      ))}
      {sessions && (
        <div>
          <button onClick={() => setSessions(undefined)}>收起设备会话</button>
          <Sessions key={sessions} userId={sessions} onSignOut={onSignOut} />
        </div>
      )}
      <section className="setup">
        <h2>{selected ? "编辑 " + selected.username : "添加成员"}</h2>
        <form key={selected?.id ?? "new"} onSubmit={save}>
          {!selected && (
            <>
              <label>
                账号
                <input
                  name="username"
                  required
                  maxLength={64}
                  autoComplete="off"
                />
              </label>
              <label>
                初始密码
                <input
                  name="password"
                  type="password"
                  required
                  minLength={12}
                  maxLength={1024}
                  autoComplete="new-password"
                />
              </label>
            </>
          )}
          <label>
            角色
            <select name="role" defaultValue={selected?.role ?? "member"}>
              <RoleOptions />
            </select>
          </label>
          <label>
            Jellyfin 用户 ID
            <input
              name="jellyfin"
              defaultValue={selected?.jellyfin_user_id ?? ""}
              maxLength={200}
            />
          </label>
          {selected && (
            <>
              <label>
                账号启用
                <input
                  name="active"
                  type="checkbox"
                  defaultChecked={selected.active}
                />
              </label>
              <label>
                最高年龄分级
                <input
                  name="rating"
                  type="number"
                  min={0}
                  max={21}
                  required
                  defaultValue={selected.max_rating}
                />
              </label>
              <label>
                时区
                <input
                  name="timezone"
                  required
                  maxLength={128}
                  defaultValue={selected.timezone}
                />
              </label>
            </>
          )}
          <button disabled={busy}>{selected ? "保存策略" : "添加成员"}</button>
          {selected && (
            <button
              type="button"
              disabled={busy}
              onClick={() => setSelected(null)}
            >
              取消
            </button>
          )}
        </form>
      </section>
    </>
  );
}
