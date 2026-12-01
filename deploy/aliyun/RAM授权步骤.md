# RAM 授权（Workbench 连不上时必做）

当前现象：AccessKey **能鉴权**，但调用被拒：

- `ecs:DescribeInstances` → `Forbidden.RAM`
- `ecs-workbench:LoginECSInstance` → `Forbidden.Unauthorized`（ImplicitDeny）

## 操作（主账号或有 RAM 管理权的账号）

1. 打开 [RAM 控制台 → 权限策略](https://ram.console.aliyun.com/policies) → **创建权限策略** → 脚本编辑  
2. 粘贴仓库文件 `deploy/aliyun/ram-workbench-min-policy.json` 全文 → 确定  
3. 打开该 AccessKey 所属 **RAM 用户** → 权限管理 → **新增授权** → 选刚建的策略  
4. 若用户挂在资源组且仍 ImplicitDeny：到 **资源组** 给该用户补同一策略，或改用账号级授权  
5. 目标 ECS 需安装并在线 **云助手 Cloud Assistant**（Workbench 通道依赖）  
6. 安全组放行：`8080/tcp`（对外访问 LuckyCat）；SSH 可选 `22/tcp`

授权生效后回复「好了」，我会立刻跑：

```bash
bash deploy/aliyun/workbench-auth.sh
bash deploy/aliyun/workbench-deploy.sh
```

## 安全提醒

曾在聊天里出现过 AccessKey：**请在 RAM 里禁用/删除旧 Key，新建一对只放 Cursor Secrets**（Runtime Secret）。
