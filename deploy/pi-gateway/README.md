# 树莓派网关接收与拓扑上送

接收器复用已审的 Semtech UDP/LRN1 实现，HTTP 拓扑只监听本机，POST 下行被禁止。上传器复用现有 `network.topology` 发布协议。它只在网关确实被观测到时采集新快照；断网后按间隔重试新快照，不补传历史。安装本身不会配置网卡、修改 Wi-Fi/Tailscale、重启 node_reader、启动服务或访问服务器。程序使用 Python 3.8+ 标准库，在 Linux 上运行。

H 已在 NODE 02 的 Linux/Python 3.13 上验证隔离安装、启动器、同状态目录双实例锁、模拟断网恢复及上传器重启后的发布者身份和序号；另将 02 正在运行的接收器真实拓扑发送到**本机模拟服务器**，确认收到 02/03/04 快照。接收服务实际观察到有效 LRN1 报告。上述不是实际云端、网页或整机开机自启验证，也不代表所有 Pi 系统已验证。记录见主仓 `coordination/tasks/H-029.md` 的 M-079 段落；本文更新后仍须 C 对最终交付字节复审。

## 安装与配置

将本目录复制到 Pi 后，以要运行服务的普通用户执行（目标必须是不存在的绝对路径，安装器不会覆盖现有目录）：

```sh
python3 install.py --target "$HOME/.local/share/pi-gateway"
```

安装只复制文件、建立私有状态目录和生成 unit 草案，不启动或启用服务。若安装中断留下不完整目录，先人工检查并选新的目标；不要覆盖现有状态库。

编辑安装目录的 `settings.json`：填写现场实际 UDP 端口、本机 HTTP 端口、上传间隔（2–300 秒）、平台 `server_url`、`site_id` 和持久绝对 `state_dir`。示例站点预填 `lab_01`，服务器地址留空，不含现场地址或凭据；必须确认服务端配置的站点与现场一致，不一致时按负责人确认的站点修改。平台负责人必须先部署对应后端，确认站点、HTTPS 域名、证书和反代。非回环服务器只能用 HTTPS，遵循系统证书校验；HTTP 仅用于本机模拟。服务器尚未部署时不能声称真实上云。

现场先确认网关实际目标 IP/端口、接收网口及已有监听者。**本程序不设置 IP、路由或防火墙**；网口需设置时由现场负责人明确选择并保护既有联网。UDP 沿原接收器绑定全部 IPv4 接口，访问边界需现场审核；HTTP 仅为 `127.0.0.1`。不要并行启用旧接收器占用同一端口。非空令牌如平台要求，可通过服务环境中的 `NETWORK_TOKEN` 注入或安装目录的受保护 `.env` 设置，勿提交或打印；空令牌是否可用由平台配置决定。

## 手动运行和状态

在安装目录的两个终端分别运行下列接收器和上传器；如果已使用现有接收器，则保留它，仅将 `settings.json` 的 HTTP 端口指向该机现有拓扑服务，勿再启动同端口的接收器：

```sh
cd "$HOME/.local/share/pi-gateway"  # 若安装到其他目录，请相应替换
python3 run.py receiver --config "$PWD/settings.json"
```

```sh
cd "$HOME/.local/share/pi-gateway"  # 与接收器使用相同安装目录
python3 run.py uploader --config "$PWD/settings.json"
```

将下面示例的端口替换为 `settings.json` 中的 HTTP 端口后，在本机另一终端读取：

```sh
curl --fail 'http://127.0.0.1:8780/api/v1/lora/topology'
```

接收器检查 `receiver.worker_state` 是否为 `running`；HTTP 可用不证明 UDP 已绑定，端口冲突可能持续 `recovering`。`gateway_observed` 和 PULL ACK 只表示网关报文被观察，节点验收须看实际 LRN1 和节点报告。`route_ready` 是原接收器观测字段，不能视为本包支持下行。

上传器日志 `uploaded` 是服务端确认该快照，不代表浏览器或物理链路已验收；`unavailable` 表示未确认，检查源、站点、证书、网络和服务端状态。没有网关时不会伪造在线快照；平台上次数据的时效由服务器和页面判读。端口冲突、错误配置或证书问题不会通过重启自动解决。

状态目录含 SQLite 发布者 ID、注册请求、epoch、递增序号和本机锁，必须持久保存且仅本运行用户可写。锁只覆盖共享此状态目录并使用本启动器的本机实例，不能防止其他主机或旧入口操作。停止旧实例前不要复制或迁移状态；状态丢失、回滚、站点被其他实例接管或服务器 409 时保留现有状态并由负责人检查，不删除数据库、不盲目换代。时钟回拨及明确换代的原协议操作参见仓库 `docs/network-studio/CLOUD_TOPOLOGY.md`；操作前必须停止该站点其他发布者。

## 自启动和回退

安装目录 `systemd/` 含使用绝对路径生成的两个 **用户级** unit 草案；安装器不启用它们。由 H/C 审查运行用户、路径、端口和环境后，现场负责人在运行账户下检查并复制 unit；若已存在同名文件，先比较和备份，不覆盖未知服务。以下以默认安装目录为例：

```sh
install -d -m 700 "$HOME/.config/systemd/user"
if [ -e "$HOME/.config/systemd/user/pi-gateway-receiver.service" ] || \
   [ -e "$HOME/.config/systemd/user/pi-gateway-uploader.service" ]; then
  echo '同名单元已存在，请先检查，停止此步骤'
else
  cp -n "$HOME/.local/share/pi-gateway/systemd/pi-gateway-receiver.service" "$HOME/.config/systemd/user/"
  cp -n "$HOME/.local/share/pi-gateway/systemd/pi-gateway-uploader.service" "$HOME/.config/systemd/user/"
fi
```

确认两个 unit 均为本次安装生成的内容后，再执行：

```sh
systemctl --user daemon-reload
# 确认端口无冲突后，按需要启动相应单元
systemctl --user enable --now pi-gateway-receiver.service pi-gateway-uploader.service
systemctl --user status pi-gateway-receiver.service pi-gateway-uploader.service
```

已存在接收服务时，只启用 uploader 并确认其 HTTP 端口指向已有服务。可使用 `journalctl --user -u pi-gateway-uploader.service` 检查上传日志。若要求用户未登录时启动并持续运行，通常需要该账户的 user manager 随系统启动及 **linger**；先通过 `loginctl show-user "$USER" -p Linger` 检查，是否启用由现场管理员决定。此配置以及整机重启后自动恢复尚未实测，不能仅凭 unit 为 active 就认定开机自启已通过。`network.target` 不证明目标网关或 HTTPS 已可达；若需要系统级 unit 或用户 systemd 不可用，按现场配置另行审核。

回退只停止/禁用本次新建的两个 unit，恢复现场原接收服务；保留配置和状态库，按现场原状态恢复端口所有权，不按进程名杀进程。不要替换未知 unit。更换新版本需先停止旧进程，保留并备份状态，再由负责人选择迁移方案；安装器不做覆盖升级。

## 隔离验证

在**源码包目录**运行 `python3 -B -m unittest -v test_integration.py`，使用临时目录、回环 HTTP/UDP 模拟，不连接设备或线上；安装器不会把测试文件复制到目标。`test_receive_only.py` 在 M-078 独立证据中验证原接收包装器。H 已在 02 验证 Linux 启动器、互斥、模拟离线恢复与上传器重启持久身份；用户服务 linger、整机重启和真实平台上云仍须分别验证。
