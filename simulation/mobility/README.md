# 移动场景模拟（mobility）

把"节点怎么动"和"应用怎么反应"放在同一条时间线上跑，
用来在真机连不上时先把三个中继场景走通、看效果、拿到量化结果。

## 设计要点

- **一个共同时钟**：所有节点、链路、包都挂在同一个 `Clock` 上，
  所以"丢了几个包""多久恢复"是算出来的，不是目测的。
- **fake GPS**：节点的位置就是坐标，LRN1 的 GPS 块由
  `encode_gps()` 把平面坐标换算成经纬度，前端地图与拓扑用的是同一组数。
- **链路 = 距离 + 遮挡**：`LinkModel` 给出 RSSI，被墙挡住的连线直接不可用。
- **两跳/一跳由路由决定**：`Mesh.discover()` 做最少跳搜索，
  链路一断就重新发现，路径自然从 `A→C→B` 变成 `A→D→B` 或 `A→B`。
- **两条遥测出口**：
  - `Lrn1Emitter` 把 LRN1 帧用 UDP 打到 1680，**真实网关接收器解析**，
    前端拓扑直接显示节点、邻居行和链路；
  - `RecordEmitter` 把报文记录 POST 到 8794，前端能画出这次的 A→C→B。

## 用法

```bash
# 只看结果（默认，不碰任何服务）
python -m simulation.mobility.run

# 只跑场景 1
python -m simulation.mobility.run -s 1

# 推到真实网关与 Studio（前端可见；会覆盖同 MAC 的实时记录）
python -m simulation.mobility.run --emit

# 把时间线存成 JSON
python -m simulation.mobility.run --out simulation/outputs/mobility/timeline.json
```

## 三个场景

| 场景 | 内容 | 当前输出 |
|---|---|---|
| ① 中继飞到位 | A/B 被遮挡，C 飞到预设中继点，路径变 `A→C→B`，B 首次收到即"亮灯" | 90 发 / 66 达 / 24 丢，首次送达 24.0s |
| ② 中继离开换备用 | C 飞离，D 从范围外飞入接替，路径变 `A→D→B` | 100 发 / 91 达 / 9 丢，恢复 11.0s |
| ③ 走出遮挡切直连 | B（机器狗）走出阴影，跳数 2→1，C 不再转发 | 110 发 / 109 达 / 1 丢，38.0s 切换 |

## 已知限制

- 路由用最少跳，不模拟发散、不模拟队列积压；用于演示与基线，不是性能模型。
- `--emit` 使用的是真机的 MAC，会把模拟数据写进同一个网关记录，
  演示前应先停掉真机或接受覆盖。
- 目前只在单进程内推进时钟，没有实时模式；需要"看着它慢慢动"时，
  可以按 `TICK_MS` 加 sleep。

## 指定链路模式（推荐用于演示）

物理模型适合做基线，但演示时我们想要的是"**链路由我说了算**"。
`link_script.py` + `play.py` 就是为此做的：链路表写死在脚本里，定时器负责推进。

```bash
python -m simulation.mobility.play simulation/mobility/scripts/relay_arrival.json
python -m simulation.mobility.play simulation/mobility/scripts/relay_handover.json
python -m simulation.mobility.play simulation/mobility/scripts/shortcut.json

# 推到真实网关与 Studio，屏幕上就能看到这些链路和收包
python -m simulation.mobility.play <脚本> --emit

# 按真实时间播放（看着它变），--speed 2 表示两倍速
python -m simulation.mobility.play <脚本> --emit --realtime --speed 2
```

### 脚本格式

```json
{
  "name": "场景名",
  "tick_ms": 1000,
  "nodes": [{"id": "A", "mac": "...", "number": 1}],
  "timeline": [
    {"at_s": 0,  "links": [["A","B",false]], "traffic": {"from":"A","to":"B"}},
    {"at_s": 24, "links": [["A","C",true,-62],["C","B",true,-58]]}
  ]
}
```

- `links` 的每一项：`[节点1, 节点2, 是否连通, RSSI(可选)]`
- 每个时间点的 `links` 是**完整替换**，不是增量
- `traffic` 指定这一阶段谁给谁发，路径由声明的图直接查出来
- 没有物理模型、没有路由发现 —— **脚本就是唯一事实来源**

### 三个现成脚本

| 脚本 | 关键时间点 | 结果 |
|---|---|---|
| `relay_arrival.json` | 24s 起 A-C、C-B 通 | 57 发 / 33 达 / 24 丢，首次 24.0s，路径 A→C→B |
| `relay_handover.json` | 42s 全断，53s A-D、D-B 通 | 84 发 / 73 达 / 11 丢，A→C→B → A→D→B |
| `shortcut.json` | 38s 起 A-B 直连 | 69 发 / 69 达，A→C→B → A→B |

### 和物理模型的区别

| | `run.py`（物理） | `play.py`（指定链路） |
|---|---|---|
| 链路怎么来 | 距离 + 遮挡算出来 | **脚本写死** |
| 适合 | 基线、可行性 | **演示、评审、录屏** |
| 能否精确复现 | 改一点点就变 | **完全可复现** |

### 扩展：单向链路与多条并发流

链路项可以带第 5 项表示方向：

```json
["E","A",true,-52,"a>e"]   // 只有 E->A 这个方向通
```

`traffic` 可以是数组，一次跑多条流，每条流单独查路径、单独统计：

```json
"traffic": [{"from":"A","to":"B"}, {"from":"D","to":"E"}]
```

现成示例：`scripts/multi_flow.json`
（两条并发流 + 一条单向链路 + 20s 链路抖动），结果按流分别输出：

```
路径 A->B: A -> C -> B  ->  A -> B
路径 D->E: D -> E
```
