import { useCallback, useEffect, useMemo, useState } from "react";
import { ApiError, api } from "@/api/client";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Spinner } from "@/components/ui/spinner";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";

export type CapabilitySummary = {
  id: string;
  name: string;
  description: string;
  readonly: boolean;
  default_mode: string;
  params_schema?: Record<string, unknown>;
};

export type ScheduleTask = {
  id: string;
  title: string;
  kind: string;
  schedule: Record<string, unknown>;
  capability_id: string;
  params: Record<string, unknown>;
  status: string;
  next_run_at?: string | null;
  last_run_at?: string | null;
  last_status?: string | null;
  last_error?: string | null;
};

export type ScheduleRun = {
  id: string;
  task_id: string;
  planned_for?: string;
  status: string;
  started_at?: string | null;
  finished_at?: string | null;
  result_summary?: string | null;
  error?: string | null;
};

type Props = {
  isGuest?: boolean;
};

type FormState = {
  title: string;
  kind: string;
  capability_id: string;
  time: string;
  slot: string;
  at: string;
  code: string;
  price: string;
  op: string;
  params: Record<string, string>;
};

const KINDS = [
  { id: "trading_day_time", label: "交易日定时" },
  { id: "one_shot", label: "一次性" },
  { id: "price_alert", label: "价格提醒" },
] as const;

function fmtTs(raw?: string | null): string {
  if (!raw) return "—";
  return String(raw).replace("T", " ").replace(/\+08:00$/, "").slice(0, 19);
}

function triggerLabel(task: ScheduleTask): string {
  const sched = task.schedule || {};
  if (task.kind === "trading_day_time") {
    const slot = String(sched.slot || "");
    const time = String(sched.time || "");
    if (slot === "after_close" || time === "15:30") return `交易日 · 收盘后 ${time || "15:30"}`;
    return `交易日 · 每日 ${time || "—"}`;
  }
  if (task.kind === "one_shot") {
    return `一次性 · ${fmtTs(String(sched.at || ""))}`;
  }
  if (task.kind === "price_alert") {
    const op = String(sched.type || "").includes("above") || sched.op === "above" ? "涨过" : "跌破";
    return `价格 · ${sched.code || "—"} ${op} ${sched.price ?? "—"}`;
  }
  return task.kind;
}

function statusPill(status: string): string {
  if (status === "active") return "ok";
  if (status === "failed" || status === "cancelled") return "bad";
  if (status === "paused" || status === "skipped") return "warn";
  return "";
}

function schemaProperties(
  schema?: Record<string, unknown>
): Record<string, Record<string, unknown>> {
  if (!schema || typeof schema !== "object") return {};
  const props = schema.properties;
  if (props && typeof props === "object" && !Array.isArray(props)) {
    return props as Record<string, Record<string, unknown>>;
  }
  // PR#13 扁平说明：{ as_of: { type, desc }, ... }
  const out: Record<string, Record<string, unknown>> = {};
  for (const [k, v] of Object.entries(schema)) {
    if (k === "type" || k === "required" || k === "properties") continue;
    if (v && typeof v === "object" && !Array.isArray(v)) {
      out[k] = v as Record<string, unknown>;
    }
  }
  return out;
}

function emptyForm(capId = "premarket_review"): FormState {
  return {
    title: "",
    kind: "trading_day_time",
    capability_id: capId,
    time: "09:00",
    slot: "",
    at: "",
    code: "",
    price: "",
    op: "below",
    params: {},
  };
}

function taskToForm(task: ScheduleTask): FormState {
  const sched = task.schedule || {};
  const params: Record<string, string> = {};
  for (const [k, v] of Object.entries(task.params || {})) {
    if (v == null) continue;
    params[k] = String(v);
  }
  const type = String(sched.type || "");
  return {
    title: task.title || "",
    kind: task.kind,
    capability_id: task.capability_id,
    time: String(sched.time || ""),
    slot: String(sched.slot || ""),
    at: String(sched.at || "").replace("T", " ").slice(0, 16),
    code: String(sched.code || params.code || ""),
    price: sched.price != null ? String(sched.price) : params.price != null ? String(params.price) : "",
    op: type.includes("above") || params.op === "above" ? "above" : "below",
    params,
  };
}

