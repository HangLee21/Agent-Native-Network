# E1-036 节点 LoRa 下行核查与主机验证

2026-12-02，06 使用全新 `idf-build` 完成目标配置和构建。范围为主仓实际 `firmware/flight_link/mid_baseline/field_agent/idf` 使用的 LoRa worker、LR1121 端口与新主机夹具；不含刷板、串口、现场网关或生产服务切换。

## 核查发现

1. 交接文档认为 role=2 从不接收，但当前 `lref_port_apply()` 已在成功配置后启动 RX，role=2 的 LRN1 成功 TX_DONE 后也调用 `lref_port_listen()`。原 `lora_ref_rx_frames` 只在 role=1 接收到经应用层校验的 LRN1 时递增；role=2 从未递增。因此旧的 role=2 接收计数为零本身不能证明射频聋。这里是对代码与计数证据的纠正，不能反过来证明它在真实空口已能收到下行。
2. role=1 也只把合法 LRN1 记为接收；LRC3 或其他已由电台解码的帧不增加该计数。原文以 role=1 探针对下行计数未增长断定网关未辐射，单靠该计数证据不足；`rx_bad` 原实现还可能将非 LRN1 统计为坏帧，无法作为可靠的空口证据。网关 UDP 因果问题由 E2 单独修复和验证。
3. 原 role=2 收到任意帧即递增 `control_ack_failed`，LRC3 调试逻辑还将 100+reason/200+状态覆盖到 ACK 计数，不能代表发送失败或 TX_DONE；这些观测混淆已去除。另此前 LRN1 开始发送就登记控制命令的 report 锚点，即便后续发送超时也被视为可用；现仅在 TX_DONE 后登记。
4. 原 role=1 检查 `48+20×rows`，会拒绝附带状态/GPS 扩展的合法 LRN1；按 flags 增加各 24/20 字节并验证应用 CRC。只有验证通过的 LRN1 才生成现有接收事件，不把控制帧误送给 LRN1 解码器。
5. `app_main` 的旧 `lrc3_send` 在 `lora_ref_init` 之前注册，随 `fc_init` 清除；它还直接使用路由并返回 0 表示成功，与实际 `fc_send_fn` 的非零成功约定相反。已删除这条无效路径，保留初始化之后唯一注册的队列回调，worker 不直接调用路由。
6. 原主任务 `lora_send_tick` 丢弃 `field_submit` 返回值，队列已接受后即使路由未启动或提交失败也没有对应结果。现在新增 `lora_route_submit_accepted`/`lora_route_submit_failed` 事件，以及 `lora_ref_status` 中尝试/接受/拒绝次数、最后结果与序号；成功仅表示本地路由接受，事件的 `destination_confirmed=false`，不能视为目的端收件。现有 LRA3 仍是入队级回执、序号为 0；事件不携带 LRC3 命令 ID，无法单独保证并发命令的逐条关联。

## 本次行为

- role=1/2 的 `lora_ref_rx_frames` 现在都计入 `lref_port_rx()` 成功解码的帧，时间、RSSI 和 SNR 同步更新；这包括可能后来被应用层拒绝的帧，不等于 LRC3 被接受、业务执行或目的端收到。`rx_bad` 仍包含 IRQ 超时，不可单独证明收包。role=3 的独立 `link_rx_frames` 沿用原逻辑。
- 原上行/回执 TX 均等 TX_DONE 后才重开接收；对超时/驱动失败按既有策略关闭并进入有界恢复，未在 TX 未结束时切换。`control_ack_submitted`、`control_ack_tx_done`、`control_ack_failed` 恢复为发送/完成/失败计数；状态附加 `control_last_reject_reason` 与 LRC3 入队/重复/拒绝/表满计数。`accepted` 仍只表示回调接受入队，不表示业务发送或端点交付。
- 已删除位于 role=3 分支内不可能触发的 `running==2` 死分支；真正 role=2 仍使用其现有的 TX_DONE 后 `listen`。外部角色名称、频率和用户 NVS 配置未更改。
- 端口代码核到 IRQ 引脚 14、RX_DONE/CRC/header/timeout/TX_DONE 掩码、`0xffffff` 连续 RX；470 MHz 的 RF switch 值与随仓 EBytes 参考代码一致。匹配代码和假接口测试不能证明现场引脚、电波或网关时隙正确。
- 当前是项目自定义裸 LoRa 帧及上报间连续接收，不应将其称为 LoRaWAN Class A 协议实现；没有由此验证任何 LoRaWAN 收窗行为。

## 验证和边界

`../20261202-04/host_checks.json` 保存四组命令/退出码/输出：真实 worker 加模拟半双工电台测试（含 LRN1 和 LRA3 不在 TX_DONE 前重入 RX、命令接受/拒绝、非法 CRC、LRA3 超时恢复及失败上行不建锚）；旧 worker 故障恢复夹具加独立兼容 shim；保留用户现有修改的 flight_control 解析/去重测试；真实 port.c 加假 LR11xx/GPIO 验证连续 RX 参数、TX_DONE、RX_DONE、CRC 及 timeout。端口测试链接 vendor 库使用 `--allow-multiple-definition` 并由测试断言所调用的假函数；这些均是主机软件验证。

`app_bridge_test.log` 测试从真实 `app_main.c` 精确提取的队列及状态块、真实 `field_submit`、LRC3 解析器和 source-route，覆盖 0/124/125 字节、队列满、主线程路由拒绝与接受、状态和事件语义。`route_boundary_test.log` 使用真实 source-route 代码在主机内存中验证 0 与 124 字节到目的节点的本地事件，非无线交付。`FC_SEND_PAYLOAD=124`，加 6 字节目的地址为 130，小于 `MID_PAYLOAD=160`；125 字节由 LRC3 队列拒绝。

用户原 `lora_ref.h` 和 `test_flight_control.c` 的修改保留，前后 SHA-256 分别为 `aaf1f431fa084dfaae508c36b72b5c369fd1818b667addadec13f0165858f31` 与 `f6871df82d24393e9781e3fb2fee03e8d81a2296a2acc161f46fa517d751b5d5`。首次沙箱内配置受 MSYS 命名对象和交叉编译器子进程限制失败；`20261202-01/INTERRUPTED.md`、03 trace 和日志保留，04 使用经批准的沙箱外单线程构建。

## 06 交付与审查

`images/mid_edge.bin` 为 980240 字节，SHA-256 `5f0e09559311c4b709525ca01ef5763cb34b34da2a74c58a30ec2a428afca97e`；build_id 为 `mid-lora-ref-v1-12bffa9f72c34af249eb605efbbdc6025162e7d8aeeec062bfa13868c51aa04d`。`RUN_MANIFEST.json`、`build.log` 和 `idf-build/project_description.json` 记录实际全新 `-B` 配置与构建；最小 app 分区空余 76%。05 复用 04 构建目录，只作中间证据。

`DELIVERY_MANIFEST.json` 核对复制镜像与构建输出哈希、build_id、构建目录及主机测试输入；构建期间仅主机测试脚本有后续更新，未参与固件编译，原构建清单保留原样并在交付清单标明差异。`flash_nodes.py` 默认仅自动发现仓库根目录 `BUILD-*/images/mid_edge.bin`，本路径须作为显式镜像参数传入；本任务没有调用烧录脚本。由 C 独立审核，后续实机与服务协调由 M 决定，软件测试不能证明空口或端点收件。
