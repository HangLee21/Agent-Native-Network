# LRC3 网关下行无法触发节点发包（未解决）

> 状态：**已定位到失败环节，尚未修复**
> 记录时间：2026-12-01 晚
> 影响：网关无法通过 470M 让节点发起业务包，前端"发包并追踪"永远显示"未观测到到达"

---

## 一、一句话结论

**LRC3 下行帧完整到达节点（无线电层 CRC 正确），但在 `fc_receive_send()` 的协议校验中被拒绝，
而该函数拒绝时既不回执、也不留任何日志，因此表现为"发不通且查不到原因"。**

---

## 二、现象

```
前端：选源节点 → 目的节点 → 发送并追踪
      → 状态停在 "未观测到到达"
      → 数据库只有本机的 source_admitted（source=pc_injection）
      → 节点从未产生 source_submitted / destination_received
```

---

## 三、关键证据链（按时间顺序）

| 观测 | 数值 | 含义 |
|---|---|---|
| 节点上行 | `lrn1_tx_rows=4, len=128`，每 10 秒一次 | 470M 发射正常 |
| 网关收到上行 | 三台 age 5~10 秒 | 上行链路正常 |
| 下行请求 | `accepted=true, state=sent` | 网关已把 LRC3 交给 E870-L |
| **`rx_bad`（电波层 CRC/头错误）** | **0** | 收到的东西没有损坏 |
| **`control_ack_failed`（解析成功的帧数）** | **21 → 24 → 25 持续增长** | **帧确实一直到达并解析成功** |
| **`control_ack_submitted`（回执已发）** | **始终 0** | **没有任何一帧通过协议校验** |

结论：帧到了，被校验拒了。

---

## 四、测量方法（可复现，不占串口）

### 4.1 固件侧计数器

`lora_ref/runtime.c` 的 role=2 接收分支：

```c
int received = lref_port_rx(incoming, &incoming_len, &rssi, &snr);
if (received==-2) __atomic_fetch_add(&rx_bad, 1, __ATOMIC_RELAXED);            /* 电波层错误 */
if (received==1)  __atomic_fetch_add(&control_ack_failed, 1, __ATOMIC_RELAXED); /* 解析成功（借用该计数器） */
```

> 注意：`control_ack_failed` 在 role=2 里被复用为"解析成功帧数"，语义上不严谨，
> 修复时应换成独立计数器。

### 4.2 树莓派侧采集

`node_reader.py` 每 5 秒发一次 `lora_ref_status`，把结果追加到：

```
/home/eora/eora/logs/lora_status.jsonl
```

读取：

```bash
ssh eora@<pi> "tail -3 /home/eora/eora/logs/lora_status.jsonl"
```

### 4.3 触发一次下行

```powershell
curl.exe -s -X POST http://127.0.0.1:8794/api/v1/inject `
  -H 'Origin: http://127.0.0.1:8794' -H 'Host: 127.0.0.1:8794' `
  -H 'Content-Type: application/json' `
  -d '{"origin":"<源MAC>","dst":"<目的MAC>","payload_hex":"cafe0001","request_id":"probe-00001"}'
