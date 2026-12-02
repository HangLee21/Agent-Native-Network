# 交接文档：LoRa 下行控制（LRC3）不通 —— 现状、证据与修复建议

> 面向接管修改的同事/agent。本文自包含：背景、硬件、软件、已做的实验、
> 结论、需要改的具体位置、以及如何验证。
>
> 更新时间：2026-12-02
> 仓库：`D:\Multi-Agent Network`，分支 `codex/baseline-reproduction-20261023`

---

## 1. 一句话问题

**网关通过 470 MHz 下发的 LRC3 控制帧，节点收不到，因此无法让节点发起业务包。**

拆开看是**两个独立缺陷**，两个都要修：

| # | 缺陷 | 证据强度 |
|---|---|---|
| **A** | 节点在 `role=tx`（只发上报）时**根本不接收**，两次上行之间收不到任何帧 | **已确证** |
| **B** | 网关（E870-L）**没有把 PULL_RESP 辐射到空中**，也不回 PULL_ACK | **已确证（空中探针法）** |

只修 A 不够（网关没发），只修 B 也不够（节点没在听）。

---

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
| `role=2` tx | **只上报**，每 10 秒发一帧 LRN1 | 发完不回接收，**聋的** |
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

### 2.4 LRC3 下发格式（网关 → 节点，48 字节头 + payload + 4 CRC）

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
  idf/main/app_main.c        命令分发、路由、业务包、LRC3 回调用 lrc3_send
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
python tools\mid_baseline\fleet\flash_nodes.py --only eora-air-02 <包含 images\mid_edge.bin 的目录>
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

### 5.1 节点接收能力正常（关键对照）

把 03 设为 `role=rx`（470.5 常驻接收），02 正常发上行：

```
lora_ref_rx_frames = 122
lora_ref_last_rx_ms = 非 0
rx_rssi = -31 dBm, rx_snr = 14
```

**LR1121 的 470M 接收通路、天线、参数都正常。**

### 5.2 role=tx 下收不到任何帧

同一块板（02）在 `role=tx`：

```
skipped            = 0        (lref_port_listen / lref_port_switch 都返回成功)
rx_bad             = 0
lora_ref_rx_frames = 0
lora_ref_last_rx_ms= 0
attempted = 14, submitted = 14   (上行正常)
```

**即使同一空域里有别的节点在发上行，它也一帧都收不到。**

### 5.3 网关没有辐射下行

把 02、04 都设 `role=off`，确认空中静默（探针 03 的计数 15 秒不变），
然后通过 Studio 连续提交 **10 条下行**：

```
BEFORE  rx_frames=10  rx_bad=3  last_rx=77766
AFTER   rx_frames=10  rx_bad=3  last_rx=77766     ← 完全不变
```

**这 10 条下行没有产生任何射频。**

### 5.4 网关从不回 PULL_ACK

接收器里新增 `pull_acks` 计数（Semtech UDP type=4）：

```
上行正常（frames=8）、持续 40 秒，pull_acks 始终 = 0
```

按协议网关必须回 PULL_ACK。不回 → 说明它没有接受我们的下行控制报文。

### 5.5 已排除的项

| 怀疑 | 排除方式 |
|---|---|
| 服务器地址/端口错 | 截图确认 `192.168.137.10:1680` |
| 网关 ID 错 | 截图确认 `a4f00fe57b83000` |
| 频段不含 470.5 | CN470 中心 470.6/471.4，470.5 是信道 1（DR5=SF7BW125） |
| LRC3 布局/CRC 错 | 网关 `<4sBBH6sHIIQI6sBB>` 与固件逐字节核对一致 |
| 回调未注册 | 已注册 `lrc3_send`（`fc_set_send_handler`） |
| IQ 极性 | txpk 已显式 `"ipol": false` |
| 周期未发 PULL_DATA | 已每 10 秒发送，格式正确 |
| `tmst` | 已移除（网关时钟是 1970，绝对时间戳无意义） |

---

## 6. 当前代码状态

### 6.1 已保留的修复（有效）

| 提交 | 内容 |
|---|---|
| `f98a262` | 注册 `lrc3_send` 发送回调（之前 `send_fn` 为空，命令被受理却不发包） |
| `b487420` | role=2 发完上行后回到接收（位置在 tx_done 之后） |
| `e517eb3` | 网关补 PULL_DATA 保活（之前完全没有） |
| `9a2f181` | role=2 收到的字节计入 `rx_bad`（建立可观测性） |
| `a968522` | 网关撤掉 `tmst`、加 `ncrc`；角色接收计数 |
| `2dc8d4b` | role=2 改用 `lref_port_switch(&e.config)`（**仍然收不到**） |

> ⚠️ `4bc9234` 是**错误改动**（在 `lref_port_tx` 返回后立刻 listen，等于掐掉正在进行的发射），
> 已回退，**不要重复**。

### 6.2 固件的可观测计数（都已通过 `lora_ref_status` 暴露）

| 字段 | 含义 |
|---|---|
| `lora_ref_rx_frames` | 成功接收的 LoRa 帧数（**唯一可信的接收判据**） |
| `lora_ref_last_rx_ms` | 最后一次接收时刻（0 = 从未） |
| `rx_bad` | `lref_port_rx` 返回 -2 的次数（CRC/头错**或接收超时**，不能证明收到了） |
| `skipped` | role=2 里 listen/switch 失败次数（当前被借用） |
| `control_ack_submitted` | LRA3 回执发送成功次数 |
| `control_ack_failed` | 拒绝时被置为 `100 + 原因码` |
| `fc_last_reason()` | 原因码：1 头/CRC、3 boot、4 锚点、5 重复、6 表满、7 回调拒绝 |
| `lrn1_tx_rows/first/len` | 上行帧的实际行数、首行 MAC、长度 |

---

## 7. 建议的修改方案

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

这与 LoRaWAN Class A 终端一致；`role=3`（2.4G LoRa 链路）保持现状不启用。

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
没变化就是网关没发。

---

## 8. 验证手册（照做即可）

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
| `firmware/flight_link/mid_baseline/field_agent/idf/main/app_main.c` | 命令分发、`lrc3_send` 回调、路由提交 |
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
