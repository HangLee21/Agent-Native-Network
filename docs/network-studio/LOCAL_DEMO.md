# 本机双源与双阶段演示

此入口运行在现场管理机上，不是平台 Java 云端控制接口。使用 Python 3.11、系统 OpenSSH 和本机 Node.js；设备前须有已验证的单 UART owner、现有固定 Pi CLI、设备身份、受控 SSH 别名和 known_hosts。四节点演示需要四个不同且可达的节点；一台管理 Pi 不能代替四个节点。不要提交真实映射、SSH 密钥、SQLite 或业务日志。

1. 启动本机 Studio：`python -m tools.mobile_gateway.launch --state-dir <私有持久目录>`。按 `tools/network_studio/inject.example.json` 与 `tailnet-control.example.json` 在该目录由操作员填写控制配置；不要把真实配置放进仓库。原有普通发送和云拓扑读取不依赖新演示服务。
2. 创建独立、持久且受限的证据目录。只启动**一个**演示协调器，双源和阶段操作共用此端口与证据目录：

   ```sh
   python -m tools.mobile_gateway.demo_http --mapping <私有tailnet映射.json> --evidence-dir <已有私有证据目录> --control-dir <Studio相同的私有状态目录> --port 10681 --execute
   ```

3. 使用本机工程桥提供页面，并将双源和阶段服务地址都设为 `http://127.0.0.1:10681`。`scripts/network-studio/serve.mjs` 需要已构建的 `frontend/dist` 与对应配置；它只监听回环。平台 Java 或在云端打开的页面不会自动连接现场机器的回环地址。HTTPS 页面访问本机 HTTP 还受浏览器策略限制；不要将控制端口映射到公网。

双源 `POST /api/v1/demo/dual-once` 每流各发送一次，不写过滤。阶段 `POST /api/v1/demo/multi-phase` 临时写四板租约，两阶段允许 A↔B/C↔D、A↔C/C↔B/C↔D；`GET /api/v1/demo/multi-phase/<id>` 查询，`POST .../<id>/stop` 请求停止并恢复。`service-status` 只表示该协调器及同证据目录的状态，不能证明其他客户端或远端在途已排空。原 `/api/v1/mobility` 仍不在该平台发布范围。

Studio 使用 `--state-dir` 时，`--control-dir` 必须指向完全相同的目录；两者以该目录中的 `control-guard.pending` 实现跨进程互斥，结果未知时保留标记并拒绝后续控制。若直接以 Studio `--inject-config` 启动，使用该文件的父目录。此标记只约束这些配套版本，不覆盖旧服务、其他目录、其他机器或直接 SSH。过滤启用与清除有读回，但现有板不回读完整允许列表，也没有严格的远端阶段屏障；禁止与其他服务同时控制节点，未知不重发，异常时保留控制标记、`.demo-unresolved` 和证据供现场核查。源端受理不等于目的收到；只有完整同包的目的缓存记录才标记收到，未观察到不等于丢包，允许边不代表实际路径。

本仓拓扑上传使用 `python -m tools.mobile_gateway.topology_upload --source http://127.0.0.1:8794/api/v1/lora/topology --state <私有持久SQLite> --interval 10`，要求现场接收服务和真实源已经就绪；云地址、站点和 HTTPS 由负责人确认，详细见 `CLOUD_TOPOLOGY.md`。业务包上传由 Studio worker 执行，不要另启动第二个持续 worker。

本地验证：`python -B -m unittest discover -s tests/mid_baseline -p test_demo_m077.py -v`；`node --test scripts/network-studio/engineering-demo.test.mjs scripts/network-studio/engineering-python-e2e.test.mjs`。测试使用假节点和回环 HTTP，不证明硬件、无线或云部署。Linux Pi 一键启动、systemd、串口锁及整机重启尚未验证；现有 `node_serial` 的 Windows 锁不支持 Linux，应使用已验证的 Linux 单 owner 采集路径或先完成适配。