```

---

## 五、已排除的原因

| 怀疑 | 排除依据 |
|---|---|
| 前端没发请求 | Studio 日志显示请求到达 |
| Studio 没转发网关 | `/api/v1/lora/command` 返回 `state=sent` |
| 网关没发到空中 | `rx_bad=0` + 解析计数在涨 → 帧到了 |
| LRC3 字段布局错位 | 网关 `<4sBBH6sHIIQI6sBB>` 与固件逐字节核对一致 |
| CRC 算法不同 | 两侧都是标准 CRC32（0xEDB88320 反射） |
| 节点没在接收 | 发完上行会 `lref_port_listen()`（本次修复） |
| PULL_DATA 缺失 | 本次补上（每 10 秒一次） |

---

## 六、失败点定位（`flight_control.c: fc_receive_send`）

校验按顺序，任何一项不通过都会 `return 0`（静默）：

```c
if (!s || !b || !out || len < 48 || len > 44u+FC_SEND_PAYLOAD+4u ||
    memcmp(b,"LRC3",4) || b[4]!=1 || b[5]!=3 ||
    get16(b+6)!=len || get16(b+14) ||
    memcmp(b+8, s->mac, 6) || b[42]>FC_SEND_PAYLOAD || b[43] ||
    len != 48u+b[42] || get32(b+len-4) != fc_crc32(b, len-4)) {
        s->send_rejected++; return 0;      /* ① 头/长度/MAC/CRC */
}
uint32_t boot=get32(b+16), report=get32(b+20), ttl=get32(b+32);
if (!boot || boot != s->boot || !report || !id || ttl<1000 || ttl>60000 ||
    !unicast(b+36) || !memcmp(b+36, s->mac, 6)) {
        s->send_rejected++; return 0;      /* ② boot / ttl / dst */
}
for (...) if (s->reports[i].used && s->reports[i].seq == report) { ... found=1; }
if (!found || now < sent || now-sent > ttl) {
        s->send_rejected++; return 0;      /* ③ 锚点上报找不到或过期 */
}
```

**最可能是 ② 或 ③**：

- ② `boot != s->boot`：`s->boot` 来自 `lora_ref_init(self, boot)`，
  与 LRN1 头里的 `n->boot` 若来源不同就永远对不上
- ③ 锚点丢失：`s->reports[]` 是环形表，板子复位会清空，
  而网关引用的 `report_seq` 来自它缓存的那次上报

---

## 七、为什么这么久没查出来（工程缺陷）

### 缺陷 1：失败完全静默

拒绝时只加一个内部计数器，不产生回执、不产生事件、不写日志。
从节点外部无法区分"没收到"和"收到了被拒"。

### 缺陷 2：锚点过严且无兜底

`report_seq` 找不到就整条丢弃，没有"用最近一次上报"的降级策略。

### 缺陷 3：板子会因串口打开而复位

`node_reader` 每次启动都会拉低 DTR 使 ESP32 复位 →
`boot` 变化、`s->reports[]` 清空。
排查过程中频繁重启 reader，**每次都把锚点冲掉**。

---

## 八、明天的修复步骤（建议顺序）

### 步骤 1：让失败可见（先做，一次刷机）

把 `fc_receive_send` 的返回值从 0 改成原因码：

| 返回 | 含义 |
|---|---|
| -1 | 头/长度/CRC 错 |
| -2 | 目标 MAC 不是本机 |
| -3 | boot 不匹配 |
| -4 | report_seq 锚点找不到 |
| -5 | ttl 过期 / dst 非法 |

role=2 分支按原因码分别计数并暴露到 `lora_ref_status`，
再配合已有的 5 秒轮询写入 `lora_status.jsonl`。

**一次刷机即可知道到底是哪一条校验。**

### 步骤 2：按原因修复

- 若是 **-4**：放宽锚点 —— `report_seq` 找不到时，接受最近 3 次内的任意上报
- 若是 **-3**：统一 `s->boot` 与 `n->boot` 的来源
- 若是 **-1/-2**：回到网关 `build_send_command()` 对着改字段

### 步骤 3：补齐可观测性

拒绝时发出 `lora_ref_reject` 事件（带原因码），
让网关和前端都能看到"这条命令为什么没生效"。

---

## 九、本次排查中已修复并保留的改动

| 提交 | 内容 | 保留原因 |
|---|---|---|
| `f98a262` | 注册 `lrc3_send` 发送回调 | 之前回调为空，命令被受理却不发包 |
| `b487420` | role=2 发完上行后回到 470M 接收 | 否则节点只在发送瞬间在场 |
| `e517eb3` | 网关补上 PULL_DATA 保活 | 协议要求，否则网关丢弃 PULL_RESP |
| `9a2f181` | role=2 收到任何字节计入 `rx_bad` | 建立可观测性，不用占串口 |

> 注意：`4bc9234` 是一次错误改动（在 `lref_port_tx` 返回后立刻 listen，
> 等于掐掉正在进行的发射），已回退，**不要重复**。

---

## 十、当前设备状态

| 项 | 值 |
|---|---|
| 02 号固件 | `BUILD-20261201-rxsplit`（含拆分计数器） |
| 03/04 号固件 | `BUILD-20261201-rx-after-tx` |
| 网关 | `e517eb3`（含 PULL_DATA） |
| 三台上行 | 正常，age 5~10 秒 |
| WiFi 链路 | 正常，rows=4，折叠为每对节点一条 |

---

## 十一、相关代码位置

| 位置 | 作用 |
|---|---|
| `firmware/.../lora_ref/flight_control.c` | LRC3 解析与校验（**本次问题核心**） |
| `firmware/.../lora_ref/runtime.c` | role=2 接收分支、状态暴露 |
| `tools/mid_baseline/gateway_probe/topology_server.py` | `build_send_command()`、PULL_RESP、PULL_DATA |
| `tools/mobile_gateway/inject.py` | Studio 侧注入转发 |
| `/home/eora/eora/node_reader.py` | 树莓派侧状态轮询（`poll_lora_status`） |

---

## 十二、网关定位结果（2026-12-02）

### 设备在网络上的位置

```
以太网口：本机 192.168.137.10/24
网关    ：192.168.137.11   MAC A4-F0-0F-E5-7B-83
           ↑ 与拓扑里的网关 EUI a4f00fe57b830000 完全对应
