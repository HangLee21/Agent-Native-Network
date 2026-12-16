# 现场升级包 · 2026-12-16

供已安装 EoRa 节点读取服务和 RisingHF 独立网关的站点升级。两个分支的 `deploy/field/` 目录按同一 Git 树发布。程序可离线校验，实际设备绑定、密钥、数据库、采集结果和 ARM 运行时由站点保管。此目录不提供空白系统镜像。

## 选择入口

- 本版固件是 [firmware/mid_edge.bin](firmware/mid_edge.bin)，配套清单为 [release.json](release.json)。部署分支根目录的 `FLASH_REMOTE.cmd` 和 `firmware/` 仍服务于旧交付包，升级本版请勿混用。
- EoRa 节点读取飞控 GPS，经 LRN1 的 20 字节 GPS 块上报。RHF2S008 在网关本机接收、记录和上传，接入路由器即可独立工作。无需另设树莓派 16 作网关。NODE 编号、主机编号和飞控 SYSID 分开配置。
- 网页和服务端历史查询由 ControlSystem 管理。此处升级不更改服务器数据库、页面或飞控参数。

## 离线检查与生成

在本目录使用 Python 3.10+ 和 GCC。检查工具只用合成数据和临时目录。

```sh
python -B check.py
```

复制 [example.json](example.json) 到仓库外，使用私有目录，在现场核实后替换所有示例值。示例 MAC 和 EUI 为虚构值。每台树莓派单独选 `rover`、`node`、`sysid`，所有设备共用同一份 `nodes` 频点表。填真实网关 `eui` 和归档服务地址 `archive_host`，不含协议头。使用新的输出目录。

```sh
python -B prepare.py /private/site.json /private/new-release
```

输出包含 node、gateway、control、units 和 radio.json。工具不登录设备、不写串口、不自动启用服务。生产配置不得入库。部署前须确认现场空闲、保存旧代码与配置、备份原持久状态，保持同一站点唯一上传进程和唯一控制执行进程。切换后若序号已经推进，回退程序时保留最新状态，不能直接恢复旧数据库。

## 节点与频点

1. 对照节点 `info`、USB 硬件身份、飞控心跳 SYSID 以及网关信道表。仅适用于配套 ESP32-S3 4 MB 设备。核对 0x8000 处 4096 字节分区表与交付文件完全一致，备份原应用，释放节点 USB 串口后只更新 0x10000 的应用并读回校验。不得擦除整片、写分区表或 NVS。若目标、分区或备份有疑问，停止切换。
2. 节点读取服务独占 USB，保留原服务用户及串口参数。使用生成的 node 目录，保持原服务的控制套接字与数据路径。GPS 服务模板对应 /opt/主机名-gps/telemetry.py，运行用户 rover。飞控串口仍由原 MAVLink 桥独占，按生成的 mavlink_bridge.py 做差异核对，只合入本地非阻塞镜像。桥原有 UDP 双向转发必须限于可信网络。GPS 采样自身只读，不向飞控发命令。
3. 核对生成的 radio.json，通过现场已有节点维护入口设置频点和 1000 ms 抖动，随后读取状态确认。频点单位在 nodes 表为 kHz，在下发配置中为 Hz。当前配置为 SF7、BW125、10 秒周期。支持 470.0、470.2、470.4、470.6、471.1、471.3、471.5、471.7 MHz。只有网关配置和本地频谱许可都匹配时才使用。多个节点可共用频点，随机抖动只能减少同时发射。
4. 示例三频交叉检查用 NODE 09 / 10 / 16 对应 471.5 / 470.0 / 470.2 MHz。470.0 为兼容频点，其他频点须同时符合节点号、MAC 和最近实收调制信息。变更频点后核对节点真实上行和网关解码，另行验证下行收件。

## 网关更新范围

按 units 中的路径和已有服务逐项核对。模板依赖现有用户、systemd、ARM Python、网络与私有配置，不能把全部文件直接覆盖到现场。

| 组件 | 放置与核验 |
|---|---|
| gateway/tools/flight_link | 放入接收服务的 PYTHONPATH。包转发器目标为本机 UDP 1680，接收服务 HTTP 限于回环 18780。核实 EUI、心跳和递增的节点报告。 |
| gateway/rhf_bridge.py | 本机桥从 18780 读取，在回环 8780 提供拓扑。继续使用已有受限控制凭据。 |
| gateway/run.py 与 tools/mobile_gateway | 用于 uploader 子命令，沿用 settings.json、原站点和 publisher 状态。确认服务器返回 ACK 和上行序号递增。独立 RHF 使用上面的接收服务。 |
| gateway/recorder.py 与 sync.py | 每 5 秒写一条带 UTC 时间的拓扑，按小时分文件。1 GiB 上限触发停止，旧文件保留。续传只发送完整行，保留 progress.sqlite3 与原记录路径、文件身份。使用专用受限 SSH 密钥和已核验的主机密钥。 |
| control | 在原嵌入式工作台中同步更新三个适配模块，保留原执行器、站点、映射和未决任务。与接收端同时使用同一版信道表。tests/fixture_worker 仅供离线回归。 |
| units | 核对安装路径、用户、权限及配置后在目标机逐项做 systemd-analyze verify。已有 VPN 身份和状态不得重复初始化。 |

