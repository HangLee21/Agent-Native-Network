# 平台网络观测模块接入

本分支给 ControlSystem 增加一个 Vue 网络观测页面和一个 Spring MVC 业务包入库接口。维护者可直接在 GitHub 审阅 `lh` 到 `main` 的差异，并按平台原有流程合并。[查看分支差异](https://github.com/haimol/ControlSystem/compare/main...lh)

## 合并时看哪里

| 部分 | 改动入口 | 与平台的连接 |
|---|---|---|
| 页面 | `frontend/src/views/NetworkView.vue`、`frontend/src/components/network/`、`frontend/src/network/`、`frontend/src/stores/network.ts` | 菜单在 `StatusBar.vue` 加入“网络观测”，路由在 `frontend/src/router/index.ts` 加入 `/#/network`。独立 Studio 共用同一页面。 |
| 后端 | `backend/src/main/java/com/uavplatform/network/` | Controller 接收、Service 事务入库、Repository 写 `network_packet`。随原 Spring 应用启动，沿用宿主已有数据源。普通构建包含 PostgreSQL JDBC 驱动。 |
| 现场上传 | `tools/mobile_gateway/upload.py`、`packets.py` | 现场采集机从 SQLite 待传队列上传。无线网关和各节点沿用现场协议。 |

## 服务器接收哪些数据

**已实现业务包观察入库。** 一行表示某个节点在某一收发阶段观察到一个业务包。同一业务包可有源、中继、目的多行记录。

| 字段 | 含义 |
|---|---|
| `site_id`、`packet_id` | 批次所属采集站和单条观察记录的稳定 ID；二者组成数据库唯一键。 |
| `origin`、`dst`、`origin_boot`、`seq` | 源和目的节点 MAC、源节点启动代次、业务包序号，用于关联同一业务包。 |
| `observer_node`、`kind` | 实际观察者和阶段：源端入队、源端提交、中继收到、中继提交、目的端收到。判断端到端交付使用目的节点的 `destination_received`。 |
| `payload_hex`、`payload_bytes`、`payload_sha256` | 完整业务载荷（十六进制）、字节数、SHA-256。当前单条载荷上限为 160 字节。 |
| `observed_at`、`record_at_ms`、`segment`、`source` | 采集时间（Unix 毫秒）、板端记录时间、分段标识和采集来源；板端时间与分段允许为空。 |

**云端实时组网图还需要一条拓扑数据链路。** 现场目前通过拓扑服务向页面提供节点直接上报、最后观测时间、邻居及方向、RSSI/SNR、信道与频率、有效 GPS 和网关心跳。如果平台要远程看图或回放，应另外保存带站点、观测时间和来源的拓扑报告，并提供快照和回放读取接口。本版的业务包入库接口不接收这些报告。现场看图仍可选择已有网关数据源。

## 接口

- `POST /api/v1/network/ingest/batches`，使用 HTTPS 和 JSON。
- 请求是 `{ "schema": "network.packets.v1", "site_id": "...", "packets": [...] }`，每批 1–100 条，字段见上表。
- 全批事务提交后返回 HTTP 200 和 `{ "schema": "network.packets.ack.v1", "site_id": "...", "packet_ids": [...] }`。采集端核对完整 ID 集合再标记已上传。断网恢复后可重发，重复观察保留首次采集信息。相同身份的板端字段冲突返回 409，整批回滚。
- 与当前格式一致的完整示例记录见[接口测试夹具](../../backend/src/test/resources/network/reobserved-outbox.json)。

## 一个 .env 即可启用上传

复制根目录的 `.env.example` 为 `.env`。现场采集进程填以下三项，修改后重新启动对应进程：

```dotenv
NETWORK_SERVER_URL=https://network.example.org
NETWORK_SITE_ID=campus-01
```

`NETWORK_SERVER_URL` 填实际服务基地址，采集端自动补齐接口路径。站点编号保持固定。通用文件格式为无引号的 UTF-8 `KEY=VALUE`。

数据库继续使用平台已有配置（`DB_URL`、`DB_USERNAME`、`DB_PASSWORD`），凭据留在服务器。演示接口无令牌认证，若对公网开放会允许外部写入数据，请负责人控制访问范围。

兼容说明：已有服务器如果配置了令牌，仍要求使用匹配的令牌。

## 联调验收

1. 平台照常构建并启动后端，现场 Studio 读取配置后，在其 `GET /api/v1/upload/status` 检查 `configured` 和 `worker_running`。
2. 用已有待传记录验收即可。独立测试可在抓包库所在机器运行 `python -m tools.mobile_gateway.upload --db "<已有抓包库路径>" --once`，处理一批到期记录。
3. 平台按 `site_id` 和已确认的 `packet_id` 查 `network_packet` 表，`packet_json` 保存完整观察。界面可见、服务端落库和无线目的端收件各自有独立证据。