Web     ：http://192.168.137.11/   HTTP 200，登录页
默认账号：admin / admin （已验证可登录，返回 token）
```

登录方式（供脚本使用）：`POST /loginsubmit.json`，body 为
`HMAC_SHA1(key=password, msg=username + RAND_KEY)` 的小写十六进制，
`RAND_KEY` 由 `/login.js` 下发。

### 型号信息（E870-L470LG11-S）

- CN470 / 470–510 MHz 的 **LoRaWAN 网关**，2 路射频 + 8 路解调
- 上行：以太网 / Wi-Fi STA / 4G（优先级 Wi-Fi > 以太网 > 4G）
- 管理：Web 平台 + PC 配置工具
- **必须配置 LoRaWAN 服务器地址与端口**（出厂默认 192.168.1.1:1700）
- 支持 NTP、重启计划、日志查看、远程升级、一键恢复出厂

### 由此得到的判断

1. 我们收到的 PUSH_DATA 说明它的**服务器地址已经指向本机**，上行透传正常
2. 但它**不发射 PULL_RESP、也不回 PULL_ACK**，说明下行未被接受
3. 这类网关通常只按区域信道计划与终端的接收窗口下发，
   `imme:true` 的无请求下行可能被其 packet forwarder 过滤

### 需要在网关侧确认的三项

| 项 | 期望值 |
|---|---|
| LoRaWAN 服务器地址 / 端口 | 本机 IP : 1680 |
| 是否有"下行 / TX 使能"开关 | 开启 |
| 信道计划 | CN470，含 470.5 MHz（信道 1），DR5 = SF7BW125 |

---

## 十三、继续排查：role=tx 的接收始终无效（2026-12-02 下午）

### 试过的两种"发完进入接收"

| 做法 | 结果 |
|---|---|
| `lref_port_listen()` | 返回成功（`skipped`=0），但 `lora_ref_rx_frames` 始终 0 |
| `lref_port_switch(&e.config)`（与 role=1 相同路径，重新 program + listen） | 同样 `skipped`=0，`rx_frames` 仍为 0 |

对照实验（同一块板 `eora-air-02`）：

```
role=tx ：lora_ref_rx_frames = 0,  rx_bad = 0,  last_rx = 0
role=rx ：lora_ref_rx_frames = 122, rssi = -31 dBm, snr = 14
```

**结论：role=rx 的接收正常，role=tx 在两次上行之间完全收不到任何帧，
连同一网络里其它节点的上行也听不到。**

### 对网关的排除

用户提供的网关截图确认：

| 项 | 值 |
|---|---|
| 服务器地址 / 端口 | 192.168.137.10 / 1680（正确） |
| 网关 ID | a4f00fe57b83000（匹配） |
| 地区频段 | CN470，中心频率 470.6 / 471.4 MHz |
| 当前时间 | 1970-01-01（NTP 未同步，DNS 指向 192.168.137.10） |

因此下行失败**不是网关地址/端口/ID/频段配错**。
另外撤掉了之前误加的 `tmst`（本机 epoch 微秒，对 1970 时钟的网关无意义），
改为 `imme: true` + `ncrc: false`。

### 设计结论（下一步的正确做法）

现在 `role=1`（只收）与 `role=2`（只发）是两个互斥角色，切换后接收失效。
建议改为**单一角色：常驻接收 + 定时发射**：

```
一个 worker 循环里：
  默认处于 RX（470.5 MHz）
  到上报时刻 → set_standby → TX → tx_done → 立刻回 RX
  任何时刻收到 LRC3 → fc_receive_send → 回执
```

这与 LoRaWAN Class A 终端的行为一致，也能彻底绕开"角色切换后接收失效"的问题。
