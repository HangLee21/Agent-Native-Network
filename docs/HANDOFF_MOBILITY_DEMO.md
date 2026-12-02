# 交接文档：移动场景模拟与"指定链路"演示

> 面向接管修改的同事/agent。本文自包含，讲清"这套东西是干什么的、怎么跑、
> 脚本怎么写、界面在哪、已知限制、以及接下来可以往哪扩"。
>
> 更新时间：2026-12-02
> 仓库：`D:\Multi-Agent Network`，分支 `codex/baseline-reproduction-20261023`

---

## 1. 为什么要这套东西

课题需要把"**节点怎么动**"和"**应用怎么反应**"放在同一条时间线上演示：
中继飞到位后两跳自动打通、原中继离开后切到备用、机器狗走出遮挡后两跳变一跳。

但真机上：
- 节点与网关的下行链路目前不通（见 `docs/HANDOFF_LORA_DOWNLINK.md`）
- 也不可能每次都靠人工搬设备、遮挡、走出走进来复现

所以做了两条并行路线：

| 路线 | 目的 | 入口 |
|---|---|---|
| **物理模型** | 用距离/遮挡算链路，做基线、可行性分析 | `python -m simulation.mobility.run` |
| **指定链路** ✅推荐 | 链路由人写死在脚本里，定时器推进，做演示/评审/录屏 | `python -m simulation.mobility.play <脚本>` |

两者共用同一套"共同时钟"和指标定义，所以结果可以直接对比。

---

## 2. 目录结构

```
simulation/mobility/
  core.py         共同时钟、fake GPS、距离+遮挡链路模型、最少跳路由、
                  LRN1 编码器、两个遥测发射器（UDP / HTTP）
  scenarios.py    三个物理场景 + 时间线与指标
  run.py          物理模型命令行入口
  link_script.py  【核心】指定链路：链路表即事实来源，BFS 查路径
  play.py         指定链路命令行入口
  scripts/        四个现成脚本（JSON）
    relay_arrival.json   ① 中继到位打通两跳
    relay_handover.json  ② 中继离开换备用
    shortcut.json        ③ 走出遮挡两跳切一跳
    multi_flow.json      ④ 两条并发流 + 单向链路 + 链路抖动
  README.md       使用说明（面向人，较简，本文更全）
```

---

## 3. 指定链路：脚本格式（最重要）

链路表就是唯一事实来源，**不做距离计算、不做路由发现**。

```json
{
  "name": "② 原中继离开，自动换到备用中继",
  "tick_ms": 1000,
  "nodes": [
    {"id": "A", "mac": "90:da:72:48:a5:cc", "number": 1, "role": "node"},
    {"id": "B", "mac": "90:da:72:48:a5:20", "number": 2, "role": "dog"},
    {"id": "C", "mac": "90:da:72:48:a4:e0", "number": 3, "role": "relay"},
    {"id": "D", "mac": "90:da:72:48:a4:f8", "number": 4, "role": "relay"}
  ],
  "timeline": [
    {"at_s": 0,
     "links": [["A","C",true,-58],["C","B",true,-56],["A","D",false],["D","B",false]],
     "traffic": {"from": "A", "to": "B"}},

    {"at_s": 42,
     "links": [["A","C",false],["C","B",false],["A","D",false],["D","B",false]]},

    {"at_s": 53,
     "links": [["A","C",false],["C","B",false],["A","D",true,-64],["D","B",true,-61]]}
  ]
}
```

### 字段说明

| 字段 | 含义 |
|---|---|
| `name` | 显示名 |
| `tick_ms` | 每一拍推进多少毫秒（默认 1000） |
| `nodes[].id` | 脚本内使用的短名（A/B/C…），路径里出现的也是它 |
| `nodes[].mac` | 真实节点 MAC，用于生成 LRN1 和报文记录 |
| `timeline[].at_s` | 从第几秒开始生效 |
| `timeline[].links` | **完整替换**当前链路集合（不是增量） |
| `links[i] = [节点1, 节点2, 是否连通, RSSI(可选), 方向(可选)]` | |
| 方向 | `"<>"`（默认，双向）/ `"a>b"`（只有 1→2）/ `"b>a"` |
| `timeline[].traffic` | 这一阶段谁给谁发包；可以是对象或数组（多条并发流） |

