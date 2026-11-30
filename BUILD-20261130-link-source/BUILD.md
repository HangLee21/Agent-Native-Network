# BUILD 20261130 link-source
- sha256 5426B16FCC1FF6BD3BAF4558DE6021CAF2C8D7B6DF75987E0C52DC134F76535D
- neighbors: nd_peer 增加 src；新增 nd_host_report() 供主机上报链路
- lrn1_frame: 邻居行第 18 字节 = link source（0 espnow / 1 wifi_host / 2 lora24）
- app_main: 新增 neighbor_report 命令；修复 lora_send_* 两处编译告警