export function ScheduledTasksPanel({ isGuest = false }: Props) {
  const [tasks, setTasks] = useState<ScheduleTask[]>([]);
  const [caps, setCaps] = useState<CapabilitySummary[]>([]);
  const [runs, setRuns] = useState<ScheduleRun[]>([]);
  const [error, setError] = useState("");
  const [status, setStatus] = useState("");
  const [busy, setBusy] = useState(false);
  const [loading, setLoading] = useState(true);
  const [dialogOpen, setDialogOpen] = useState(false);
  const [editingId, setEditingId] = useState<string | null>(null);
  const [form, setForm] = useState<FormState>(emptyForm());
  const [expandedRun, setExpandedRun] = useState<string | null>(null);
  const [filterTaskId, setFilterTaskId] = useState<string | null>(null);

  const capById = useMemo(() => {
    const m = new Map<string, CapabilitySummary>();
    for (const c of caps) m.set(c.id, c);
    return m;
  }, [caps]);

  const load = useCallback(async () => {
    if (isGuest) {
      setLoading(false);
      setTasks([]);
      setRuns([]);
      setCaps([]);
      return;
    }
    setError("");
    try {
      const [tRes, cRes, rRes] = await Promise.all([
        api<{ tasks?: ScheduleTask[] }>("/api/schedule/tasks"),
        api<{ capabilities?: CapabilitySummary[] }>("/api/schedule/capabilities"),
        api<{ runs?: ScheduleRun[] }>(
          filterTaskId
            ? `/api/schedule/runs?task_id=${encodeURIComponent(filterTaskId)}&limit=30`
            : "/api/schedule/runs?limit=30"
        ),
      ]);
      setTasks(tRes.tasks || []);
      setCaps(cRes.capabilities || []);
      setRuns(rRes.runs || []);
    } catch (e) {
      if (e instanceof ApiError && e.code === "GUEST_FORBIDDEN") {
        setError("游客不可使用定时任务");
      } else {
        setError(e instanceof Error ? e.message : String(e));
      }
    } finally {
      setLoading(false);
    }
  }, [isGuest, filterTaskId]);

  useEffect(() => {
    void load();
  }, [load]);

  const openCreate = () => {
    const defaultCap =
      caps.find((c) => c.id === "premarket_review")?.id ||
      caps[0]?.id ||
      "advisor_prompt";
    setEditingId(null);
    setForm(emptyForm(defaultCap));
    setDialogOpen(true);
  };

  const openEdit = (task: ScheduleTask) => {
    setEditingId(task.id);
    setForm(taskToForm(task));
    setDialogOpen(true);
  };

  const selectedCap = capById.get(form.capability_id);
  const paramFields = useMemo(() => {
    const props = schemaProperties(selectedCap?.params_schema);
    return Object.entries(props).filter(([k]) => k !== "owner");
  }, [selectedCap]);

  const setParam = (key: string, value: string) => {
    setForm((f) => ({ ...f, params: { ...f.params, [key]: value } }));
  };

  const save = async () => {
    if (busy) return;
    setBusy(true);
    setStatus("");
    try {
      const params: Record<string, unknown> = {};
      for (const [k, meta] of paramFields) {
        const raw = form.params[k];
        if (raw == null || raw === "") continue;
        const t = String(meta.type || "string");
        if (t === "number" || t === "integer") {
          const n = Number(raw);
          if (!Number.isNaN(n)) params[k] = n;
        } else if (t === "bool" || t === "boolean") {
          params[k] = raw === "true" || raw === "1";
        } else {
          params[k] = raw;
        }
      }
      const body: Record<string, unknown> = {
        title: form.title.trim(),
        capability_id: form.capability_id,
        params,
      };
      if (form.kind === "trading_day_time") {
        if (form.slot) body.slot = form.slot;
        if (form.time) body.time = form.time;
      } else if (form.kind === "one_shot") {
        body.at = form.at;
      } else if (form.kind === "price_alert") {
        body.code = form.code.trim();
        body.price = Number(form.price);
        body.op = form.op;
      }
      if (editingId) {
        await api(`/api/schedule/tasks/${editingId}`, {
          method: "PUT",
          body: JSON.stringify(body),
        });
        setStatus("已保存");
      } else {
        await api("/api/schedule/tasks", {
          method: "POST",
          body: JSON.stringify({ ...body, kind: form.kind }),
        });
        setStatus("已创建");
      }
      setDialogOpen(false);
      await load();
    } catch (e) {
      setStatus(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  const act = async (path: string, method: string, okMsg: string) => {
    if (busy) return;
    setBusy(true);
    setStatus("");
    try {
      await api(path, { method });
      setStatus(okMsg);
      await load();
    } catch (e) {
      setStatus(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  if (isGuest) {
    return (
      <div className="daily-card daily-card-wide">
        <div className="daily-card-head">
          <h2>定时任务</h2>
          <span className="pill warn">游客不可用</span>
        </div>
        <div className="empty">注册登录后可在此管理盘前复盘、收盘总结与价格提醒等定时任务。</div>
      </div>
    );
  }

  return (
    <>
      <div className="daily-card daily-card-wide schedule-panel">
        <div className="daily-card-head">
          <h2>定时任务</h2>
          <div className="schedule-head-actions">
            {status ? <span className="hint">{status}</span> : null}
            <Button type="button" variant="outline" size="sm" disabled={busy} onClick={() => void load()}>
              刷新
            </Button>
            <Button type="button" size="sm" disabled={busy || !caps.length} onClick={openCreate}>
              新建
            </Button>
          </div>
        </div>
        {error ? <div className="empty">{error}</div> : null}
        {loading ? (
          <div className="empty">
            <Spinner className="inline-block mr-2" />
            加载中…
          </div>
        ) : (
          <div className="daily-table-wrap">
            <Table className="daily-table schedule-table">
              <TableHeader>
                <TableRow>
                  <TableHead>名称</TableHead>
                  <TableHead>能力</TableHead>
                  <TableHead>触发</TableHead>
                  <TableHead>下次</TableHead>
                  <TableHead>状态</TableHead>
                  <TableHead>最近运行</TableHead>
                  <TableHead className="text-right">操作</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {!tasks.length ? (
                  <TableRow>
                    <TableCell colSpan={7} className="empty">
                      还没有定时任务。可新建「盘前复盘 · 交易日 09:00」。
                    </TableCell>
                  </TableRow>
                ) : (
                  tasks.map((t) => {
                    const cap = capById.get(t.capability_id);
                    const failed = t.last_status === "failed";
                    return (
                      <TableRow key={t.id} className={failed ? "schedule-row-failed" : undefined}>
                        <TableCell>
                          <div className="font-medium">{t.title || t.id}</div>
                          <div className="m text-muted-foreground text-xs">{t.id}</div>
                        </TableCell>
                        <TableCell>
                          <div>{cap?.name || t.capability_id}</div>
                          <div className="m text-xs text-muted-foreground">{t.capability_id}</div>
                        </TableCell>
                        <TableCell>{triggerLabel(t)}</TableCell>
                        <TableCell>
                          {t.kind === "price_alert" ? "盯盘轮询" : fmtTs(t.next_run_at)}
                        </TableCell>
                        <TableCell>
                          <span className={`pill ${statusPill(t.status)}`}>{t.status}</span>
                        </TableCell>
                        <TableCell className={failed ? "schedule-failed" : undefined}>
                          <div>
                            <span className={`pill ${statusPill(t.last_status || "")}`}>
                              {t.last_status || "—"}
                            </span>
                          </div>
                          <div className="m text-xs">{fmtTs(t.last_run_at)}</div>
                          {t.last_error ? (
                            <div className="m text-xs schedule-failed">{t.last_error.slice(0, 80)}</div>
                          ) : null}
                        </TableCell>
                        <TableCell className="text-right">
                          <div className="schedule-actions">
                            <Button type="button" variant="ghost" size="sm" onClick={() => openEdit(t)}>
                              编辑
                            </Button>
                            {t.status === "active" ? (
                              <Button
                                type="button"
                                variant="ghost"
                                size="sm"
                                disabled={busy}
                                onClick={() => void act(`/api/schedule/tasks/${t.id}/pause`, "POST", "已暂停")}
                              >
                                暂停
                              </Button>
                            ) : t.status === "paused" ? (
                              <Button
                                type="button"
                                variant="ghost"
                                size="sm"
                                disabled={busy}
                                onClick={() => void act(`/api/schedule/tasks/${t.id}/resume`, "POST", "已恢复")}
                              >
                                启用
                              </Button>
                            ) : null}
                            <Button
                              type="button"
                              variant="ghost"
                              size="sm"
                              disabled={busy || t.status === "cancelled"}
                              onClick={() =>
                                void act(`/api/schedule/tasks/${t.id}/run`, "POST", "已触发运行")
                              }
                            >
                              立即
                            </Button>
                            <Button
                              type="button"
                              variant="ghost"
                              size="sm"
                              disabled={busy}
                              onClick={() => {
                                setFilterTaskId(t.id);
                              }}
                            >
                              记录
                            </Button>
                            <Button
                              type="button"
                              variant="ghost"
                              size="sm"
                              disabled={busy}
                              onClick={() => {
                                if (window.confirm(`删除定时任务「${t.title}」？`)) {
                                  void act(`/api/schedule/tasks/${t.id}`, "DELETE", "已删除");
                                }
                              }}
                            >
                              删除
                            </Button>
                          </div>
                        </TableCell>
                      </TableRow>
                    );
                  })
                )}
              </TableBody>
            </Table>
          </div>
        )}
      </div>

      <div className="daily-card daily-card-wide">
        <div className="daily-card-head">
          <h2>最近运行</h2>
          <div className="schedule-head-actions">
            {filterTaskId ? (
              <>
                <span className="hint">任务 {filterTaskId}</span>
                <Button type="button" variant="outline" size="sm" onClick={() => setFilterTaskId(null)}>
                  查看全部
                </Button>
              </>
            ) : (
              <span className="pill">最近 {runs.length} 条</span>
            )}
          </div>
        </div>
        <div className="daily-list">
          {!runs.length ? (
            <div className="empty">暂无运行记录</div>
          ) : (
            runs.map((r) => {
              const open = expandedRun === r.id;
              const bad = r.status === "failed";
              const text = r.result_summary || r.error || "";
              return (
                <div key={r.id} className={`daily-item ${bad ? "warn" : "ok"}`}>
                  <div className="t schedule-run-head">
                    <span>
                      {fmtTs(r.started_at)} ·{" "}
                      <span className={`pill ${statusPill(r.status)}`}>{r.status}</span>
                      <span className="m"> · 任务 {r.task_id}</span>
                    </span>
                    <Button
                      type="button"
                      variant="ghost"
                      size="sm"
                      onClick={() => setExpandedRun(open ? null : r.id)}
                    >
                      {open ? "收起" : "展开"}
                    </Button>
                  </div>
                  <div className={`m ${bad ? "schedule-failed" : ""}`}>
                    {open ? text || "（无正文）" : (text || "（无摘要）").slice(0, 120)}
                    {!open && text.length > 120 ? "…" : ""}
                  </div>
                  {open && r.error ? (
                    <div className="m schedule-failed">错误：{r.error}</div>
                  ) : null}
                </div>
              );
            })
          )}
        </div>
      </div>

      <Dialog open={dialogOpen} onOpenChange={setDialogOpen}>
        <DialogContent className="max-h-[90vh] overflow-y-auto">
          <DialogHeader>
            <DialogTitle>{editingId ? "编辑定时任务" : "新建定时任务"}</DialogTitle>
            <DialogDescription>
              先选触发规则与能力；参数按能力 schema 渲染。定时触发只读。
            </DialogDescription>
          </DialogHeader>
          <div className="schedule-form grid gap-3">
            <div className="grid gap-1.5">
              <Label htmlFor="sch-title">名称</Label>
              <Input
                id="sch-title"
                value={form.title}
                onChange={(e) => setForm((f) => ({ ...f, title: e.target.value }))}
                placeholder="如：盘前复盘"
              />
            </div>
            {!editingId ? (
              <div className="grid gap-1.5">
                <Label htmlFor="sch-kind">触发类型</Label>
                <select
                  id="sch-kind"
                  className="schedule-select"
                  value={form.kind}
                  onChange={(e) => {
                    const kind = e.target.value;
                    setForm((f) => ({
                      ...f,
                      kind,
                      capability_id:
                        kind === "price_alert"
                          ? "price_alert"
                          : f.capability_id === "price_alert"
                            ? caps.find((c) => c.id === "premarket_review")?.id || caps[0]?.id || f.capability_id
                            : f.capability_id,
                      time: kind === "trading_day_time" ? f.time || "09:00" : f.time,
                    }));
                  }}
                >
                  {KINDS.map((k) => (
                    <option key={k.id} value={k.id}>
                      {k.label}
                    </option>
                  ))}
                </select>
              </div>
            ) : null}
            <div className="grid gap-1.5">
              <Label htmlFor="sch-cap">能力</Label>
              <select
                id="sch-cap"
                className="schedule-select"
                value={form.capability_id}
                onChange={(e) => setForm((f) => ({ ...f, capability_id: e.target.value }))}
              >
                {caps.map((c) => (
                  <option key={c.id} value={c.id}>
                    {c.name}（{c.id}）
                  </option>
                ))}
              </select>
              {selectedCap?.description ? (
                <p className="text-xs text-muted-foreground">{selectedCap.description}</p>
              ) : null}
            </div>

            {form.kind === "trading_day_time" ? (
              <div className="grid grid-cols-2 gap-3">
                <div className="grid gap-1.5">
                  <Label htmlFor="sch-time">时刻 HH:MM</Label>
                  <Input
                    id="sch-time"
                    value={form.time}
                    onChange={(e) => setForm((f) => ({ ...f, time: e.target.value, slot: "" }))}
                    placeholder="09:00"
                  />
                </div>
                <div className="grid gap-1.5">
                  <Label htmlFor="sch-slot">或快捷槽位</Label>
                  <select
                    id="sch-slot"
                    className="schedule-select"
                    value={form.slot}
                    onChange={(e) => {
                      const slot = e.target.value;
                      setForm((f) => ({
                        ...f,
                        slot,
                        time: slot === "after_close" ? "15:30" : f.time,
                      }));
                    }}
                  >
                    <option value="">（自定义时刻）</option>
                    <option value="after_close">收盘后 15:30</option>
                  </select>
                </div>
              </div>
            ) : null}

            {form.kind === "one_shot" ? (
              <div className="grid gap-1.5">
                <Label htmlFor="sch-at">触发时间</Label>
                <Input
                  id="sch-at"
                  value={form.at}
                  onChange={(e) => setForm((f) => ({ ...f, at: e.target.value }))}
                  placeholder="2099-01-01 10:00"
                />
              </div>
            ) : null}

            {form.kind === "price_alert" ? (
              <div className="grid grid-cols-3 gap-3">
                <div className="grid gap-1.5">
                  <Label htmlFor="sch-code">标的</Label>
                  <Input
                    id="sch-code"
                    value={form.code}
                    onChange={(e) => setForm((f) => ({ ...f, code: e.target.value }))}
                    placeholder="600519"
                  />
                </div>
                <div className="grid gap-1.5">
                  <Label htmlFor="sch-op">条件</Label>
                  <select
                    id="sch-op"
                    className="schedule-select"
                    value={form.op}
                    onChange={(e) => setForm((f) => ({ ...f, op: e.target.value }))}
                  >
                    <option value="below">跌破</option>
                    <option value="above">涨过</option>
                  </select>
                </div>
                <div className="grid gap-1.5">
                  <Label htmlFor="sch-price">价位</Label>
                  <Input
                    id="sch-price"
                    value={form.price}
                    onChange={(e) => setForm((f) => ({ ...f, price: e.target.value }))}
                    placeholder="100"
                  />
                </div>
              </div>
            ) : null}

            {paramFields.length ? (
              <div className="grid gap-3">
                <div className="text-sm font-medium">能力参数</div>
                {paramFields.map(([key, meta]) => {
                  const enumVals = Array.isArray(meta.enum) ? (meta.enum as string[]) : null;
                  const label = String(meta.desc || meta.description || key);
                  const t = String(meta.type || "string");
                  if (enumVals) {
                    return (
                      <div className="grid gap-1.5" key={key}>
                        <Label htmlFor={`sch-p-${key}`}>{label}</Label>
                        <select
                          id={`sch-p-${key}`}
                          className="schedule-select"
                          value={form.params[key] ?? String(meta.default ?? "")}
                          onChange={(e) => setParam(key, e.target.value)}
                        >
                          <option value="">（默认）</option>
                          {enumVals.map((v) => (
                            <option key={v} value={v}>
                              {v}
                            </option>
                          ))}
                        </select>
                      </div>
                    );
                  }
                  if (t === "bool" || t === "boolean") {
                    return (
                      <div className="grid gap-1.5" key={key}>
                        <Label htmlFor={`sch-p-${key}`}>{label}</Label>
                        <select
                          id={`sch-p-${key}`}
                          className="schedule-select"
                          value={form.params[key] ?? ""}
                          onChange={(e) => setParam(key, e.target.value)}
                        >
                          <option value="">（默认）</option>
                          <option value="true">是</option>
                          <option value="false">否</option>
                        </select>
                      </div>
                    );
                  }
                  return (
                    <div className="grid gap-1.5" key={key}>
                      <Label htmlFor={`sch-p-${key}`}>{label}</Label>
                      <Input
                        id={`sch-p-${key}`}
                        value={form.params[key] ?? ""}
                        onChange={(e) => setParam(key, e.target.value)}
                        placeholder={key}
                      />
                    </div>
                  );
                })}
              </div>
            ) : null}
          </div>
          <DialogFooter>
            <Button type="button" variant="outline" onClick={() => setDialogOpen(false)}>
              取消
            </Button>
            <Button type="button" disabled={busy} onClick={() => void save()}>
              {busy ? <Spinner className="mr-2" /> : null}
              {editingId ? "保存" : "创建"}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </>
  );
}
