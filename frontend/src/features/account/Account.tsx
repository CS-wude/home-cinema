import { useEffect, useState, type FormEvent } from "react";
import { request, setCsrfToken } from "../../api";

export type Principal = {
  user_id: string;
  role: "admin" | "member" | "child";
  policy_revision: number;
  timezone: string;
  jellyfin_user_id: string | null;
  max_rating: number;
};

type Session = {
  id: string;
  device_id: string;
  current: boolean;
  revoked: boolean;
  mode: "web" | "device";
  expires_at: number;
  refresh_expires_at: number | null;
};

export function SignIn({
  initialized,
  onInitialized,
  onSignIn,
}: {
  initialized: boolean;
  onInitialized: () => void;
  onSignIn: (actor: Principal) => void;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const fields = new FormData(form);
    const credentials = {
      username: fields.get("username"),
      password: fields.get("password"),
    };
    setBusy(true);
    setError("");
    try {
      if (!initialized) {
        await request("auth/bootstrap", {
          method: "POST",
          body: credentials,
          token: String(fields.get("bootstrap")),
        });
        form.reset();
        onInitialized();
        return;
      }
      const session = await request<{ csrf_token: string }>("auth/login", {
        method: "POST",
        body: { ...credentials, device_id: "Web 浏览器", mode: "web" },
      });
      setCsrfToken(session.csrf_token);
      onSignIn(await request<Principal>("auth/me"));
    } catch (failure) {
      setError((failure as Error).message);
    } finally {
      setBusy(false);
    }
  }
  return (
    <section className="login">
      <h1>{initialized ? "登录家庭影院" : "创建首位管理员"}</h1>
      <form onSubmit={submit} key={String(initialized)}>
        {!initialized && (
          <label>
            初始化口令
            <input
              name="bootstrap"
              type="password"
              required
              minLength={24}
              autoComplete="off"
            />
          </label>
        )}
        <label>
          账号
          <input
            name="username"
            required
            maxLength={64}
            autoComplete="username"
          />
        </label>
        <label>
          密码
          <input
            name="password"
            type="password"
            required
            minLength={initialized ? 1 : 12}
            maxLength={1024}
            autoComplete={initialized ? "current-password" : "new-password"}
          />
        </label>
        <button className="primary" disabled={busy}>
          {initialized ? "登录" : "创建管理员"}
        </button>
      </form>
      {error && (
        <p role="alert" className="error">
          {error}
        </p>
      )}
    </section>
  );
}

export function Sessions({
  userId,
  onSignOut,
}: {
  userId?: string;
  onSignOut: () => void;
}) {
  const [sessions, setSessions] = useState<Session[] | null>(null);
  const [error, setError] = useState("");
  const [pending, setPending] = useState("");
  const path =
    "auth/sessions" + (userId ? "?" + new URLSearchParams({ userId }) : "");
  useEffect(() => {
    const controller = new AbortController();
    setSessions(null);
    setError("");
    request<Session[]>(path, { signal: controller.signal })
      .then(setSessions)
      .catch((failure) => {
        if (!controller.signal.aborted) setError(failure.message);
      });
    return () => controller.abort();
  }, [path]);

  async function revoke(session: Session) {
    setPending(session.id);
    setError("");
    try {
      await request("auth/sessions/" + session.id, { method: "DELETE" });
      if (session.current) onSignOut();
      else
        setSessions(
          (rows) =>
            rows?.map((row) =>
              row.id === session.id ? { ...row, revoked: true } : row,
            ) ?? [],
        );
    } catch (failure) {
      setError((failure as Error).message);
    } finally {
      setPending("");
    }
  }
  return (
    <section>
      <h2>{userId ? "成员设备会话" : "我的设备会话"}</h2>
      {error && (
        <p role="alert" className="error">
          {error}
        </p>
      )}
      {!sessions && !error && <p role="status">加载会话…</p>}
      {sessions?.length === 0 && <p>暂无会话</p>}
      {sessions?.map((session) => {
        const expired =
          (session.refresh_expires_at ?? session.expires_at) <=
          Date.now() / 1000;
        return (
          <div className="row" key={session.id}>
            <span>
              {session.device_id} {session.current && "（当前）"}
              <small>
                {session.revoked ? "已撤销" : expired ? "已过期" : "有效"} ·{" "}
                {session.mode === "web" ? "网页" : "设备"}
              </small>
            </span>
            {!session.revoked && !expired && (
              <button disabled={!!pending} onClick={() => void revoke(session)}>
                撤销会话
              </button>
            )}
          </div>
        );
      })}
    </section>
  );
}

export function Account({
  actor,
  onSignOut,
}: {
  actor: Principal;
  onSignOut: () => void;
}) {
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  async function changePassword(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    setBusy(true);
    setError("");
    try {
      await request("auth/password", {
        method: "POST",
        body: {
          current_password: data.get("current"),
          new_password: data.get("replacement"),
        },
      });
      onSignOut();
    } catch (failure) {
      setError((failure as Error).message);
    } finally {
      setBusy(false);
    }
  }
  return (
    <>
      <h1>账号设置</h1>
      <p>时区 {actor.timezone}</p>
      <section className="setup">
        <h2>修改密码</h2>
        <p>修改后需要在各设备重新登录。</p>
        <form onSubmit={changePassword}>
          <label>
            当前密码
            <input
              name="current"
              type="password"
              required
              autoComplete="current-password"
            />
          </label>
          <label>
            新密码
            <input
              name="replacement"
              type="password"
              required
              minLength={12}
              maxLength={1024}
              autoComplete="new-password"
            />
          </label>
          <button disabled={busy}>保存密码</button>
        </form>
        {error && (
          <p role="alert" className="error">
            {error}
          </p>
        )}
      </section>
      <Sessions onSignOut={onSignOut} />
    </>
  );
}
