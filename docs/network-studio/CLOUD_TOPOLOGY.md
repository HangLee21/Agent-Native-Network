# 现场 LoRa 拓扑上云（部署前说明）

本方案由现场计算机读取本机 8794 或 8780 的 `/api/v1/lora/topology`，主动向平台上传快照；网关本身不需要 HTTPS。平台保存最新快照，远程页面只读取该快照。拓扑是 LoRa 接收器所见的节点报告，不等于逐包路径、目的板收件或 USB Wi-Fi / ESP-NOW 自动择优证据。

当前只经过本地合成数据和回环 Java 接口测试。ECS、现场自动启动、nginx、远程页面和真实端到端尚待负责人部署并验收。本说明不会自行改服务器或开启端口。

## 部署前须通知用户的变更

- 演示部署的 Java 需要 `NETWORK_SITE_ID`；现场配置相同的 `NETWORK_SITE_ID` 和 `NETWORK_SERVER_URL`。逐包和拓扑上传均会启用，切换前请负责人核对双方进程环境变量。
- nginx 需要代理拓扑写入、逐包写入和两个读取接口。演示默认无令牌认证；如果接口可从公网访问，任何访问者可能读取或写入演示数据，负责人应按实际网络和页面权限限制访问。浏览器不持上传令牌。
- 现有 80→127.0.0.1:8080 和其他路径保持；先检查既有 location、登录方式与 HTTPS 配置，按实际配置合并，不直接覆盖整个 server 块。上传器只允许非回环 HTTPS。若现有平台没有可用的 HTTPS，负责人需要先确定并告知用户 TLS 终止方式及是否涉及新增外网端口；不能假定 443 已开放，也不能用公网明文 HTTP 代替。
- 当前接口没有细粒度站点授权；是否允许公网访问应由负责人决定。平台其他接口及其认证不在此次修改范围。

## 现场启动

需要 Python 3.11，以及交付目录中的 `tools/mobile_gateway/__init__.py`、`upload.py` 和 `topology_upload.py`。`tools` 为命名空间包，无需 `tools/__init__.py`；模块只使用 Python 标准库，从包含 `tools` 的目录运行。机器须已有本机网关接收服务，且选定接口确实返回 `lora.topology.v1`。先由负责人只读检查接口和目标站点；不要将归档样本当作实时来源。

在该目录复制 `.env.example` 为 `.env`，确认地址和站点；不要提交 `.env`：

```dotenv
NETWORK_SERVER_URL=https://example.invalid
NETWORK_SITE_ID=example_site
```

`https://example.invalid` 是暂用示例；HTTPS、证书及实际端口均未经负责人确认，不能据此认为已经连通。逐包和拓扑上传使用同一地址和站点，需一并核对实际目标。环境变量优先于 `.env`。本示例不设置运行时隐式默认值，不改变 HTTPS 证书校验。

服务器 Java 的 `NETWORK_SITE_ID` 同样填写 `example_site`，并与现场实际配置一致。

兼容说明：已有服务器如果配置了令牌，仍要求使用匹配的令牌。

平台中的“网络观测”是统一入口，默认读取服务器配置站点的最近快照，也可以切换“本地网关”。服务器读取使用同源接口和已有页面认证；站点未配置、尚无快照或服务器不可访问时，页面应显示相应状态，不将旧快照当成在线数据。采集时间、服务器接收时间和时效应分别查看；现场时钟及传输延迟未经核实，不能据此确认当前无线连通。

切到本地网关时，需要**当前浏览器所在客户端**能访问的现场采集服务及其受支持的本地访问方式。例如浏览器运行在现场采集机时，`http://127.0.0.1:8794` 才指该机的 Studio；浏览器在另一台电脑时，该地址指那台电脑。平台 Java 和 nginx 的 `127.0.0.1:8080` 是服务器自己的回环地址，不能用来代指现场采集机。HTTPS 页面访问本地 HTTP 服务还受浏览器混合内容、网络权限和访问方式限制；应在实际客户端验证已支持的桥接或安全访问方式，不能在云服务器部署一个指向其自身 `127.0.0.1` 的代理来冒充现场服务。控制操作沿本地工作台既有权限和接口执行；服务器快照只供观测。

Windows PowerShell 示例（目录请按实际安装位置替换）：

```powershell
cd D:\YourPlatform
python -m tools.mobile_gateway.topology_upload --source http://127.0.0.1:8794/api/v1/lora/topology --state D:\PrivateState\topology-publisher.sqlite --once
python -m tools.mobile_gateway.topology_upload --source http://127.0.0.1:8794/api/v1/lora/topology --state D:\PrivateState\topology-publisher.sqlite --interval 10
```

