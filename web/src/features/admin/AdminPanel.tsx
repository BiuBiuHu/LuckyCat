import { useCallback, useEffect, useState, type FormEvent } from "react";
import { api } from "@/api/client";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";

type User = {
  id: string;
  email: string;
  role: string;
  status: string;
  created_at?: string | null;
  last_login_at?: string | null;
};

type Invite = {
  code: string;
  email?: string | null;
  note?: string | null;
  max_uses: number;
  used_count: number;
  state: "active" | "used" | "expired" | "revoked";
  created_at?: string | null;
  expires_at?: string | null;
};

type InviteRequest = {
  id: number;
  email: string;
  message?: string | null;
  status: string;
  created_at?: string | null;
};

const INVITE_STATE: Record<Invite["state"], string> = {
  active: "可用",
  used: "已用完",
  expired: "已过期",
  revoked: "已作废",
};

function day(ts?: string | null): string {
  return ts ? ts.replace("T", " ").slice(0, 16) : "—";
}

function errorText(e: unknown): string {
  return e instanceof Error ? e.message : String(e);
}

/** 设置页里管理员专用的一块：处理邀请码申请、发邀请、看用户。 */
export function AdminPanel({ emailLogin }: { emailLogin: boolean }) {
  const [users, setUsers] = useState<User[]>([]);
  const [invites, setInvites] = useState<Invite[]>([]);
  const [requests, setRequests] = useState<InviteRequest[]>([]);
  const [inviteEmail, setInviteEmail] = useState("");
  const [inviteNote, setInviteNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  const load = useCallback(async () => {
    try {
      const [u, i, r] = await Promise.all([
        api<{ users: User[] }>("/api/admin/users"),
        api<{ invites: Invite[] }>("/api/admin/invites"),
        api<{ requests: InviteRequest[] }>("/api/admin/invite-requests?status=pending"),
      ]);
      setUsers(u.users || []);
      setInvites(i.invites || []);
      setRequests(r.requests || []);
      setError("");
    } catch (e) {
      setError(errorText(e));
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const act = async (fn: () => Promise<string>) => {
    if (busy) return;
    setBusy(true);
    setError("");
    setNotice("");
    try {
      setNotice(await fn());
      await load();
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy(false);
    }
  };

  const resolve = (req: InviteRequest, decision: "approve" | "reject") =>
    act(async () => {
      const out = await api<{ mail_sent?: boolean | null }>(
        `/api/admin/invite-requests/${req.id}/${decision}`,
        { method: "POST" }
      );
      if (decision === "reject") return `已拒绝 ${req.email}`;
      return out.mail_sent
        ? `已通过，并邮件通知了 ${req.email}`
        : `已通过 ${req.email}，但通知邮件没发出去，请自行告知对方可以登录了`;
    });

  const createInvite = (e: FormEvent) => {
    e.preventDefault();
    void act(async () => {
      const email = inviteEmail.trim();
      const out = await api<{ invite: Invite; mail_sent?: boolean | null }>("/api/admin/invites", {
        method: "POST",
        body: JSON.stringify({
          email: email || null,
          note: inviteNote.trim() || null,
          send_email: !!email,
        }),
      });
      setInviteEmail("");
      setInviteNote("");
      if (!email) return `邀请码 ${out.invite.code} 已生成，30 天内可用一次，发给对方即可`;
      return out.mail_sent
        ? `已邀请 ${email}，对方会收到邮件，用这个邮箱直接登录`
        : `已邀请 ${email}，但通知邮件没发出去；对方用这个邮箱直接登录即可`;
    });
  };

  const revoke = (invite: Invite) =>
    act(async () => {
      await api(`/api/admin/invites/${encodeURIComponent(invite.code)}`, { method: "DELETE" });
      return `邀请码 ${invite.code} 已作废`;
    });

  const setStatus = (user: User, status: "active" | "disabled") => {
    if (
      status === "disabled" &&
      !window.confirm(`停用 ${user.email}？对方会立刻被登出，数据保留，之后可以再启用。`)
    ) {
      return;
    }
    void act(async () => {
      await api(`/api/admin/users/${user.id}`, {
        method: "PATCH",
        body: JSON.stringify({ status }),
      });
      return status === "disabled" ? `已停用 ${user.email}` : `已启用 ${user.email}`;
    });
  };

  const activeInvites = invites.filter((i) => i.state === "active");

  return (
    <section className="settings-card" style={{ gridColumn: "1 / -1" }}>
      <div className="daily-card-head" style={{ marginBottom: 8 }}>
        <h2 className="m-0">用户与邀请</h2>
        <Button type="button" variant="outline" size="sm" disabled={busy} onClick={() => void load()}>
          刷新
        </Button>
      </div>
      <p className="hint">
        {emailLogin
          ? "别人凭邀请注册，注册后各用各的持仓、关注和对话，互相看不到，也看不到你的。"
          : "邮箱登录还没开通（服务器上未配置发信），目前只有你能登录。"}
      </p>
      {notice ? <div className="admin-notice">{notice}</div> : null}
      {error ? <div className="login-error">{error}</div> : null}

      <h3 className="admin-sub">待处理的申请{requests.length ? `（${requests.length}）` : ""}</h3>
      {!requests.length ? (
        <p className="hint">没有待处理的申请。有人申请时你会收到邮件。</p>
      ) : (
        requests.map((req) => (
          <div key={req.id} className="settings-row">
            <div style={{ minWidth: 0 }}>
              <div className="settings-label">{req.email}</div>
              <div className="code" style={{ whiteSpace: "pre-wrap", wordBreak: "break-word" }}>
                {day(req.created_at)}
                {req.message ? ` · ${req.message}` : ""}
              </div>
            </div>
            <div className="admin-actions">
              <Button type="button" size="sm" disabled={busy} onClick={() => void resolve(req, "approve")}>
                通过
              </Button>
              <Button
                type="button"
                size="sm"
                variant="outline"
                disabled={busy}
                onClick={() => void resolve(req, "reject")}
              >
                拒绝
              </Button>
            </div>
          </div>
        ))
      )}

      <h3 className="admin-sub">发邀请</h3>
      <form className="admin-invite-form" onSubmit={createInvite}>
        <Input
          type="email"
          placeholder="对方邮箱（留空则生成一个通用邀请码）"
          value={inviteEmail}
          onChange={(e) => setInviteEmail(e.target.value)}
          disabled={busy}
          className="min-w-[220px] flex-1"
        />
        <Input
          placeholder="备注（可选）"
          value={inviteNote}
          onChange={(e) => setInviteNote(e.target.value)}
          disabled={busy}
          maxLength={200}
          className="min-w-[140px] flex-1"
        />
        <Button type="submit" disabled={busy}>
          {inviteEmail.trim() ? "邀请并发邮件" : "生成邀请码"}
        </Button>
      </form>
      {activeInvites.map((invite) => (
        <div key={invite.code} className="settings-row">
          <div style={{ minWidth: 0 }}>
            <div className="settings-label">
              <span className="code admin-code">{invite.code}</span>
              {invite.email ? ` · 仅限 ${invite.email}` : " · 任何邮箱可用一次"}
            </div>
            <div className="code">
              {INVITE_STATE[invite.state]} · 到期 {day(invite.expires_at)}
              {invite.note ? ` · ${invite.note}` : ""}
            </div>
          </div>
          <Button type="button" size="sm" variant="outline" disabled={busy} onClick={() => void revoke(invite)}>
            作废
          </Button>
        </div>
      ))}

      <h3 className="admin-sub">用户（{users.length}）</h3>
      {!users.length ? (
        <p className="hint">还没有人用邮箱登录过。</p>
      ) : (
        users.map((user) => (
          <div key={user.id} className="settings-row">
            <div style={{ minWidth: 0 }}>
              <div className="settings-label">
                {user.email}
                {user.role === "owner" ? " · 管理员" : ""}
              </div>
              <div className="code">
                注册 {day(user.created_at)} · 最近登录 {day(user.last_login_at)}
              </div>
            </div>
            {user.role === "owner" ? (
              <span className="pill add">启用中</span>
            ) : user.status === "active" ? (
              <Button
                type="button"
                size="sm"
                variant="outline"
                disabled={busy}
                onClick={() => setStatus(user, "disabled")}
              >
                停用
              </Button>
            ) : (
              <div className="admin-actions">
                <span className="pill hold">已停用</span>
                <Button type="button" size="sm" disabled={busy} onClick={() => setStatus(user, "active")}>
                  启用
                </Button>
              </div>
            )}
          </div>
        ))
      )}
    </section>
  );
}
