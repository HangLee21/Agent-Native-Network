# 交接文档：LoRa 下行控制（LRC3）不通 —— 现状、证据与修复建议

> 面向接管修改的同事/agent。本文自包含：背景、硬件、软件、已做的实验、
> 结论、需要改的具体位置、以及如何验证。
>
> 更新时间：2026-12-02
> 仓库：`D:\Multi-Agent Network`，分支 `codex/baseline-reproduction-20261023`

---

## 2026-12-02 晚间实测 · E870 下行频率

现用 E870-L470LG11-S（FW-9252-0-10）在链 0 拒绝 470.5、484.1 和 492.9 MHz，在 500.5 MHz 返回调度成功。同一台 03 使用同一组调制参数，五次 status 均未取得板端回执；470.5 MHz 改用链 1 时等待超时。下表来源可按命令 ID 查验。[实测记录](../simulation/results/20261202-M071-e870-downlink/SOURCE.json)

03 的实际收发配置为 470.5 MHz。400TB 的 Sub-GHz 规格上限为 493 MHz。500.5 MHz 只用于判别网关的调度行为，不能作为这批板的部署配置。末次快照中网关 PULL/ACK 为 44/44，02、03、04 都有新报告。请求的射频参数由接收器在构造发往网关的 UDP 报文时记录，网关回执和节点回执分别判定。本轮没有独立射频接收机测量，也没有测出整个允许发射区间。[400TB 规格](https://www.ebyte.com/product/2472.html)

接收器现支持 `--tx-config <JSON文件>` 或环境变量 `LORA_TX_CONFIG`。配置中的 `freq` 单位为 MHz，`rfch` 指网关发射链；优先使用经现场证实与目标节点相容的配置。更换启动配置需重启接收器，并由拓扑接口核对已加载的值。对本台网关，下行收件仍待解决。向厂商核实的具体问题为：**FW-9252-0-10 的 CN470 模式，两条链各自的 TX 开关与频率上下限是什么？能否通过受支持的配置让链 0 在 470.5 MHz 发射，同时维持原有八路上行？** 如支持，按厂商途径配置后，用同一 status 的匹配节点回执验收。

## 1. 复核结论（2026-12-02，M-068）

现场曾经发起业务指令后看不到目标收到的回执。下行要分别核对三件事：网关的 UDP 下行通道是否可用，目标板是否成功解出控制帧，目的节点是否收到最终业务载荷。第 5 节保留当时的观察值。

- 标准 Semtech UDP 中，网关从下行套接字发 `PULL_DATA`，服务器回 `PULL_ACK`。服务器随后对该端点发 `PULL_RESP`，网关回带同一 token 的 `TX_ACK`。[协议原文 §5–6](https://github.com/Lora-net/packet_forwarder/blob/master/PROTOCOL.TXT)
- 旧服务器向上行来源反向发保活，且任何 UDP 报文都可能覆盖下行目的端口；实际入口还会漏处理 LRA3。所以下行报文提交、网关确认、节点回执和最终目的收件要分层看。
- 旧固件在 `role=tx` 的上报 TX_DONE 后已有 listen 调用，但这一角色不更新 `lora_ref_rx_frames`；旧探针主要统计通过旧格式校验的 LRN1。历史零计数无法判断特定 LRC3 有没有被辐射。可靠的空口证据是匹配命令身份和内容的解码记录。
- LRC3 的固定头为 44 字节，末尾另有 4 字节 CRC32。无载荷时整帧才是 48 字节。`tmst` 为集中器的 32 位微秒计数；是否同步 NTP 不决定能否定时发射。

- 实机复测（仅握手）：2026-12-02 对 8780 完成授权重启，观察到 E870-L v2 自 192.168.137.11:63300 发起 PULL。约 24 s 内 PULL_DATA / 成功回送 PULL_ACK 各从 3 增至 5，LRN1 从 4 增至 10。没有发送控制或业务指令。见[修复和实测记录](../simulation/results/20261202-M068-lora-downlink/REPORT.md)。

## 2. 系统背景

### 2.1 三层架构

```
感知/控制层：网关 ──470MHz LoRa──► 节点（ESP32 + LR1121）
数据层    ：节点之间 ──470M 上行 LRN1──► 网关 ──UDP 1680──► PC 接收器
                     └─ ESP-NOW / WiFi 网卡（2.4G）作为节点间数据面
界面层    ：PC 接收器 8780 / Studio 8794 → 前端 Vue
```

### 2.2 关键角色划分（固件内）

| 角色 | 含义 | 当前问题 |
|---|---|---|
| `role=0` off | 电台关闭 | — |
| `role=1` rx | **只接收**，常驻 470.5 MHz | 接收正常 |
| `role=2` tx | 监听控制帧，间歇发送 LRN1 与控制回执 | 修复收包计数；新版实机接收待验 |
| `role=3` link | 2.4G LoRa 当链路层 | 保留代码但不启用 |

### 2.3 LRN1 上报格式（节点 → 网关）

```
44 字节头 + N×20 字节邻居行 + 可选 24 字节状态块 + 可选 20 字节 GPS + 4 字节 CRC32
头：magic "LRN1" | 44 | 20 | flags | rows | 自身 MAC(6) | boot(4) | report_seq(4)
    | snapshot_ms(8) | group(4) | total_rows | node_number | period_ms(4) | tx_delay(4)
状态块：reset_reason | supply_mv(2) | die_temp | heap | queue | tx_drops | routes
       | power | sf | faults | pi_flags | pi_cpu_temp | pi_load | pi_mem(2)
       | wifi_rssi | serial_err | battery | wifi_channel | host_wifi_suffix(4)
```

### 2.4 LRC3 下发格式（网关 → 节点，44 字节头 + payload + 4 字节 CRC32）

```
"LRC3" | ver=1 | op=3 | len(2) | 目标 MAC(6) | 保留(2)=0 | boot(4) | report_seq(4)
| cmd_id(8) | ttl(4) | dst(6) | payload_len | 0 | payload…
```

节点侧解析在 `lora_ref/flight_control.c : fc_receive_send()`。

---

## 3. 硬件清单

### 3.1 节点（5 台，2/3/4 在线）

| 编号 | MAC（ESP-NOW） | 主机 | 备注 |
|---|---|---|---|
| 1 | `90:da:72:48:a4:f8` | — | 离线 |
| 2 | `90:da:72:48:a5:cc` | eora-air-02 | 主测试节点 |
| 3 | `90:da:72:48:a4:e0` | eora-air-03 | 常被用作"空中探针" |
| 4 | `90:da:72:48:a5:20` | eora-air-04 | — |
| 5 | `90:da:72:48:a5:44` | — | 离线 |

每台 = 树莓派 4B + **EoRa-HUB-400TB**（ESP32-S3FH4R2 + **LR1121** 双频射频）

- 串口：`/dev/ttyUSB0`（CH340，`/dev/serial/by-id/usb-1a86_USB_Serial-if00-port0`），**460800 波特**
- 470M 上行：470.5 MHz / SF7 / BW125 / CR4-5 / +15 dBm / 10 秒周期
- 2.4G 链路：ESP-NOW（板载）+ USB WiFi 网卡（MT7612U，IBSS `eora-mesh` ch1，10.42.0.2/3/4）

### 3.2 网关（E870-L470LG11-S，亿佰特）

| 项 | 值 |
|---|---|
| 型号 | E870-L470LG11-S（CN470 LoRaWAN 网关，2 射频 + 8 解调） |
| 内网地址 | **192.168.137.11**（PC 直连网口 192.168.137.10/24） |
| MAC / EUI | `A4:F0:0F:E5:7B:83` / `a4f00fe57b830000` |
| Web 管理 | `http://192.168.137.11/`，默认 **admin/admin** |
| 固件版本 | FW-9252-0-10 |
| 服务器地址:端口 | `192.168.137.10:1680` ✅ |
| 地区频段 | CN470，中心频率1 `470600000`、中心频率2 `471400000` |
| 当前时间 | **1970-01-01**（NTP 未同步，DNS 指向 192.168.137.10） |

> Web 登录接口（脚本可用）：`POST /loginsubmit.json`
> body = `HMAC_SHA1(key=密码, msg=用户名 + RAND_KEY)` 的**小写十六进制**
> `RAND_KEY` 从 `/login.js` 获取（当前为 `xD4pOkwW`），成功返回 20 字符 token。

---

## 4. 软件与工具链

### 4.1 固件

```
firmware/flight_link/mid_baseline/field_agent/
  idf/main/app_main.c        命令分发、路由、业务包；LRC3 经 lora_send_enqueue 交主任务 lora_send_tick
  lora_ref/runtime.c         worker：role 分支、上行发送、接收、状态暴露
  lora_ref/port.c            LR1121 端口层：switch / listen / rx / tx / tx_done
  lora_ref/flight_control.c  LRC2/LRC3 解析、LRA2/LRA3 回执、reject 原因码
  lrn1_frame.c               LRN1 组帧
  neighbors.c               邻居表
```

### 4.2 编译

```powershell
$idf   = (Resolve-Path '.local\espnow\E1-015\sdk\esp-idf-v5.5.1').Path
$tools = (Resolve-Path '.local\espnow\E1-015\tools\tools').Path
$pyEnv = (Resolve-Path '.local\espnow\E1-015\tools\python_env\idf5.5_py3.11_env').Path
$env:IDF_PATH=$idf; $env:IDF_TOOLS_PATH=(Resolve-Path '.local\espnow\E1-015\tools').Path
$env:IDF_PYTHON_ENV_PATH=$pyEnv; $env:ESP_ROM_ELF_DIR="$tools\esp-rom-elfs\20241011"
$env:PATH = @("$tools\xtensa-esp-elf\esp-14.2.0_20241119\xtensa-esp-elf\bin",
  "$tools\esp32ulp-elf\2.38_20240113\esp32ulp-elf\bin","$tools\cmake\3.30.2\bin",
  "$tools\ninja\1.12.1","$pyEnv\Scripts",$env:PATH) -join ';'
& "$pyEnv\Scripts\python.exe" "$idf\tools\idf.py" -C 'firmware\flight_link\mid_baseline\field_agent\idf' build
```

### 4.3 刷机

```powershell
python tools\mid_baseline\fleet\flash_nodes.py --only eora-air-02 <指向 images\mid_edge.bin 文件的完整路径>
```

> 刷机会 stop/start `node_reader`，**打开串口会让 ESP32 复位**，RAM 计数清零。

### 4.4 运行中的服务（PC）

| 服务 | 端口 | 启动命令 |
|---|---|---|
| 网关接收器 | UDP **1680** / HTTP **8780** | `python -m tools.mid_baseline.gateway_probe.topology_server --udp-port 1680 --port 8780 --labels .local\mid\pi\labels.json` |
| Studio 后端 | **8794** | `python -m tools.mobile_gateway.studio --host 0.0.0.0 --port 8794 --pc-port 8791 --output <空目录> --gateway-mode legacy_local --topology-port 8780` |
| 前端 | **10518** | `cd frontend; npx vite --port 10518` |

### 4.5 节点侧（树莓派）

- `node_reader.service` 独占串口，负责：日志、每 3 秒上报 WiFi 邻居、
  每 5 秒把 `lora_ref_status` 写入 `/home/eora/eora/logs/lora_status.jsonl`
- 节点调试脚本：`pi_node_probe.py`（`Node(...).ask(cmd, extra={...})`）
- 部署补丁：`tools/mid_baseline/fleet/pi_reader_add_wifi.py`、`pi_reader_add_records.py`

---

## 5. 已确证的实验与证据

### 5.1 接收角色曾解出上报帧（历史对照）

把 03 设为 `role=rx`（470.5 常驻接收），02 正常发上行：

```
lora_ref_rx_frames = 122
lora_ref_last_rx_ms = 非 0
rx_rssi = -31 dBm, rx_snr = 14
```

**LR1121 的 470M 接收通路、天线、参数都正常。**

### 5.2 旧 role=tx 的接收计数为零

同一块板（02）在 `role=tx`：

```
skipped            = 0        (lref_port_listen / lref_port_switch 都返回成功)
rx_bad             = 0
lora_ref_rx_frames = 0
lora_ref_last_rx_ms= 0
attempted = 14, submitted = 14   (上行正常)
```

该版本的 role=tx 不更新这两个接收指标；这组记录能确认上行提交，无法从中判断是否解出过下行。

### 5.3 历史空中探针未观察到计数变化

把 02、04 都设 `role=off`，确认空中静默（探针 03 的计数 15 秒不变），
然后通过 Studio 连续提交 **10 条下行**：

```
BEFORE  rx_frames=10  rx_bad=3  last_rx=77766
AFTER   rx_frames=10  rx_bad=3  last_rx=77766     ← 完全不变
```

十次尝试均未观察到这几个旧计数变化；探针的帧过滤和服务器的 UDP 路由均会影响这一现象。

### 5.4 旧服务的反向 PULL_ACK 计数

接收器里新增 `pull_acks` 计数（Semtech UDP type=4）：

```
上行正常（frames=8）、持续 40 秒，pull_acks 始终 = 0
```

服务器负责回 PULL_ACK。此处观察的是错误方向，无法据此判定下行通路是否建立。

### 5.5 当时检查过的设置

| 怀疑 | 排除方式 |
|---|---|
| 服务器地址/端口错 | 截图确认 `192.168.137.10:1680` |
| 网关 ID 错 | 截图确认 `a4f00fe57b83000` |
| 频段不含 470.5 | CN470 中心 470.6/471.4，470.5 是信道 1（DR5=SF7BW125） |
| LRC3 布局/CRC 错 | 网关 `<4sBBH6sHIIQI6sBB>` 与固件逐字节核对一致 |
| 回调注册 | 旧代码的提前注册被初始化清空，真正生效的是队列创建后的 lora_send_enqueue |
| IQ 极性 | txpk 已显式 `"ipol": false` |
| 下行握手 | 旧实现误由 PC 主动发 PULL_DATA。应核对网关发起的 PULL 与 PC 回送的 ACK。 |
| `tmst` | 此实现选即时发送。定时模式依赖同一集中器的计数和新鲜排程窗口，与日历时间独立。 |

---

## 6. 修复前的代码和计数（历史版本 42045fe）

### 6.1 相关历史提交

| 提交 | 内容 |
|---|---|
| `f98a262` | 注册 `lrc3_send` 发送回调（之前 `send_fn` 为空，命令被受理却不发包） |
| `b487420` | role=2 发完上行后回到接收（位置在 tx_done 之后） |
| `e517eb3` | 当时尝试由 PC 主动发 PULL_DATA，此方向已纠正。 |
| `9a2f181` | role=2 收到的字节计入 `rx_bad`（建立可观测性） |
| `a968522` | 网关撤掉 `tmst`、加 `ncrc`；角色接收计数 |
| `2dc8d4b` | role=2 改用 `lref_port_switch(&e.config)`（**仍然收不到**） |

> ⚠️ `4bc9234` 是**错误改动**（在 `lref_port_tx` 返回后立刻 listen，等于掐掉正在进行的发射），
> 已回退，**不要重复**。

### 6.2 固件的可观测计数（都已通过 `lora_ref_status` 暴露）

| 字段 | 含义 |
|---|---|
| `lora_ref_rx_frames` | 旧版只计通过探针格式检查的特定上报，role=tx 不更新。需结合固件版本解读。 |
| `lora_ref_last_rx_ms` | 最后一次接收时刻（0 = 从未） |
| `rx_bad` | `lref_port_rx` 返回 -2 的次数（CRC/头错**或接收超时**，不能证明收到了） |
| `skipped` | role=2 里 listen/switch 失败次数（当前被借用） |
| `control_ack_submitted` | LRA3 回执发送成功次数 |
| `control_ack_failed` | 拒绝时被置为 `100 + 原因码` |
| `fc_last_reason()` | 原因码：1 头/CRC、3 boot、4 锚点、5 重复、6 表满、7 回调拒绝 |
| `lrn1_tx_rows/first/len` | 上行帧的实际行数、首行 MAC、长度 |

---

## 7. 交接时的候选方案（历史假设，以第 1 节和修复报告为准）

### 7.1 缺陷 A：改成"常驻接收 + 定时发射"的单一角色

**不要再用 role=1（只收）与 role=2（只发）互斥切换** —— 切换后接收失效，
且 `listen()`/`switch()` 都返回成功但射频聋，说明这条路径本身有问题。

建议把 `lora_ref/runtime.c` 的 worker 改为：

```
循环：
  1. 若当前不在 RX，则进入 RX（470.5 MHz）
  2. 每轮轮询 lref_port_rx()
     - 收到 LRC3 → fc_receive_send → 回 LRA3 → 回到 RX
     - 收到其它 → 丢弃
  3. 若到了上报时刻（period）：
     set_standby → lref_port_tx(LRN1) → 等 tx_done → 立刻回到 RX
  4. 任何 SPI/超时错误 → 走现有 recovery
```

这是自定义的半双工常驻接收模式；`role=3`（2.4G LoRa 链路）保持现状不启用。

**验收标准**：`role` 固定为一个值时，
- `attempted/submitted` 持续增长（上行正常）
- `lora_ref_rx_frames` 在收到下行时增长（接收正常）

### 7.2 缺陷 B：让网关真正发射 PULL_RESP

按优先级尝试：

1. **用最近一次上行的 `tmst` 回填**（而不是 `imme`）。
   接收器已经从 PUSH_DATA 里解析到 `tmst`，把它 + 一个偏移（例如 +2000000 µs）
   填进 txpk 的 `tmst`，并把 `imme` 置 false。
   很多 packet forwarder 只接受**与最近上行对齐**的排程下行。
2. **确认网关是否需要一个"下行信道"登记**。
   CN470 下 LoRaWAN 通常只用 470.3/470.5/470.7/470.9 等，
   如果网关只允许特定信道下行，需要把 `freq` 改成它登记的信道。
3. **检查网关是否需要先收到合法的 LoRaWAN 上行**才会打开 TX 通道。
   如果它把我们的 LRN1 当成"非 LoRaWAN 帧"丢弃却仍然转发给我们，
   TX 通道可能一直处于未激活状态。
4. 若以上都不行，考虑把网关切成 **透传 / 自定义 Packet Forwarder** 模式
   （若固件支持），或改用支持裸透传的网关。

**验收标准（不需要节点配合）**：
把 03 设为 `role=rx` 当空中探针，提交 1 条下行，
03 的 `lora_ref_rx_frames`（或 `rx_bad`）必须发生变化。
旧计数没有变化时，仍需检查是否实际从正确的下行端口送出 PULL_RESP、对应 TX_ACK 的结果以及探针对 LRC3 的解码口径。

---

## 8. 历史现场命令（8.2 会复位设备，8.3 会发送真实业务指令）

### 8.1 看节点状态（不占串口）

```powershell
ssh eora@100.67.128.60 "python3 -c `"import json;d=json.loads(open('/home/eora/eora/logs/lora_status.jsonl').read().strip().splitlines()[-1]);print({k:d.get(k) for k in ('lora_ref_rx_frames','lora_ref_last_rx_ms','rx_bad','attempted','submitted')})`""
```

### 8.2 让某台节点当空中探针

```python
# 在对应树莓派上
from pi_node_probe import Node, candidate_ports
n = Node(candidate_ports()[0])
n.ask("lora_ref_config", extra={"role":"rx","frequency_hz":470500000,"sf":7,"bandwidth_hz":125000})
n.close()
```

> 注意：打开串口会让板子复位，配置在本次运行有效；若要长期保持，
> 需要改 `node_reader` 让它周期性下发该配置。

### 8.3 提交一条下行

```powershell
curl.exe -s -X POST http://127.0.0.1:8794/api/v1/inject `
  -H "Origin: http://127.0.0.1:8794" -H "Host: 127.0.0.1:8794" `
  -H "Content-Type: application/json" `
  -d "{\"origin\":\"90:da:72:48:a5:cc\",\"dst\":\"90:da:72:48:a5:20\",\"payload_hex\":\"cafe0001\",\"request_id\":\"probe-000001\"}"
```

> `request_id` 必须 8~64 位字母数字/`_`/`-`。

### 8.4 看网关侧是否发了

```powershell
(Invoke-WebRequest 'http://127.0.0.1:8780/api/v1/lora/topology').Content | ConvertFrom-Json | Select-Object -ExpandProperty receiver | Select pull_acks,frames,state
```

---

## 9. 踩过的坑（务必先读）

| 坑 | 说明 |
|---|---|
| **串口一开就复位** | `pi_node_probe` 打开端口会让 ESP32 复位，RAM 计数清零；因此**不要靠开串口来读计数**，用树莓派的 5 秒轮询日志 |
| `lref_port_tx` 只启动发射 | 返回 0 不代表发完，必须等 `lref_port_tx_done()`；在它之前切走射频会**掐掉上行** |
| `rx_bad` 不可信 | `lref_port_rx` 把 CRC/头错**和接收超时**都返回 -2，慢速增长可能只是超时 |
| `control_ack_failed` 不可信 | 它有多个累加来源，曾被我误读为"收到帧被拒" |
| 只有 `lora_ref_rx_frames` 可信 | 它只在真正解码出一帧时增加 |
| 网关时间是 1970 | `tmst` 不能填本机 epoch，否则排程被拒 |
| `flash_nodes.py` 会重启 reader | 等于复位板子，刷机后计数从零开始 |
| 前端 `--emit` 会覆盖同 MAC 记录 | 模拟器用的就是真机 MAC，演示前先停真机 |

---

## 10. 相关文件索引

| 路径 | 作用 |
|---|---|
| `firmware/flight_link/mid_baseline/field_agent/lora_ref/runtime.c` | **worker 主循环、role 分支（缺陷 A 在这里改）** |
| `firmware/flight_link/mid_baseline/field_agent/lora_ref/port.c` | LR1121 端口层：switch/listen/rx/tx/tx_done |
| `firmware/flight_link/mid_baseline/field_agent/lora_ref/flight_control.c` | LRC3 解析与回执、拒绝原因码 |
| `firmware/flight_link/mid_baseline/field_agent/idf/main/app_main.c` | 命令分发、LRC3 入队和主任务路由提交 |
| `tools/mid_baseline/gateway_probe/topology_server.py` | **PULL_RESP / PULL_DATA / txpk（缺陷 B 在这里改）** |
| `tools/mobile_gateway/inject.py` | Studio → 网关的命令转发 |
| `/home/eora/eora/node_reader.py` | 树莓派侧：状态轮询、WiFi 邻居上报、记录推送 |
| `docs/INCIDENT_LRC3_DOWNLINK_20261201.md` | 更详细的排查日志（按时间顺序） |

---

## 11. 其它已完成、与本文无关的部分（避免误改）

- 前端：发包浮窗、链路来源图例（ESP-NOW / WiFi）、未上线节点过滤
- 网关：WiFi MAC → 节点身份折叠、`host_wifi_suffix` 持久化（NVS）
- 模拟：`simulation/mobility/`（三个移动场景 + 指定链路播放器 `play.py`）
- 前端演示页：`frontend/mobility.html`（**仅本地，未进入生产构建**）
- 业务记录：`/api/v1/records` 入库、逐跳还原、本地注入落库

---

## 14. 旧网关 RHF2S008 的射频配置（从存档 global_conf 复原）

来源：`simulation/results/20261113-H019-gateway-inventory/global_conf_cn470_ch00_07.json`
与 `simulation/results/20261113-H019-gateway-eora-link/local_conf_active.json`

```
网关：RHF2S008（RisingHF 8 信道室外 LoRaWAN 网关，SX1301 + 2×SX1255）
EUI ：b827ebFFFE32e2c1（树莓派 CM，由 MAC b8:27:eb:32:e2:c1 生成）
服务器：192.168.137.10  端口 上行 1680 / 下行 1680
转发策略：forward_crc_valid=true, forward_crc_error=true, forward_crc_disabled=true
        （连 CRC 错帧和非 LoRaWAN 帧都转发 —— 这是我们的 LRN1 能被收到的原因）
```

### 上行（8 个解调信道）

| 信道 | 射频 | IF 偏移 | 实际频率 |
|---|---|---|---|
| chan_multiSF_4 | radio_0 (470.6) | −300 kHz | **470.3 MHz** |
| chan_multiSF_5 | radio_0 | −100 kHz | **470.5 MHz** ← 我们用这个 |
| chan_multiSF_6 | radio_0 | +100 kHz | **470.7 MHz** |
| chan_multiSF_7 | radio_0 | +300 kHz | **470.9 MHz** |
| chan_multiSF_0 | radio_1 (471.4) | −300 kHz | **471.1 MHz** |
| chan_multiSF_1 | radio_1 | −100 kHz | **471.3 MHz** |
| chan_multiSF_2 | radio_1 | +100 kHz | **471.5 MHz** |
| chan_multiSF_3 | radio_1 | +300 kHz | **471.7 MHz** |

`chan_Lora_std`（250 kHz）与 `chan_FSK` 均为 `enable:false`。

### 下行（发送）

```json
"radio_0": { "freq": 470600000, "tx_enable": true,
             "tx_freq_min": 470000000, "tx_freq_max": 510000000 }
"radio_1": { "freq": 471400000, "tx_enable": false }
```

- **只有 radio_0 具备发射能力**，可用频率 470–510 MHz
- SX1301 是**一条串行 TX 链**：同一时刻只能发一个下行，半双工
- 具体频点在每个 `txpk.freq` 里指定，只要落在 470–510 内即可，
  因此 **470.5 MHz 完全可发**
- 发射功率由 `tx_lut_0..15` 查表，最高 +25 dBm

### 与新网关的对比

| | RHF2S008（旧） | E870-L470LG11-S（新） |
|---|---|---|
| 上行信道 | 470.3 / 470.5 / 470.7 / 470.9 / 471.1 / 471.3 / 471.5 / 471.7 | 中心 470.6 / 471.4，同构 |
| 下行 | radio_0 单链，470–510，**明确 tx_enable=true** | **实测零发射、不回 PULL_ACK** |
| 帧宽容度 | CRC 错帧、非 LoRaWAN 帧都转发 | LoRaWAN 校验更严 |
| 服务器端口 | 上行 1680 / 下行 1680 | 单一端口 1680 |

**两个网关的信道布局一致**，所以 470.5 MHz 在两边都合法。
旧网关明确具备下行能力，新网关至今未发出过任何下行 ——
如果 RHF2S008 仍在手上，它应当是验证 LRC3 下行的首选设备。
