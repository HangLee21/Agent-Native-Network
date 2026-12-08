# Pi 工作台与云控制：系统服务交接

本文对应候选 08；代码和完整依赖以本目录 `RUN_MANIFEST.json` 为准。候选基于 07 保留云调度线程关闭自身 SQLite 的修复，并处理停止后端口 TIME_WAIT 导致的重启绑定失败。候选尚待 C 复审及 H 的隔离 Linux/systemd 验证，不能据此直接切换现场。Pi 的 user linger 为 no，以下统一采用 root 管理的系统级 unit，进程以 `User=eora` 运行，不依赖用户登录。

候选包含通用工作台及其 decoder、`tools/flight_link`、静态资源和测试，不包含现场映射或凭据。需要 Python 3.9+、Node.js 22.18+ 或 24.12+ 和 OpenSSH。需以 eora 的 systemd 非交互环境核对 Python、Node、SSH 的路径、HOME、私钥与 known_hosts 权限；`network-online.target` 不保证 Tailscale 已就绪。

## 安装并绑定原状态

由负责人先确认旧云 worker、旧工作台、其他控制入口和远端在途写已停止或排空，保留原云 `state_dir`、原工作台 state、SQLite/WAL、恢复 gate、marker 和审计。合作入口共享锁；忽略锁的旧客户端和已在途操作仍需外部隔离。

在候选源码目录安装到不存在的新目录，不覆盖旧版本：

```sh
python3 -B install.py --target /absolute/new/pi-gateway
```

准备 eora 可读的私有控制配置副本，保留原 site、gateway、凭据和**原** `state_dir`，设置 `embedded_workbench_enabled: true`；仅当服务器对应功能可用时启用 `two_source_once_enabled` 或 `four_flow_enabled`。不要把新安装生成的空 state 当成原状态，也不要把密钥写入命令行或 unit。

原状态经审核、旧服务已停止后，以 **eora 身份**一次性绑定。该命令只记录绑定，不启动工作台、云轮询或发送：

```sh
python3 -B /absolute/new/pi-gateway/embedded_workbench_run.py \
  --workbench-root /absolute/new/pi-gateway/local-workbench \
  --workbench-state /absolute/original/workbench-state \
  --cloud-config /absolute/private/control-settings.json \
  --bind-existing-state --bind-only
```

绑定写入原 cloud state 的 `embedded-state-binding.json`，记录两个目录的真实路径、device/inode 和恢复协议。旧 worker 仍占用原 `remote-control.lock`、工作台 marker 未决或审核 gate 不成立时会失败。绑定后要求的 gate 若缺失或损坏也会阻断。目录复制或重建导致身份变化时须另行审核；不要删除绑定、gate、marker 或 state 来绕过。

## 生成并审核系统 unit

```sh
python3 -B /absolute/new/pi-gateway/render_embedded_unit.py \
  --scope system --service-user eora --python /usr/bin/python3 \
  --launcher /absolute/new/pi-gateway/embedded_workbench_run.py \
  --workbench-root /absolute/new/pi-gateway/local-workbench \
  --workbench-state /absolute/original/workbench-state \
  --cloud-config /absolute/private/control-settings.json \
  --output /absolute/review/pi-embedded-workbench.service
```

该命令只创建审查文件，不安装或启动服务；常态 unit 不含一次性绑定参数。负责人核对路径、权限和旧入口排空结果，并用 `systemd-analyze verify` 检查后，再由 root 安装 unit、执行 daemon-reload、enable 和切换。原独立云 worker 与旧工作台 unit 不得与新 unit 并行。原接收器和拓扑上传器保留其既有职责。

系统 unit 设置 `WantedBy=multi-user.target`、`After/Wants=network-online.target`、`Restart=on-failure`、5 秒重启间隔，以及 300 秒内最多 3 次启动；频繁崩溃达到限制后需负责人检查并手动复位。`TimeoutStopSec=120`、`KillMode=control-group` 允许 supervisor 先请求停止并等待恢复；超时强制终止后结果仍为未知，须审计。正常断电恢复后，系统服务随系统启动，不依赖 linger。

## 启动状态与恢复

本地工作台的 Studio、demo、UI 三个子服务必须通过本次 nonce、PID 和角色核验，云调度才启动；端口被占用时不会先启动云 worker。网络暂不可用时，本地工作台保持运行，云线程每 10 秒以空能力、空节点进行真实 poll，不领取任务；连通后继续使用原状态。只读检查入口为：

```sh
curl -fsS http://127.0.0.1:<原Studio端口>/api/v1/embedded-cloud/health
```

状态 `unavailable` 表示云通信暂不可用并会重试；`failed` 表示配置或初始化失败，更正后需重启服务；仅成功云请求后报告 `online`，超过 30 秒无成功通信报告 `stale`。`online` 只证明近期云通信，不证明节点可控、消息送达或未知任务已解除；现有前端尚未自动展示此字段。

重启沿用原数据库、绑定和 guard。已领取但结果不明的任务保持 unknown，不重投；任何未知或磁盘故障都应保留状态和锁。当前历史单包 unknown 即使经服务器审核解除，本机 guard 仍可能保守保持，尚需经审的本机解除路径。

回退前先停止任务并等待原过滤读回与云终态；停新 unit 后，由 H/C 核实无未知任务、在途操作及其他控制者，再按负责人保存的原 unit 恢复。不要用新目录绕过未决状态。

## 验证范围

在候选 08 目录运行 `python3 -B -m unittest test_linux_supervisor -v`，使用临时空映射、随机回环端口和临时状态，检查 supervisor 启动、单实例、端口占用、云初始化失败及原状态重启；不连接现场或 ECS。再运行 `python3 -B -m unittest test_real_workbench_reserve test_four_flow_runner test_render_embedded_unit -v`。这些 Linux 测试仍须 H 在隔离环境实际运行并留存结果；Windows 上的跳过不算通过。

候选 08 的 Windows 回归与 E1 Java/H2 加假节点组合见其 `systemd08-regression.log`、`systemd08-java-stage.log` 和 `systemd08-java-four.log`。手动所选链路是允许的相邻边，不保证板端实际转发路径；目的板路由层记录不证明上层应用处理。原五节点 complex multi_flow 含现有固件无法表达的有向过滤，仍不可执行，不能与四节点两流混同。上述验证均不构成实机无线、实际 systemd 开机或现场验收。

停止后重启时，候选 Studio 在 Linux 使用 SO_REUSEADDR 处理自身已关闭连接的 TIME_WAIT；实际已有活跃监听者时立即拒绝，不抢占。若此前旧版监听器未设置复用且无活跃监听者，允许最多70秒等待端口释放，supervisor 的就绪上限为75秒；等待期间不会启动云调度。SO_REUSEADDR 与等待行为仍须 H 在隔离 Linux 实测，不能视作消除了不合作客户端。