### 路径怎么来的

按当前声明的连通图做**最少跳 BFS**，所以：
- 只要有一条 `A—C—B`，路径就是 `A → C → B`
- 第 53 秒把 `A—D`、`D—B` 打开，路径自动变成 `A → D → B`
- 第 38 秒把 `A—B` 打开，两跳自动塌成一跳 `A → B`

**不需要写"切换逻辑"，链路一变路径自然变。**

---

## 4. 四个现成脚本与实测结果

| 脚本 | 关键时间点 | 实测输出 |
|---|---|---|
| `relay_arrival.json` | 24s 起 `A—C`、`C—B` 通 | 发包 57 / 送达 33 / 丢失 24，**首次送达 24.0s**，路径 `A→C→B` |
| `relay_handover.json` | 42s 全断，53s `A—D`、`D—B` 通 | 84 / 73 / 11，`A→C→B` → `A→D→B` |
| `shortcut.json` | 38s 起 `A—B` 直连 | 69 / 69 / **0 丢失**，`A→C→B` → `A→B`（2 跳→1 跳） |
| `multi_flow.json` | 两条并发流 + 20s 抖动 + 一条单向链路 | 130 / 116 / 14，`A→B` 由 `A→C→B` 切成 `A→B`，`D→E` 全程稳定 |

---

## 5. 怎么跑

```bash
# 只算结果，不碰任何服务（默认）
python -m simulation.mobility.play simulation/mobility/scripts/relay_arrival.json

# 推到真实网关与 Studio —— 前端就能看到这些链路和收包
python -m simulation.mobility.play simulation/mobility/scripts/relay_arrival.json --emit

# 按真实时间播放（看着它一点点变），可倍速
python -m simulation.mobility.play <脚本> --emit --realtime --speed 2

# 结果写 JSON
python -m simulation.mobility.play <脚本> --out simulation/outputs/mobility/timeline.json
```

物理模型入口：

```bash
python -m simulation.mobility.run            # 三个场景全跑
python -m simulation.mobility.run -s 1       # 只跑场景 1
python -m simulation.mobility.run --emit     # 推到网关与 Studio
```

---

## 6. 遥测怎么"送到屏幕上"（关键设计）

`--emit` 时用两个发射器，都是**打给真实服务**，所以前端无需任何改动就能显示：

| 发射器 | 目标 | 内容 | 效果 |
|---|---|---|---|
| `Lrn1Emitter` | **UDP 127.0.0.1:1680** | 合成 LRN1 帧，包在 Semtech `PUSH_DATA` 里（含网关 EUI `a4f00fe57b830000`） | 网关接收器解析后，拓扑图出现这些节点与邻居连线 |
| `RecordEmitter` | **HTTP 127.0.0.1:8794/api/v1/records** | 逐跳报文记录（`source_admitted`/`relay_received`/`destination_received`…） | 报文视图能画出这次实际走过的路径 |

> 也就是说：**模拟器冒充"节点 + 网关"，走的是与真机相同的接收链路。**
> 前端不需要知道数据是模拟的。

---

## 7. 前端演示页（仅本地，不进生产构建）

### 地址

```
http://127.0.0.1:10518/mobility.html
```

需要先启动 Vite：`cd frontend; npx vite --port 10518`

### 文件

```
frontend/mobility.html                   独立页面入口（dev only）
frontend/src/mobility.ts                 该页面的 bootstrap
frontend/src/views/MobilityDemo.vue      页面本体
frontend/public/mobility-scripts/*.json  脚本副本（与 simulation/mobility/scripts 同步）
```

### 为什么不会部署

`frontend/vite.config.ts` 的 `build.rollupOptions.input` 只有三项：

```ts
platform: index.html
studio:   studio.html
demo:     mock-studio.html
```

