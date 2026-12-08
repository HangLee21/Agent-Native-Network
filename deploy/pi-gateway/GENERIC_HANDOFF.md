# Pi 工作台与云控制：系统服务交接

本文对应候选 12；代码和完整依赖以本目录 `RUN_MANIFEST.json` 为准。候选基于 11，修正 systemd WorkingDirectory 的编码并增加真实 systemd-analyze 验证入口。候选尚待 C 复审及 H 的隔离 Linux/systemd 验证，不能据此直接切换现场。Pi 的 user linger 为 no，以下统一采用 root 管理的系统级 unit，进程以 `User=eora` 运行，不依赖用户登录。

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
  --service-home /home/eora --node-dir /absolute/reviewed/node/bin \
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

在候选 12 目录运行 `python3 -B -m unittest test_linux_supervisor -v`，使用临时空映射、随机回环端口和临时状态，检查 supervisor 启动、单实例、端口占用、云初始化失败及原状态重启；不连接现场或 ECS。再运行 `python3 -B -m unittest test_real_workbench_reserve test_four_flow_runner test_render_embedded_unit -v`。这些 Linux 测试仍须 H 在隔离环境实际运行并留存结果；Windows 上的跳过不算通过。

候选 08 的历史 Windows 回归与 E1 Java/H2 加假节点组合位于相邻 `20261208-embedded-systemd-08/` 的 `systemd08-regression.log`、`systemd08-java-stage.log` 和 `systemd08-java-four.log`；不能作为候选 12 已重新完成的证据。09 的定向回归及新的单包解除联测见主任务卡。手动所选链路是允许的相邻边，不保证板端实际转发路径；目的板路由层记录不证明上层应用处理。原五节点 complex multi_flow 含现有固件无法表达的有向过滤，仍不可执行，不能与四节点两流混同。上述验证均不构成实机无线、实际 systemd 开机或现场验收。

停止后重启时，候选 Studio 在 Linux 使用 SO_REUSEADDR 处理自身已关闭连接的 TIME_WAIT；实际已有活跃监听者时立即拒绝，不抢占。若此前旧版监听器未设置复用且无活跃监听者，允许最多70秒等待端口释放，supervisor 的就绪上限为75秒；等待期间不会启动云调度。SO_REUSEADDR 与等待行为仍须 H 在隔离 Linux 实测，不能视作消除了不合作客户端。


## 旧 unknown 的只读预览与受控恢复

不要删除原 SQLite、guard 或历史记录，也不要重投原请求。旧入口和在途操作须事先独立排空；先由 H/C 对照原 state 备份、站点、网关、原 claim 和计划，以及服务器已审计解除的证据。本机只读预览（不显示请求、载荷或凭据）：

```sh
python3 -B /absolute/new/pi-gateway/single_resolution.py --preview /absolute/original/cloud-state/remote-claims.sqlite
```

输出只含 unknown、异常和已有本机审计数量；统计不证明云端解除，也不证明发送结果或外部在途已排空。运行前后保持原 state 与身份；只在最终服务器接口部署并经 C 审核后，才可显式设置 `single_resolution_enabled: true`。查询使用原命令和 claim，服务器核对后返回已审计结果；本机附加独立审计并保留原 unknown。网络失败、服务端旧版、身份不符或未审计均保持阻断。已遗留的 guard marker 不自动删除，须按既有恢复程序核查。

以 service 用户、同样的 HOME 和 PATH 运行环境检查，不接触网络或读取密钥内容：

```sh
env -i HOME=/home/eora PATH=/absolute/reviewed/node/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin /usr/bin/python3 -B /absolute/new/pi-gateway/check_service_environment.py --user eora --home /home/eora --node-dir /absolute/reviewed/node/bin
```

此检查验证系统账户 HOME、Node 和 SSH 命令可启动，以及 SSH 目录与 known_hosts 可读；不验证 SSH 私钥、认证或节点可达。Node 目录须由现场审核后明确填入，不能把本示例路径直接用于生产。候选 12 尚待 Linux 真机隔离验证、完整重启检查及 C 审，不可据此切换现场。


## 旧单包版本的账本迁移（先预览，不在运行中操作）

