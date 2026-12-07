# RHF2S008 网关通过树莓派接收和上云

旧网关使用 Semtech UDP 向网关配置的目的地址转发数据；连接它的树莓派运行同级 `../pi-gateway` 的接收器和上报器。上报程序不要求旧网关安装 Python 或提供 HTTP。旧网关目前未连接，当前配置和实机可达性尚未核验。

## 部署步骤

1. 现场负责人只读核实旧网关当前 UDP 目的 IP、端口，以及树莓派连接接口、地址和路由。历史记录曾使用固定目的，不能假定旧配置仍然有效，也不能只靠监听改变发包目的。网卡如需调整，由现场负责人明确配置并保留既有 Wi-Fi、Tailscale 和其他服务。
2. 将同级 `pi-gateway` 目录放到连接网关的树莓派，以普通用户在该目录执行：

   ```sh
   python3 install.py --target "$HOME/.local/share/pi-gateway"
   ```

   安装目标必须不存在；不会覆盖既有安装，也不会修改网络或启动服务。要求 Linux、Python 3.8+ 和系统 CA 证书。树莓派本地端口不能与原接收服务冲突。
3. 按 `../pi-gateway/README.md` 编辑安装目录的 `settings.json`，将 UDP 端口设为网关实际目的端口，设置本机 HTTP 端口、上传间隔和持久状态目录。`site_id` 示例为 `lab_01`，须与平台站点一致；`server_url` 默认空白，由平台负责人部署后填写实际 HTTPS 地址。上报器沿用空令牌 demo 合同；若服务器已配置令牌，须提供匹配令牌。不要提交现场地址、凭据或状态库。
4. 根据 `../pi-gateway/README.md` 以独立终端启动 receiver 与 uploader，或经现场审核使用生成的 systemd 用户级单元。HTTP 仅监听树莓派本机、下行 POST 被拒绝；UDP 按接收器原实现监听所有 IPv4 接口。是否能在用户未登录时开机自启取决于 user manager 和 linger，尚未验证整机开机恢复。
5. 在树莓派本机查询 `/api/v1/lora/topology`，核对 `receiver.worker_state=running`、网关报文、有效 LRN1 帧和节点报告。PULL/ACK 心跳不等于收到节点数据；上传 `uploaded` 只表示服务器确认快照，不证明网页或无线链路已验收。没有兼容或新鲜的数据时保持未知。停止和回退方法见 `../pi-gateway/README.md`，必须保留持久发布者状态库。

## 历史版本边界

`simulation/results/20261115-M-053-gateway-adapters/legacy-contract/LEGACY_CONTRACT.md` 记录旧 RHF 曾按 Semtech v2 将数据发送到固定目标，且网关本身无需 HTTP；历史配置不代表当前设备状态。旧机历史为 Raspbian 8/Jessie，记录涉及 Python 3.4 兼容目标和旧机缺 Python 3 的情况，当前实际版本须现场核实。部署仓的 `app/gateway_setup/private_deploy.py` 和 `runtime/gateway/manifest.json` 中 `jessie-armhf-v1` 私有运行时为 `candidate-static-only`，未在目标 ARM 验证，不能据此声称满足新上传器 Python 3.8+、TLS 或可在旧机运行。

## 隔离测试

在源码的本目录运行 `python3 -B -m unittest -v test_legacy_rhf.py`；测试需要同级 `../pi-gateway`。它用临时目录与本机回环模拟 Semtech v2 PULL/PUSH、ACK、LRN1 及模拟服务器上报，不连接设备或 ECS。Windows 下测试直接运行接收和上传模块，不验证 Linux 启动器、flock 或 systemd；Pi 上的旧网关物理连线、实际地址、射频和云端部署仍待各自验证。