GPS 约 5 秒过期，无定位时保留状态，不填坐标。定位有效时历史快照含经纬度和海拔米数，回放粒度受采样间隔限制。208 字节帧带 GPS 可容纳 7 条邻居，同时带状态时为 5 条，其余轮转。检查归档时对照 UTC 时间和原始快照，勿将网关 ACK 当成目的节点收件。

## RHF 开机校时、异常修复与历史补偿

此改动只涉及独立网关。接收、节点、飞控和网站无需随之升级。安装安排在现场空闲时，先保存原程序、服务配置、时钟配置、原始记录和进度库的一致备份。

1. 确认原 ntpd 使用启动参数 `-g`，保留已有时间源，检查 `/etc/ntp.conf` 已含 `server 203.107.6.88 iburst` 和 `server 162.159.200.123 iburst`，避免重复添加。检查 `/bin/systemctl` 和 `/sbin/fake-hwclock` 可执行。网关需允许访问 UDP 123。更换时间源时同步核对 clock_guard.py。
2. 将 gateway 中的 `ann_clock.py` 和 `clock_guard.py` 安装到 `/opt/ann-clock/`，创建 `/var/lib/ann-clock`。两个目录归 root 所有，权限 0755，脚本 0644。确认 ARM Python 包装器、运行库和父目录归 root 管理，普通账号不可写。安装生成的 `units/ann-clock.service` 到 /etc/systemd/system，核对 systemd-analyze verify，执行 daemon-reload 和 `systemctl enable --now ann-clock.service`。先核实日志偏差和当前启动编号的 first、latest 文件，再切换上报。
3. 先暂停 ann-local-sync，再短暂停止 ann-local-recorder 和 ann-local-uploader。将 `ann_clock.py` 分别复制到网关的 recorder.py、sync.py、上传器 run.py 旁边。按原路径更新 recorder.py、sync.py 和上传器 tools/mobile_gateway/topology_upload.py。保留原 settings、密钥、站点和数据库。在这三个服务中合入模板新增的 Wants、After 和 ANN_CLOCK_DIR，保留现场命令行。检查服务文件，daemon-reload 后先恢复 recorder，再恢复 uploader 和 sync。无需重启其他服务。
4. 验收 `journalctl -b -u ann-clock -u ann-local-recorder -u ann-local-uploader -u ann-local-sync`。核实原始文件继续增长、云端采集与接收时间接近、序号递增、历史可按修正后的时间查询。开机早期如果还没有时间源，先检查原始记录。现场自行断电前应另行确认业务空闲。
5. 回退时先停这三个服务。保留全部记录、时钟目录和最新进度，尤其不能用旧库覆盖已经推进的序号。尚有 pending 行时保留新版 sync 和校时服务，或暂停续传。旧版 sync 不识别待补时记录，会按错误时间归档。核对待补时记录已处理后再按备份恢复旧程序与服务配置。

### 行为与限制

- 守护进程开机查两个固定时间源，只有一个响应或两者冲突时再查备用池。至少两个不同 IP 的估计相差不超过 300 毫秒才采纳。无共识时退避重试，最长约每分钟一次。NTP 本身未做密码学认证。系统时间仍由原 ntpd 管理。若服务停止则尝试启动，偏差超过 1.5 秒且连续两轮时间参考稳定时请求重启 ntpd，修复间隔至少五分钟。误差不超过 0.5 秒时每小时最多保存一次 fake-hwclock。
- 每条记录保留 `gateway_clock.wall_at`、Linux 启动标识和开机计时。实时上报按本次开机最近一次时间参考推算 UTC，未取得参考或失去参考超过六小时则暂停实时上报，参考恢复后自动继续。不会重置发布者或覆盖已有未来时间戳。网关保留原接收与 GPS 年龄，过期的定位仍按过期处理。
- 校时前的记录先落盘。同步时按同一次开机首次校时的 UTC 加上开机计时差计算 `observed_at`。估算记录标记 estimated，basis 区分 backfill、ntp 和超过三分钟未重新校时的 holdover。长时间离线可能有漂移。若整次开机都没取得时间参考，记录保留待核，不套用下一次启动的时钟，其他文件仍可续传。不要删除时钟目录或原始文件。1 GiB 容量限制依然生效。
- 历史归档仅在服务器确认接收后按原始字节推进。旧格式和已上传历史保持原样。离线导出可用 `python3 export_clock.py 原始文件 新副本.jsonl --anchors 时钟目录`，需要原始文件对应的时钟目录。输出不得放回同步输入集合。工具拒绝覆盖文件或导出缺少参考的待补时记录。

## 固件构建

使用 ESP-IDF 5.5.1 和 esp-14.2.0_20241119 工具链，在已加载 IDF 环境的终端中，使用新的外部构建目录。SDK 配置使用交付副本。保留源码原始字节，构建 ID 含源码摘要。

```sh
mkdir -p /tmp/field-build
cp firmware/sdkconfig /tmp/field-build/sdkconfig
idf.py -C firmware/src/field_agent/idf -B /tmp/field-build/out -D SDKCONFIG=/tmp/field-build/sdkconfig reconfigure
ninja -C /tmp/field-build/out -j 2
```

实刷应用 SHA-256 为 `175bbe9e9793ed9e0e8e9c668d576b6fdd754cc26ea96aeeb32d257df0457f20`。重新编译时 Git 版本、构建时间和对应校验字段可能改变。发布时核实构建 ID 和交付文件摘要，现场仅采用已经确认的发布镜像。