旧单包 worker 可能从未有 `remote-scenarios.sqlite` 或 `remote-workbench-stage.sqlite`。10 默认拒绝任何缺库启动，不能靠新建空目录、复制数据库或删除记录绕过。全新安装由安装器在其新建空 state 中初始化；已有原 state 只可在 H/C 证明原始版本确实未产生所缺功能库、旧控制者及在途操作已排空、原状态及 WAL 已备份并取得原 remote-control flock 后，使用以下受控迁移。无法证明缺库属于旧版本而非丢失时停止，不创建。

只读预览不启动服务、不改库：

```sh
python3 -B /absolute/new/pi-gateway/legacy_journal_migration.py --state /absolute/original/cloud-state
```

输出必需原单包两库及可选库/WAL 的 SHA 和缺失清单。先由 H/C 保存并审核该清单、原程序版本和外部排空证据；`remote-claims.sqlite`、`remote-executions.sqlite` 缺失、损坏或无法读取时拒绝，绝不创建替代。**仅在审核并批准后**，使用预览输出的完整 inventory_sha256 和已登记的审计引用：

```sh
python3 -B /absolute/new/pi-gateway/legacy_journal_migration.py --state /absolute/original/cloud-state --apply --expected-inventory-sha256 INVENTORY_SHA256 --evidence-ref REVIEW_REFERENCE
```

工具重新取得已有 remote-control 锁并复核清单，先持久记录审计，再仅以独占创建方式补缺失的可选库；原库及 unknown 不改、不重发。审计引用不能代替对旧版本、未决任务、非合作客户端及远端操作的独立确认。迁移会在原 claims 库写入 prepared 状态、原库逻辑摘要和目录身份；中断后启动持续阻断。独立审核未出现外部写入且原锁已取得后，使用相同的原 inventory SHA 和审计引用再次运行同一 apply 以续办；核验已建库身份和原始记录后才写 complete。不会覆盖已有库或重发，任何核验/同步失败仍阻断。阶段历史 resolved_unknown 当前需单独审计恢复，10 不以该字段单独放行。

C 的 09 启动窗口问题在 10 增加本机前置检查；Windows 单元测试和 Java/H2 合成数据结果见主任务卡，真实 supervisor 的负例及迁移 apply 都须 H 在隔离 Linux 运行，尚未现场放行。

H 的只读证据显示原单包两库为 mode 0644；工具不更改其文件模式或归属。运行状态目录本身须由服务用户拥有且不对组和其他用户开放，按原服务要求审查；不得仅因两库为 0644 就视为损坏或擅自改权限。旧版源码与运行目录哈希一致不等于内存字节已独立证明。


## 全新安装：先固定身份

安装器只为自己新建的空 state 记录 prepared；配置好私有 cloud 配置后，由服务用户执行 `python3 -B /absolute/new/pi-gateway/bootstrap_new_state.py --cloud-config /absolute/private/control-settings.json`。demo 模式先按明确的 site/gateway 创建并绑定身份，之后创建空账本；已有原 state 不运行该命令。prepared 或失败时启动拒绝，须审计失败原因，不用新目录代替原状态。安装器绝不自动生成现场凭据。

11 的迁移 guard 在原 claims 库中保存状态、原始库逻辑摘要、状态目录身份和创建库身份；创建库带关联标记，完成后启动会核对标记及目录/文件身份并同步。10 的旧意图 marker 或缺失/损坏 guard 不自动接受，必须独立审核。迁移恢复不证明非合作客户端或远端在途已排空，未决云命令保持原 unknown。


## systemd 路径及真实验证

12 的 `WorkingDirectory=` 输出未加引号的绝对路径，允许路径内部空格；`ExecStart` 的各个参数仍分别引用。为避免 systemd 语法歧义，生成器只接受规范绝对 POSIX 路径及 ASCII 字母、数字、下划线、斜杠、点、连字符和内部空格；控制字符、反斜杠、引号、百分号、美元符号、分号、冒号等拒绝。部署路径须满足该约束，切勿靠修改生成的 unit 绕过。

在独立 Linux 假目录运行：

```sh
python3 -B -m unittest test_render_embedded_unit -v
```

测试使用真实 `systemd-analyze verify` 对含空格的生成 unit 校验，不启动服务、不修改 systemd 配置；也检查恶意字符拒绝。Windows 上该项会跳过，不等于通过。最终实际 unit 仍由负责人在目标主机执行 `systemd-analyze verify /absolute/review/pi-embedded-workbench.service` 并审核服务用户、PATH/HOME和原状态，未审前不要安装/启动。
