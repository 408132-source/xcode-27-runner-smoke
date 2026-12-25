# Rootless DEB packaging

## 最终安装形态

面向当前 RootHide/Dopamine 目标，最终交付定为**一个组合 rootless DEB，用户只安装一次**。它将包含标准 `Minis.app`（含 Share Extension、File Provider 和 Widget）以及单独受限、单独签名的 Rootless Helper；两者通过固定版本 IPC 协作。IPA 可作为 App 构建/签名中间产物或标准 iOS 分发变体，不要求用户再单独安装 IPA。

组合在一个 DEB 里只统一安装和版本，不合并权限边界：App 仍按 iOS 的 App 身份运行；Helper 只暴露逐项 allowlist 能力，不能接受任意 shell/命令。写文件、包管理、服务控制、进程信号、respring 和 reboot 仍逐次确认，并由 Helper 独立校验目标、参数、时效和一次性审批。DEB 本身不授予完整 root。

当前 App 侧 IPC 草案在 `src/ios/RootlessControl.swift`：请求包含 action、目标、会话、能力修订、结构化参数和最多 120 秒 TTL；参数按动作区分（文件路径限定 `/var/jb/` 并拒绝路径穿越，包 ID/服务标签使用白名单字符，进程信号与日志行数有上限）。审批绑定完整请求和能力快照，由 actor 单次消费。transport 接口现只提供 `probeStatus()`，不暴露通用 execute/命令入口；typed Helper 响应只允许报告 `deviceStatus`。

`RootlessHelperCore` 是无设备副作用的离线状态处理核心：只接受 `deviceStatus`，其余 13 项动作均拒绝；未认证输入不返回状态。请求与回复绑定目标、会话、能力修订和有效期，并拒绝未知字段及重复键。测试传入的 Bundle ID 不是进程身份证明；当前没有系统认证适配器、真实设备服务或可用 transport。App 内一次性审批也不替代跨进程身份认证。

## 当前可生成的产物：静态 QA 包

**正式组合 DEB 当前禁用。** 即使 `--receipt` 提供与 App 树匹配的回执，也不会生成正式包。解除阻断需要独立 Helper、可信的 App／Helper 签名验证，以及目标环境的部署和身份认证证据；目前没有可安装的组合包。

`--unsigned-qa` 仅用于离线检查 `Minis.app` 和三个扩展的载荷结构，不验证 Apple 签名：

```sh
python3 scripts/package_minis_rootless_deb.py \
  --app /path/to/Minis.app \
  --unsigned-qa \
  --output /path/to/Minis-static-qa.deb
```

QA 包 ID 为 `com.openminis.minis.static-qa`，状态为 `UNSIGNED_STATIC_QA_ONLY`。归档只含 App 和清单，不含 Helper；`preinst` 会拒绝正常安装，没有 `postinst`。`/Applications/Minis.app` 是 QA 归档中的载荷位置，不是 RootHide 真机安装位置的验证结论。

可以只用 `--app … --print-app-digest` 读取版本化 App 树摘要，不生成归档。`--max-deb-bytes` 可限制最终 QA 归档大小，超限不写出目标文件。

## 明确禁止

- 没有 Apple 编译产物时，不生成可安装 DEB；
- 没有签名回执时，不生成可安装 DEB；
- `--unsigned-qa` 只用于离线载荷测试，产物标记为 `UNSIGNED_STATIC_QA_ONLY`，禁止安装；
- 不把完整 root 权限暴露给模型、网页搜索、Browser Use 或子代理；
- 设备安装、信任、加载、重启仍是独立审批边界。

当前 Apple hosted runner 仍未分配，因而当前只能交付源码、打包器和离线校验，不能声称已经有可安装 DEB。