先创建只允许现场运行账户读写的 `D:\PrivateState`。使用 8780 时，将 `--source` 改为 `http://127.0.0.1:8780/api/v1/lora/topology`，并确认它是需要上传的真实接收器。只允许 HTTP 回环地址和该固定只读路径。`--once` 只运行一轮，非零退出表示未确认成功；持续模式间隔允许 2–300 秒，按 Ctrl+C 停止。不要同时在同一站点使用多份状态库启动多个采集端。宿主已包含 `studio.py`，其内置上传器负责逐包上传；拓扑上云仍须按上述命令独立启动。是否注册为系统服务由现场负责人决定。

状态 SQLite 保存发布者、注册请求、epoch、序号和上次尝试的采集时间，不含上传密钥。**必须持久保存，不要每次启动新建或删除。** 注册确认丢失时会沿用同一注册请求；发送结果不明时下次采集使用新的递增序号，不重复刷新旧快照。服务端 409 可能表示 epoch、序号或采集时间冲突，不会自动接管。状态丢失、复制旧备份、需要迁移采集机器或另一发布者接管时，先停旧实例并由负责人核实云端当前 epoch；不能通过不断删除状态文件解决。

如果提示本机采集时间回拨，先校准现场计算机时间。若时钟恢复后已经追上保存的时间，正常重新运行即可；若无法追上，先停止该站点所有旧采集实例，再由负责人使用**原状态库**执行一次下述显式换代：

```powershell
python -m tools.mobile_gateway.topology_upload --source http://127.0.0.1:8794/api/v1/lora/topology --state D:\PrivateState\topology-publisher.sqlite --new-session --once
```

该命令在本地先持久记录新注册请求，再以原 epoch 做服务端 CAS。确认丢失后重新运行同一命令会复用未确认的注册请求；若云端 epoch 已被其他实例改变，仍返回冲突，不自动覆盖对方。仅凭 409 不能断言是时钟问题，须先检查状态及其他实例。状态库丢失或回滚不属于此恢复路径，需负责人先处理发布者状态。时钟是否可信由运维独立核查；本命令不证明跨主机同步。

## 平台及 nginx 配置示意

Java 进程配置 `NETWORK_SITE_ID`，使用现有数据库并仅监听 `127.0.0.1:8080`。它用于默认站点查询；缺少或不一致时不能假定会自动选中其他站点。

下面是**需负责人结合现有配置审核的片段**，不是可直接覆盖的完整 nginx 配置。若需要限制读取，应使用平台已有登录或由负责人单独配置只读访问认证；不要信任客户端自行提供的身份头。

```nginx
# 写入包含 /session 子路径，兼容转发已有认证头。
location ^~ /api/v1/network/ingest/topology {
    proxy_set_header Authorization $http_authorization;
    proxy_pass http://127.0.0.1:8080;
}

# 读取沿用平台登录或负责人配置的独立访问认证。
location ~ ^/api/v1/network/topology/(latest|default-site)$ {
    proxy_pass http://127.0.0.1:8080;
}
```

另须由负责人确认 `/api/v1/network/ingest/batches` 的现有代理。检查后端地址、已有 location、TLS、请求体限制及认证转发；由负责人执行 nginx 配置检查和变更。若写入端点可公网访问，免令牌模式允许公网写入演示数据。

## 本地验证与故障判断

在交付目录运行 `python -m unittest discover -s tests/mid_baseline -p 'test_topology_upload_e2074.py' -v`。这是合成回环测试；可选 Java 联测需先启动独立的本机测试后端，并设置 `M074_JAVA_PORT`，不能指向生产端口。

持续运行时，只打印 `uploaded` 或 `unavailable`、序号/服务端接收时间和不含密钥的原因。源不可用、来源不支持、认证失败、网络中断或服务端 ACK 不匹配都不会显示成功。云端页面须同时展示现场采集时间、服务端接收时间和新鲜度；旧快照不能因重读而变新鲜。GPS 不存在时保留未知，Pi 零值未必是有效测量。传输延迟和跨机时钟偏差无法由服务端驻留时间单独确定。

网络恢复后等待下一次新快照；不会回放旧现场报告。服务端冲突时保留状态库、检查本机时钟与其他实例并交负责人处理。检查 `.env` 是否位于交付根目录、证书/域名是否匹配、源服务是否运行及是否有选中真实源；不要在日志或问题报告中粘贴密钥。旧逐包上传器与本入口独立，拓扑上传成功也不表示业务包已送达。