**`mobility.html` 不在其中**，因此 `npm run build` 不会打包它，只存在于 dev server。

### 页面能力

- 脚本下拉切换（四个场景）
- 播放 / 暂停 / 重置 / 0.5x–4x 倍速 / 时间轴拖动
- 实时显示：当前链路（通/断/单向/RSSI）、每条流的当前路径、
  发包/送达/丢失/首次送达
- SVG 拓扑：橙线高亮当前路径，光点沿路径移动

### 增加新脚本

1. 在 `simulation/mobility/scripts/` 写新的 JSON
2. 复制到 `frontend/public/mobility-scripts/`
3. 在 `MobilityDemo.vue` 的 `SCRIPTS` 数组里加名字

---

## 8. 指标定义（与物理模型一致）

| 指标 | 定义 |
|---|---|
| 发包 | 每个 tick，按当前 `traffic` 的流数量累加 |
| 送达 | 该 tick 下 BFS 能找到路径 |
| 丢失 | 该 tick 下找不到路径 |
| 首次送达 | 第一次有路径的时刻（相对脚本起点） |
| 路径切换 | 每条流首次与后续路径不同时，记 `before` / `after` |

**所有时间都来自同一个虚拟时钟**，所以"丢了几个包、多久恢复"是算出来的，不是目测。

---

## 9. 已知限制

| 限制 | 说明 | 影响 |
|---|---|---|
| `--emit` 用真机 MAC | 会覆盖网关里同 MAC 的实时记录 | 演示前先停真机（`lora_ref_config role=off`），或接受覆盖 |
| 路由是最少跳 BFS | 不模拟发散、队列积压、重传 | 做性能模型不够，做演示与基线够 |
| 链路只有通/断 | 没有误码率、没有时延 | 需要真实射频特性时只能上板 |
| 单向链路只影响路径 | 不影响报文记录的方向语义 | 细粒度分析需扩展 |
| 没有实时 tick 时钟 | `--realtime` 只是按 `tick_ms/speed` sleep | 与真实节点不同步 |

---

## 10. 接下来可以扩的方向（给 Codex 的选项）

1. **半实物模式**：让脚本把链路状态翻译成节点命令
   - 断开：`link_filter {allow:[...]}` 排除该对端，或 `lora_ref_config role=off`
   - 连通：恢复正常过滤
   - 这样屏幕上的链路与板子的实际连接状态一致
2. **实时同步**：脚本的 tick 与真实时钟对齐，便于现场演示
3. **更多场景**：多中继竞争、链路抖动概率模型、节点失效
4. **导出**：把当前画面导出 PNG / 或把时间线导出 CSV 供报告使用
5. **与下行修复联动**：`docs/HANDOFF_LORA_DOWNLINK.md` 修好后，
   可以让"指定链路"驱动真实节点的实际收发，而不仅是显示

---

## 11. 与其它模块的关系（避免误改）

| 模块 | 关系 |
|---|---|
| `tools/mid_baseline/gateway_probe/topology_server.py` | 模拟器把 LRN1 打进它的 1680 端口；**不要为模拟器改动它** |
| `tools/mobile_gateway/studio.py` | 模拟器把记录 POST 到它的 `/api/v1/records` |
| `frontend/src/**`（studio 主界面） | **与演示页无关**，不要为了演示页改动主界面 |
| `firmware/**` | 模拟器完全不涉及固件 |

---

## 12. 快速自检

```bash
# 1) 三个场景都能跑通，输出应包含"发包/送达/丢失/首次送达/路径"
python -m simulation.mobility.run

# 2) 指定链路播放器正常
python -m simulation.mobility.play simulation/mobility/scripts/shortcut.json
#   期望：69 发 / 69 达 / 0 丢；路径 A->C->B -> A->B

# 3) 前端页面可访问
curl -s -o NUL -w "%{http_code}" http://127.0.0.1:10518/mobility.html
#   期望：200

# 4) 脚本副本一致
fc /b simulation\mobility\scripts\shortcut.json frontend\public\mobility-scripts\shortcut.json
```
