# systemd11 隔离验证

本目录基于 systemd10，不是现场运行版本。模拟故障仅使用临时 SQLite 与假 fcntl；真实 POSIX flock、硬断电、systemd 和板端仍待 H 验证。

- Windows `python -B -m unittest test_migration_crash test_bootstrap_new_state test_startup_preflight test_legacy_journal_migration test_single_resolution test_service_environment test_one_owner test_render_embedded_unit test_stage_dispatcher test_cloud_startup test_linux_supervisor test_remote_control test_two_source_once`：81项，70通过、11项POSIX跳过（随后只新增guard损坏测试）。
- 最新 `python -B -m unittest test_migration_crash test_startup_preflight test_legacy_journal_migration test_bootstrap_new_state`：21项，17通过、4项POSIX跳过。模拟迁移 prepared、每个创建前后、同步前、完成前、SQLite完成更新失败、fsync失败、原库身份变更及guard缺失损坏；需注意 Windows 测试用假锁，不证明真实跨进程排他和掉电。
- E1 Java02 JAR SHA256 `a65a1d23847e8b984488ba56fbcc05977741c08768c51c3ec1e61513f85427be`，执行 `test_java_single_resolution.py`：真实Java/H2 + 合成原state HTTP组合通过；为旧单包审计接口，不等于真实节点测试。此组合在本次更改末尾只增迁移guard负向测试前执行，未覆盖实际Linux supervisor。
- H 10版原fixture缺demo身份导致3项失败，H独立诊断补合成身份后7/7通过；11正式修正fixture并增加全新安装先固定demo身份，11最终字节尚须在Pi隔离环境重跑。
