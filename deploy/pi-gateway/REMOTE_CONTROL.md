# Pi 云端远程发包候选

此功能是单独的显式服务，默认禁用，拓扑上传的免令牌设置不会授权远程控制。服务器负责人完成 M-081 控制后端和受保护入口部署、HTTPS 证书及凭据安全配对后，Pi 才能主动连接。网关角色 ID 从配对配置取得，不能从某个固定节点编号推导；没有已认证的配对文件不启动。树莓派当前未上电，本候选未进行设备或 ECS 验证。

## 安装和配置

新安装按 `README.md` 使用 `install.py --target <新绝对目录>`，它包含 `remote_worker.py` 和独立的 `control-settings.json`、`systemd/pi-gateway-control.service` 草案；不会启用该服务。已有安装不能被安装器覆盖：停止相关进程、备份原程序和状态，按现场负责人审查的升级方式迁移新文件，保留既有 SQLite；不要删除或复制正在使用的状态库。

平台负责人用平台侧 `deploy/remote-control/pair.py` 自动创建两份凭据，通过已核验的 SSH 将网关文件交付本用户 `~/.config/pi-gateway/control-credentials.json`。文件必须由运行账户拥有且仅其可读写；文件中的 site/gateway 是服务器契约绑定身份。接收进程、拓扑上传器、远程控制进程均可独立运行，但使用同一持久私有 `state_dir` 和同一个可信身份；同目录控制进程有互斥锁。

编辑 `control-settings.json`：`server_url` 填实际 HTTPS 根地址，`credentials_file`、`state_dir` 使用绝对路径，`topology_http_port` 指向此 Pi 上真实接收器的回环端口；默认 `capabilities` 是空列表，不领取发包命令。仅在现场确认后启用 `tailscale` 和/或 `lora`。服务器平台还未部署时不能声称可用；仅 mock 允许回环 HTTP。候选两秒间隔处理工作，空队列使用约 20 秒长轮询，服务器无数据/链路中断时继续等待；此功能不等于结果自动重发。

Tailscale 模式 `tailscale.mapping` 指向本机私有 `network.tailnet.v1` 配置，`nodes` 将每个真实节点 MAC 映射至该节点 Pi 的 SSH 别名。别名须事先配置并核对主机密钥；设备的 `tailnet_control.py` 及单 UART owner 必须已验证支持 `send_manual` 合同，负责人确认后才将 `manual_contract_verified` 设为 true，默认 false。节点上报能力除映射外还要求该节点近期只读 info 身份、boot 与真实拓扑一致，active/ESP-NOW、过滤关闭和租约空闲；检查失败或证据超时即不可控。此状态是短时观测，并不保证之后发包成功。接收时验证源 MAC、目的 MAC、boot 和 seq；缺映射则拒绝，不以 02–05 静态表或显示编号猜地址。目的端缓存只有完整同包匹配才报告 received，读不到为 unknown。

LoRa 模式必须设置 `lora.enabled=true`、实际支持下行的本机接收器 HTTP 端口和 `lora.tx_config`（至少实际经确认的 `freq` 与 `rfch`）；该 HTTP 端口须与 `topology_http_port` 相同，确保观测与下行对应同一接收器；不得臆选频点。原 `receive_only.py` 禁止下行，本包另提供显式 `downlink_receiver.py --udp-port <端口> --http-port <端口> --tx-config <私有JSON路径>`，启动前须现场协调停止原接收器、确认 UDP 端口所有者、记录回退；不能同时启动两个接收器竞争 UDP。只在实际确认网关 PULL 路由和源节点新鲜 LRN1 时尝试。网关 TX_ACK 的 accepted/rejected 与目的板收到分别展示；不能以网关接受声称目的收到。LoRa 目标板确认目前缺少完整目的同包身份路径，未观察则 unknown。

用 `python3 remote_worker.py --config <绝对路径/control-settings.json>` 显式启动，或者审查后按 `README.md` 的用户服务方式部署新单元。管理员必须确认 user manager/linger 和重启行为；本包不自行启用服务。日志只输出错误类别，不输出令牌或消息内容。服务器 409、领取响应丢失、进程中断、设备超时或身份不符时不得换 ID 或跨介质重发；本地在途会恢复为 unknown，现场须核实后人工处理。服务端一次性领取后若响应丢失可能保留 claimed，占用该网关队列，需要服务器负责人处理；不能伪称已执行或自动重投。

节点清单来自接收器实际 LRN1 拓扑，每次轮询重算观测年龄，携带真实 observer boot 和报告序号；06–20 等编号没有硬编码，显示编号不是地址，重复编号或无法确认的身份不推测。执行器或节点重启后先等待同 boot 的后续报告递增才能再次标可控；冻结快照随本机单调时钟老化，读取同一报告不会刷新年龄。后台最多并行四个只读节点检查，独立于领取请求；在实际发射前再次核对源、目的和方式。Tailscale 的只读探测返回后重新核查双方年龄、身份及方式，LoRa 的接收器预检后也重新核查节点；任一条件不符则拒绝发射。检查到远端执行之间仍存在调度和网络竞态，并非原子操作。节点状态或拓扑超时后不继续声称可控。服务端无法独立量出本次 poll 的网络滞留时间，因此不能把该机制说成严格跨网时效保证。

当前仅本机模拟：HTTP 控制合同、模拟 UDP LoRa 请求/TX_FREQ、Tailscale 单 owner 假回复、同包缓存与重复/中断行为。真正 Tailscale/LoRa 发送、设备身份、无线收件、用户服务开机和服务器部署均待 C/H 验证；服务器和页面的逐节点联动也需与 E1/D 最终冻结版本联合验证。
