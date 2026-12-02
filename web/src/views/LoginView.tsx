import { useState, type FormEvent } from "react";
import { api } from "@/api/client";

type Props = {
  onLoggedIn: (username: string) => void;
};

export function LoginView({ onLoggedIn }: Props) {
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError("");
    try {
      const res = await api<{ ok: boolean; username: string }>("/api/auth/login", {
        method: "POST",
        body: JSON.stringify({ username, password }),
      });
      onLoggedIn(res.username || username);
    } catch (err) {
      setError(err instanceof Error ? err.message : "登录失败");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="login-page">
      <form className="login-card" onSubmit={(e) => void submit(e)}>
        <div className="login-brand">
          <div className="mark">LC</div>
          <div>
            <div className="name">LuckyCat</div>
            <div className="tag">研究信号 · 纸面控制台</div>
          </div>
        </div>
        <h1>登录</h1>
        <p className="hint">仅授权操作员可进入持仓 / 对话 / 日更控制台。</p>
        <label className="login-field">
          <span>用户名</span>
          <input
            autoComplete="username"
            value={username}
            onChange={(e) => setUsername(e.target.value)}
            disabled={busy}
            required
          />
        </label>
        <label className="login-field">
          <span>密码</span>
          <input
            type="password"
            autoComplete="current-password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            disabled={busy}
            required
          />
        </label>
        {error ? <div className="login-error">{error}</div> : null}
        <button className="send login-submit" type="submit" disabled={busy}>
          {busy ? "登录中…" : "进入控制台"}
        </button>
        <p className="login-foot">研究信号，非投资建议；可能错误；盈亏自负。</p>
      </form>
    </div>
  );
}
