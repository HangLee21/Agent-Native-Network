# systemd12 隔离验证

此候选基于 systemd11，仅调整 systemd unit 路径生成、对应测试与说明；未连接设备或部署服务。

Windows `python -B -m unittest test_render_embedded_unit test_service_environment test_migration_crash test_bootstrap_new_state test_startup_preflight test_legacy_journal_migration test_linux_supervisor`：32 项，20 通过、12 项 Linux/POSIX 跳过。覆盖不加引号的空格 WorkingDirectory、各参数恶意字符拒绝、原迁移故障回归。

实际 Linux `systemd-analyze verify` 是 `test_render_embedded_unit.test_real_systemd_analyze_accepts_space_paths`：构造内部带空格的目录并验证实际生成的 service，不启动或安装服务。本机 Windows 无 systemd-analyze、无可用 WSL/Docker daemon，该项已跳过；需 H 在隔离 Linux 运行并记录结果，不能据此声称真实 verify 通过。目标机器生成的实际 unit 还需 H 另行 verify。

H 对 systemd11 的 Pi 假状态 28 项通过是 11 字节的记录，不能自动归为 12 已验证。
