import { useEffect, useState, type FormEvent } from "react";
import { api, ApiError } from "@/api/client";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";

export type AuthMethods = { email: boolean; password: boolean; guest?: boolean };

export type GuestInfo = { expires_at?: string | null; llm_left?: number };

export type LoggedInUser = {
  username: string;
  email: string | null;
  role: string;
  guest?: GuestInfo;
};

type Props = {
  methods: AuthMethods;
  onLoggedIn: (user: LoggedInUser) => void;
  /** 游客点「注册 / 登录」进来时给：可以不登录、回到游客体验 */
  onBack?: () => void;
};

type Mode = "email" | "request" | "password";

type LoginResponse = {
  ok: boolean;
  username: string;
  email?: string | null;
  role?: string;
  guest?: GuestInfo;
};

const INVITE_CODES = new Set(["AUTH_INVITE_REQUIRED", "AUTH_INVITE_INVALID"]);

function errorText(err: unknown, fallback: string): string {
  if (err instanceof Error && err.message && err.message !== "Failed to fetch") return err.message;
  return err instanceof Error && err.message === "Failed to fetch" ? "网络不通，请稍后再试" : fallback;
}

export function LoginView({ methods, onLoggedIn, onBack }: Props) {
  const [mode, setMode] = useState<Mode>(methods.email ? "email" : "password");
  const [email, setEmail] = useState("");
  const [code, setCode] = useState("");
  const [inviteCode, setInviteCode] = useState("");
  const [needInvite, setNeedInvite] = useState(false);
  const [codeSent, setCodeSent] = useState(false);
  const [cooldown, setCooldown] = useState(0);
  const [message, setMessage] = useState("");
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  useEffect(() => {
    if (cooldown <= 0) return;
    const id = window.setTimeout(() => setCooldown((s) => s - 1), 1000);
    return () => window.clearTimeout(id);
  }, [cooldown]);

  const switchMode = (next: Mode) => {
    setMode(next);
    setError("");
    setNotice("");
  };

  const sendCode = async () => {
    if (busy || cooldown > 0) return;
    setBusy(true);
    setError("");
    setNotice("");
    try {
      const res = await api<{ ok: boolean; cooldown?: number }>("/api/auth/email/code", {
        method: "POST",
        body: JSON.stringify({ email, invite_code: inviteCode || null }),
      });
      setCodeSent(true);
      setCooldown(res.cooldown || 60);
      setNotice("验证码已发到邮箱，10 分钟内有效。没收到的话看看垃圾箱。");
    } catch (err) {
      if (err instanceof ApiError && INVITE_CODES.has(err.code)) {
        setNeedInvite(true);
      }
      if (err instanceof ApiError && err.code === "AUTH_COOLDOWN") {
        setCooldown(Number(err.extra.retry_after) || 60);
        setCodeSent(true);
      }
      setError(errorText(err, "验证码没发出去"));
    } finally {
      setBusy(false);
    }
  };

  const loginWithCode = async (e: FormEvent) => {
    e.preventDefault();
    if (busy) return;
    setBusy(true);
    setError("");
    try {
      const res = await api<LoginResponse>("/api/auth/email/login", {
        method: "POST",
        body: JSON.stringify({ email, code, invite_code: inviteCode || null }),
      });
      onLoggedIn({
        username: res.username || email,
        email: res.email || email,
        role: res.role || "member",
      });
    } catch (err) {
      setError(errorText(err, "登录失败"));
    } finally {
      setBusy(false);
    }
  };

  const requestInvite = async (e: FormEvent) => {
    e.preventDefault();
    if (busy) return;
    setBusy(true);
    setError("");
    setNotice("");
    try {
      await api("/api/auth/invite-request", {
        method: "POST",
        body: JSON.stringify({ email, message: message || null }),
      });
      setMode("email");
      setNeedInvite(false);
      setNotice("申请已发给管理员。通过后你会收到邮件，届时直接用这个邮箱登录即可。");
    } catch (err) {
      setError(errorText(err, "申请没发出去"));
    } finally {
      setBusy(false);
    }
  };

  const loginWithPassword = async (e: FormEvent) => {
    e.preventDefault();
    if (busy) return;
    setBusy(true);
    setError("");
    try {
      const res = await api<LoginResponse>("/api/auth/login", {
        method: "POST",
        body: JSON.stringify({ username, password }),
      });
      onLoggedIn({ username: res.username || username, email: null, role: res.role || "owner" });
    } catch (err) {
      setError(errorText(err, "登录失败"));
    } finally {
      setBusy(false);
    }
  };

  const enterAsGuest = async () => {
    if (busy) return;
    setBusy(true);
    setError("");
    setNotice("");
    try {
      const res = await api<LoginResponse>("/api/auth/guest", { method: "POST" });
      onLoggedIn({
        username: res.username || "游客",
        email: null,
        role: "guest",
        guest: res.guest,
      });
    } catch (err) {
      setError(errorText(err, "游客体验暂时进不去"));
    } finally {
      setBusy(false);
    }
  };

  const guestEntry = onBack ? (
    <button type="button" className="login-link" onClick={onBack}>
      先不登录，回到游客体验
    </button>
  ) : methods.guest ? (
    <div className="login-guest">
      <div className="login-or">或者</div>
      <Button
        type="button"
        variant="outline"
        className="w-full"
        disabled={busy}
        onClick={() => void enterAsGuest()}
      >
        不注册，先以游客身份体验
      </Button>
      <p className="login-guest-hint">
        给你一份示例持仓，可以随便改；数据只有你能看到，约一天后自动清除。
      </p>
    </div>
  ) : null;

  const brand = (
    <div className="login-brand">
      <div className="mark">LC</div>
      <div>
        <div className="name">LuckyCat</div>
        <div className="tag">研究信号 · 纸面控制台</div>
      </div>
    </div>
  );
  const foot = <p className="login-foot">研究信号，非投资建议；可能错误；盈亏自负。</p>;
  const feedback = (
    <>
      {notice ? <div className="login-notice">{notice}</div> : null}
      {error ? <div className="login-error">{error}</div> : null}
    </>
  );

  if (mode === "request") {
    return (
      <div className="login-page">
        <form className="login-card" onSubmit={(e) => void requestInvite(e)}>
          {brand}
          <h1>申请邀请码</h1>
          <p className="hint">招财猫目前凭邀请注册。填上邮箱，管理员通过后会发邮件通知你。</p>
          <div className="grid gap-3">
            <div className="grid gap-1.5">
              <Label htmlFor="req-email">邮箱</Label>
              <Input
                id="req-email"
                type="email"
                autoComplete="email"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                disabled={busy}
                required
              />
            </div>
            <div className="grid gap-1.5">
              <Label htmlFor="req-message">留言（可选）</Label>
              <textarea
                id="req-message"
                className="login-textarea"
                rows={3}
                maxLength={500}
                placeholder="比如：你是谁、怎么认识的管理员"
                value={message}
                onChange={(e) => setMessage(e.target.value)}
                disabled={busy}
              />
            </div>
          </div>
          {feedback}
          <Button className="mt-2 w-full" type="submit" disabled={busy || !email}>
            {busy ? "发送中…" : "发送申请"}
          </Button>
          <button type="button" className="login-link" onClick={() => switchMode("email")}>
            返回登录
          </button>
          {foot}
        </form>
      </div>
    );
  }

  if (mode === "password") {
    return (
      <div className="login-page">
        <form className="login-card" onSubmit={(e) => void loginWithPassword(e)}>
          {brand}
          <h1>密码登录</h1>
          <p className="hint">管理员备用入口。</p>
          <div className="grid gap-3">
            <div className="grid gap-1.5">
              <Label htmlFor="login-user">用户名</Label>
              <Input
                id="login-user"
                autoComplete="username"
                value={username}
                onChange={(e) => setUsername(e.target.value)}
                disabled={busy}
                required
              />
            </div>
            <div className="grid gap-1.5">
              <Label htmlFor="login-pass">密码</Label>
              <Input
                id="login-pass"
                type="password"
                autoComplete="current-password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                disabled={busy}
                required
              />
            </div>
          </div>
          {feedback}
          <Button className="mt-2 w-full" type="submit" disabled={busy}>
            {busy ? "登录中…" : "进入控制台"}
          </Button>
          {methods.email ? (
            <button type="button" className="login-link" onClick={() => switchMode("email")}>
              用邮箱验证码登录
            </button>
          ) : null}
          {guestEntry}
          {foot}
        </form>
      </div>
    );
  }

  return (
    <div className="login-page">
      <form className="login-card" onSubmit={(e) => void loginWithCode(e)}>
        {brand}
        <h1>登录 / 注册</h1>
        <p className="hint">用邮箱验证码登录，第一次登录即注册。每个人的持仓、关注和对话只有自己能看到。</p>
        <div className="grid gap-3">
          <div className="grid gap-1.5">
            <Label htmlFor="login-email">邮箱</Label>
            <Input
              id="login-email"
              type="email"
              autoComplete="email"
              value={email}
              onChange={(e) => {
                setEmail(e.target.value);
                setCodeSent(false);
              }}
              disabled={busy}
              required
            />
          </div>
          {needInvite ? (
            <div className="grid gap-1.5">
              <Label htmlFor="login-invite">邀请码</Label>
              <Input
                id="login-invite"
                autoComplete="off"
                placeholder="新邮箱注册需要邀请码"
                value={inviteCode}
                onChange={(e) => setInviteCode(e.target.value.toUpperCase())}
                disabled={busy}
              />
              <button type="button" className="login-link left" onClick={() => switchMode("request")}>
                没有邀请码？向管理员申请
              </button>
            </div>
          ) : null}
          <div className="grid gap-1.5">
            <Label htmlFor="login-code">验证码</Label>
            <div className="login-code-row">
              <Input
                id="login-code"
                inputMode="numeric"
                autoComplete="one-time-code"
                maxLength={6}
                placeholder="6 位数字"
                value={code}
                onChange={(e) => setCode(e.target.value.replace(/\D/g, ""))}
                disabled={busy}
              />
              <Button
                type="button"
                variant="outline"
                disabled={busy || !email || cooldown > 0}
                onClick={() => void sendCode()}
              >
                {cooldown > 0 ? `${cooldown} 秒后重发` : codeSent ? "重新获取" : "获取验证码"}
              </Button>
            </div>
          </div>
        </div>
        {feedback}
        <Button className="mt-2 w-full" type="submit" disabled={busy || !email || code.length !== 6}>
          {busy ? "请稍候…" : "验证并登录"}
        </Button>
        <div className="login-links">
          {!needInvite ? (
            <button type="button" className="login-link" onClick={() => switchMode("request")}>
              申请邀请码
            </button>
          ) : null}
          {methods.password ? (
            <button type="button" className="login-link" onClick={() => switchMode("password")}>
              管理员密码登录
            </button>
          ) : null}
        </div>
        {guestEntry}
        {foot}
      </form>
    </div>
  );
}
