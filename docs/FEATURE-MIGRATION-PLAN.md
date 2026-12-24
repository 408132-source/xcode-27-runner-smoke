# R6 主线直接改造计划（只读调查）

## 基线与边界

- **已核实**：报告基准为 `openminis-latest-direct-r1` 的 `main` HEAD=`91901db77349579890c2449d607a19e93caf5274`（标签含 `1.16` / `ios-v1.17-beta-build16`）。本次只更新本报告；未改 Swift/Xcode/脚本、未构建/跑 CI/联网写入/签名安装/触碰设备。若工作树出现其他 source diff，均保持原样，不在本交付中 reset、覆盖或据其推断本报告改动。
- **旧候选仅供行为对照**：`current-r6-fusion-r5/share-route-r1/tree` 的 HEAD 与上述主线 SHA 相同，但工作树有大量 staged/unstaged 改动，包含 feature 实现、测试脚本、`default_mount/usr/local/bin/minis-*` 和 `deps/build_ish.sh` 等。它不是可直接合并的上游提交；本计划不复制、应用、挑拣或以其作构建输入。它可帮助辨认旧行为和测试关注点。
- **证据等级**：下文“现状/路径”是当前主线源码事实；推荐项是设计推断，须在实施时用测试确认。真实 Files、网络供应商、iOS UI 和设备行为本轮均未实测。

## 七项功能：主线状态、第一断点和最小直接改造

| # | 请求 / 当前主线事实 | 真实入口、接口、所有权/失败与建议 | 最小验收与依赖 |
|---|---|---|---|
| 1 | **Files/Share Extension 文件进入当前聊天**。主线已经有 Share Extension、App Group handoff 和明确的前台会话路由；通常是已具备，而非把旧补丁搬进来。 | `ShareViewController` → `ShareViewModel.processExtensionItems/save` → `SharedContainerStore`（App Group `pendingShare` + 文件目录）→ `minis://share` / `DeepLinkRouter` → `ShareCoordinator` → `ContentView.processPendingShare` 与 `foregroundShareTarget` → `AIChatView.injectPendingShareIfNeeded`。Extension 以 `@MainActor` 处理 provider；文件在共享目录，聊天 VM 取用后清理。热启动先路由当前可见聊天；无前台聊天才新建会话；buffer target 防止后台挂载的聊天误收。失败边界：部分 `copyItem` 用 `try?`，可能先记 attachment 再因目标文件不存在而静默跳过；成功 handoff 后的全目录清理也要避免并发分享互删。建议只补复制成功/失败可见反馈和“恰好一次”回归，不重写已有路由。 | 现有 `ShareBufferTargetingTests.swift`、Standalone `PendingShareRecoveryTests.swift` / `ShareOneLinkTests.swift`；增测 Files 的 item provider 文件、当前会话不导航、无前台时只开一个新会话、复制失败不伪报成功、重复 URL/双唤起不丢/不重复、第二次分享与清理边界。候选树有同一链路的额外差异，不能据此假定主线尚缺路由。 |
| 2 | **Persona + per-session permissions**。当前 SOUL 是全局：`SoulStore` 管理内存目录 `SOUL.md`；`SystemPromptBuilder.identitySection()` 会读全局 name/style/body，由 `AIChatViewModel+SystemPrompt.baseSystemPrompt` 调用。主线没有统一的会话 permission profile/工具交集门禁；但 `MCPStore`/`SkillStore` 已有 SQLite 会话覆盖模式，`SessionMCPsView` 是现成 UI 参照。 | 第一断点是 VM 的 system prompt 和 tool schema 没有会话级人格/权限上下文。建议保留现有全局 SOUL 行为作 `inherit`，会话人格仅存 profile 引用/覆盖，不让切换一条聊天改写全局 SOUL；权限先定义受限模式及明确定义的工具 allowlist，以 ChatStore/现有 session DB 作为 session 所有权，不只靠全局 UserDefaults。schema 构造时隐藏禁用工具，dispatcher 在调用前重查，文件操作另在 `AIChatViewModel+FileTools`/`FileToolIO` 做规范化 workspace 边界；helper 的会话身份与 filesystem parent identity 均取交集，不能扩大权限。默认建议：旧会话不回填、功能明确 opt-in，未配置继续旧行为；限制模式一旦生效则 fail-closed。 | 新增纯规则测试：inherit、profile isolation、旧会话、draft→session、子 agent/父 filesystem 交集、工具 schema 与 dispatcher 同步、`../`/symlink 绕出 workspace 被拒、设置关闭恢复旧兼容行为、取消/重试不泄权。候选的 `SessionPermissionModeTests.swift`/`SystemPersonaOptInTests.swift`只作测试意图参照，非主线现有测试。与 #4 共用“会话授权策略”边界，但不等同。 |
| 3 | **Provider User-Agent selector**。已存在可选 `ProviderInstance.customUserAgent`，旧 JSON 缺字段解码为 nil；详情页 `ProviderInstanceDetailView` 是自由文本编辑，不是 preset selector。`supportsCustomUserAgent` 限定自定义 base URL 的兼容 provider，OAuth/协议固定 UA 不应被覆盖；`LLMProviderFactory`、`ProviderConfigStore` 已将值送入模型/请求路径。 | 断点在“选择器 UX/配置 enum 与现有可编辑字符串”的映射，不在网络基础设施。建议以向后兼容的 profile（Minis default / 受支持预设 / custom）映射到现有请求接口；未知/空值映射 default，不改 OAuth 固定头。配置由 ProviderInstance/ProviderConfigStore 持有，保存后请求重新构造/会话池按 UA 隔离；不得在 UI 选择后只更新展示。 | 测 preset→序列化→decode→请求头；legacy nil、空白、未知值；官方端点与 OAuth 不出现覆盖，自定义兼容端点可覆盖；切换 selector 不污染其他 provider。候选改动涉及该详情页/ProviderInstance，但主线已有字段，应做增量而非新存储重复字段。 |
| 4 | **逐操作 jailbreak/rootless 批准**。主线有 `user_ask` 的交互确认卡（`UserAskCore` / `AIChatViewModel+UserAsk` / `UserAskCenter`），但它是模型可调用的通用工具，不是每个受特权副作用的强制 host-side gate。`InjectedTweakSelectorGuard.m` 是 tweak selector 防护，不是 root 操作桥。当前 iOS 源未找到可执行的 jailbreak/rootless 操作 transport。 | **首个断点是不存在具名操作→授权→执行的生产路径**，不能把 iSH `/bin/sh` 等同 iOS/root，也不能仅加确认 UI 就声称安全。先列举经授权的 action 和真实 transport；执行前以不可伪造 request ID、精确目标/影响、当前 session policy、单次确认/短 TTL 再验；拒绝、超时、离开聊天、设置变更立即取消。传输后超时属于结果不确定，绝不自动重试；只记录最小 receipt，不存 allow-all。无 transport 时安全结果是“不执行并说明不可用”。 | 先用 fake transport 纯逻辑测试 approve/deny/cancel/过期/重复/队列/设置变更/不确定结果；之后才可做单独授权的真实设备测试。候选 `PrivilegedApprovalCore` 的生产 transport 是 `UnavailablePrivilegedTransport`，不能当作现成物理设备能力。与 #2 授权交集相关；设备写入授权另行确认。 |
| 5 | **Tools 页 Common/Advanced 分组**。主线 `ToolsSettingsView` 目前只有 Browser Use 和 User Interaction；`AgentToolSwitch` 有 browser/agents/userAsk 三项，agents 开关由 Sub Agents 页所有，代码明确不在 Tools 页重复。没有六个 engineering toggles 的主线 UI。 | 先定分类再改 `ToolsSettingsView` 的 SwiftUI sections/DisclosureGroup；保留当前默认、描述和子选项，不因折叠影响 `AgentToolSwitch`/prompt schema/dispatcher。建议 Common 放 Browser Use 与 User Interaction；Advanced 放新增 Web Search 等高成本/不常用项目。若将 agents 搬页，需同时改 Sub Agents 所有权与入口，非最小范围。 | 验收：分组展开/折叠和 VoiceOver 可达；toggle 改变仍由 schema、系统提示、dispatcher 同步门禁；通知拒绝提示和 timeout 子项不丢。#6 决定后再定 Advanced 内容，避免先排 UI 后返工。 |
| 6 | **Web search（参考 1.17 行为）**。主线有 `browser_use`，但未见 `web_search` schema、tool switch 或 dispatcher case；浏览网页不等于结构化搜索结果。 | 生产入口依次为 `AgentToolSwitch` → `AIChatViewModel+ToolDefinitions.makeAgentTools` → `AIChatViewModel+ConcurrentTools` dispatch → provider 请求/解析。建议独立纯规则 adapter，复用已有 provider credential/model/group 路由，不另造 secret store；搜索默认 opt-in，明确显示实际 provider/费用与不可用原因；限制 query/response 大小、验证 HTTP(S) citations、网页按不可信输入处理。对网络 timeout/账单状态不确定不自动换 provider 重试；取消/禁用后迟到回调不得写入消息。候选的 OpenAI/xAI/OpenRouter 方案只是参考范围，不等于主线能力或必须采用的供应商列表。 | 无网络纯测试：参数/布尔与小数边界、request body、provider unsupported、citation URL/大小/重复、空 evidence、超时不重试、取消及 mid-flight disable；再单独做经授权的网络集成测试。与 #5 工具页分组关联；Provider UA 选择需确保搜索只在 adapter 明确支持时复用。 |
| 7 | **截图启发的实时 run/context/token dashboard**（已新增请求；现又明确询问 AOJIT/JIT 是否可显示）。主线已有 `AIChatViewModel.isProcessing`、发布的 `toolSnapshots`、`ToolBlockStatus`；`contextUsage` 会在每次 API call 返回时更新，支持 compaction 后重测；`sessionTokenStats`/`TokenUsageSheet` 已展示 context、窗口、输入/输出/cache、速度、循环数，但当前是从 trailing menu 打开的统计页。会话累计 token 字段多数不是 `@Published`，因此不保证每个 stream delta 都刷新。JIT 侧 `ISHKernel.aojitStatusReport()` 有原始 runtime 报告；样例含 `mode`、`AOT: on/off`、images accepted/rejected 与 ABI、累计 translated/looked-up blocks、AOT installs/moved、per-module blocks/hits/moved。现有 `AOJITRuntimeStatus` 只解析 accepted/rejected/ABI/per-module coverage，尚未形成可直接绑定 UI 的模式枚举。 | 最小 UI：在现有 Token Usage 入口上扩展小 sheet/panel，显示 idle/LLM streaming/tool running/compacting/failed、当前模型、context used/window/%、会话 input/output/cache、输出 tok/s；缺失 provider usage 显示“—”，不伪造 0。复用 `AIChatViewModel+ContextUsage`、`ChatModels.ContextUsage/TokenUsage`、`TokenUsageSheet`；不要重建整页或把计量字段全设为高频 Published。建议增加单个节流 `@Published LiveRunSnapshot`，在 SSE UI flush、API usage merge、tool start/end、compact/cancel/finish 等语义边界更新。**AOJIT 子项**：以后台读取/解析 `aojitStatusReport` 形成 truthful status；将 `mode`（运行时 JIT / AOT-only / off）与 `AOT: on/off` 分开显示，不能由 AOT flag 单独推断运行时模式：`mode: JIT`→“JIT runtime”；`mode: AOT images only` + AOT on→“AOT-only · images enabled”，同 mode + AOT off→“AOT-only · images disabled”；只有 `mode: off` 才标“Runtime off”。kernel 未 boot/无 report→“Shell not running / not connected”；报告格式不可识别→“Unknown”。“not connected”只表示当前 Shell/transport 不可读，不推断设备身份。可以展示带作用域的累计 `AOT hits / translated blocks` 和 moved 数，并注明“container runtime since boot / sampled code blocks”；尚未加载或无样本时显示“no sample yet”，不得显示 0% 作为性能结论。`AOJITShellStats` 的 before/after 计数是全局 runtime counter；并发 shell 会混入，终端/后台 daemon 不覆盖，block 数不是执行次数/CPU 时间。**不可把 coverage/hit ratio说成 speedup；只有独立、同设备/同版本/同工作负载基线实测后才可显示加速百分比。**读取 `jit_describe` 要避开主线程（已有 `AOJITShellStats.report()` 用 utility detached task）。 | 纯状态 reducer 覆盖 status 转换、provider 无 usage、context tier 70/80%、compaction、model window 改变、tool 错误/取消；AOJIT fixture 覆盖 JIT/AOT-only/off/空/未知、accepted/rejected/ABI、无 coverage 与 concurrent/global scope 文案，不连接真实设备。UI 验收在请求/工具进行中打开仍刷新，完成后回 idle，不干扰输入/滚动。现有 `ContextUsageHintTests`、`ContextUsageAfterCompactTests`、`UsageMetricsVectorTests`、`UsageAttributionClobberTests`、`AOJITTests.swift`可沿用；本轮无截图文件可用于像素对齐，视觉细节仍是提案。 |

## 最小直接改造顺序

1. **先守住已存在能力**：给 #1 补缺失附件/失败路径测试；#3 仅将当前字符串 UA UI升级为兼容 selector，先不变更网络协议；#7 复用已有 TokenUsage 数据加节流 snapshot/小面板。三者边界相对独立。
2. **再做策略基础**：#2 先定义 session profile 存储、权限交集和工具过滤的纯规则，再接 ChatStore、draft/session 生命周期、设置/UI、dispatcher 与文件边界；人格继承默认不改变全局 SOUL。
3. **再加工具及分组**：#6 作为新 schema+dispatch+provider adapter 独立落地并做无网络纯测试；之后 #5 把它和既有工具排入 Common/Advanced，不复制 Sub Agents 的开关。
4. **特权执行最后单独立项**：#4 仅在可验证、已授权 transport 和具名操作确定后接入；没有 transport 不添加“模拟成功”路径。Jailbreak/rootless 与设备写入需要另行范围/设备授权。

每一阶段只修改真实生产入口涉及的最少文件；纯规则放现有同域文件优先。若新增 Swift 文件，需同时登记 `Minis.xcodeproj/project.pbxproj`；勿把候选 `default_mount` 命令、构建脚本差异或旧测试 harness 误作 App 源码补丁。已有失败状态要有可见反馈，配置变更失败保持旧值；可撤回处用 additive fields/optional decode 或隔离的新 session record，避免重写/回滚用户的 SOUL、provider 或历史会话。

## 六个 Engineering 开关：重设计后的适用性与控制边界

### 结论先行：六个开关不是 OpenMinis 用户功能

当前 `main` 的 `src/ios/Views/Settings/ToolsSettingsView.swift` 没有这六项；六项只在冻结参考候选的 `EngineeringSwitches` 中出现。候选 UI 的 `@AppStorage` 初值、候选 `minis-features` 默认值，以及本机 `minis-features show` 返回六项全 true，均不能证明当前 `main` 已提供这些生产入口或能力。六项应被重设计为 **Minis 工程控制平面**，而不是让 Toggle 直接授权 shell、构建、MCP 或设备副作用。

本轮决策：保留稳定 ID 以便迁移旧设置，但换成能表达风险和范围的显示名；把项目诊断、迁移审计、MCP 查询放入“审阅”，把构建和缓存放入“执行”，把设备诊断单独放入“设备”。**全局策略是上限，项目策略只能收窄，不能越过全局关闭**；没有项目策略时显示“继承”，不能把全局 `true` 当作当前项目已获准。

### 推荐开关、默认值、作用域和确认级别

| 稳定 ID | 新显示名 / 分组 | 推荐默认与作用域 | 显式依赖及能力显示 | 需要的确认 | 能授权什么 / 明确不能授权什么 |
|---|---|---|---|---|---|
| `diagnostics` | **项目诊断（只读）** / 审阅 | 全局默认 **开**；项目默认继承，可按项目关闭 | 只显示当前 host 的 diagnostics 版本、项目根 canonical path、可读命令；缺 `minis-engineer` 或 capability 未知时显示“不可用”，不沿用旧的 enabled | 首次为外部项目开启时确认项目根；同项目只读复查不逐次确认 | 只允许识别、索引、诊断和读取报告；不能写源、改配置、启动 build、调用设备或网络服务 |
| `migration` | **迁移审计（只读）** / 审阅 | 全局默认 **关**；项目默认关，逐项目开启 | 显示目标目录、`.minisbak`/manifest 是否存在、版本和解析状态；缺 manifest 或格式未知即“无法审计” | 每个项目首次开启、以及目录/版本变化时确认 | 只读清单、校验和兼容性报告；不能恢复、删除、覆盖用户数据，也不能替代备份 |
| `mcp` | **工程 MCP 查询（只读）** / 审阅 | 全局默认 **关**；项目默认关；无 server allowlist 不可开启 | 显示 server 名称/身份、transport、只读声明、项目范围和 diagnostics 依赖；身份或只读契约未知即禁用 | 开启时确认 server、项目路径和可能的源码/元数据外发；换 server 或项目重新确认 | 只可向已批准的只读工程 MCP 发查询；不能执行 build、写文件、读密钥、调用未列出的 server |
| `build` | **手动构建与测试** / 执行 | 全局默认 **关**；项目默认关；只支持项目显式允许 | 显示构建系统、marker、信任状态、命令、输出目录和 `manual-run` 条件；不是 CMake/可信项目时阻断 | **每次运行**确认精确命令、项目 revision、输出和测试范围 | 仅授权一次人工发起的可信 CMake/Ninja build/test；不能授权 Xcode/macOS build、CI、签名、安装、加载、重启、设备写入或源代码修改 |
| `cache` | **构建缓存（派生物）** / 执行 | 全局默认 **关**；项目默认关；只能在 build 有效时开启 | 显示 ccache/缓存版本、隔离路径、项目 marker、key/revision 命中规则；任一项未知则 cache effective off | 首次开启确认缓存路径和保留策略；清除/迁移缓存单独确认 | 只允许写项目隔离的派生缓存；不能把缓存当作源、不能替 build 授权，不能跨项目复用或上传 |
| `device` | **设备诊断（只读）** / 设备 | 全局默认 **关**；项目默认关；按目标/能力进一步收窄 | 显示目标标识的脱敏摘要、transport、已声明的只读 capabilities 和连接时间；无 transport/能力证明即禁用 | 每个诊断会话、目标变化或 capability 变化确认 | 仅允许已列出的只读探针和状态读取；不能写设备、签名/安装/加载、重启、越狱/rootless 操作、改 JIT/AOT 或读取未列数据 |

`diagnostics=开` 只表示可以尝试只读工程诊断；它不自动打开其余五项。`build=开` 是“可以在下一次人工确认后发起一次构建”，不是持续授权。`cache` 依赖 `build`，但缓存失效时应退回**明确标注的无缓存构建**，不能静默换用别的缓存。`mcp` 至少依赖 diagnostics 的项目身份解析和 server 的只读能力声明；`device` 不因 iSH 中有 root 或某个 jailbreak 名称而获得能力。

### 统一实现契约：入口、所有权、线程、失败恢复

建议的真实调用链是：`EngineeringSettingsView`（`@MainActor`）→ `EngineeringPolicyStore`（全局 + canonical project override，原子持久化）→ `EngineeringCapabilityResolver`（每次执行前重算）→ `EngineeringCommandGate`（不可伪造 request ID、确认范围和 capability snapshot）→ 对应的 minis CLI / MCP server / device transport。UI 只改变策略；**不得由 Toggle 直接调用副作用**。

- 策略记录按 `stableID + canonical project identity + project revision` 保存；项目 A 的开启、缓存、确认 receipt 不得影响项目 B。全局关闭是 hard deny；项目路径、revision、server、device 变化都会使旧 receipt 失效。
- `@MainActor` 只负责设置和状态展示；诊断/构建/MCP/device I/O 在 utility/专用 actor 中运行，输出归属发起项目和 request ID。主线程不得等待 shell、网络或设备 transport。
- 每次执行前重新检查策略、路径、依赖和 capability；UI 上显示的“可用”不是授权本身。未知、过期、缺失、版本不匹配均 **fail closed**，具体显示阻断原因，不用 `false`/空报告伪装成功。
- 设置写入失败保留旧值并显示错误；构建/MCP/device 取消或超时不自动重试。结果不确定时标记 `unknown`，不把它当失败后成功，也不重放未知操作。缓存只清理本项目生成的临时目录；迁移审计完全不写数据。
- 任何开关都不授予源代码编辑、凭据读取、网络收费、CI、Xcode/iOS SDK、签名/安装/加载/重启、设备写入、AOJIT runtime 改变或用户数据恢复权限。上述动作必须走独立授权，不得隐藏在“高级”折叠项里。

### 逐开关第一断点与最小验收

这里的“第一断点”是实施时应先验证的真实入口，不是声称当前 `main` 已有该路径；当前主线尚未提供六项 UI/生产 gate。

1. **项目诊断（只读）**：断点为 `EngineeringCommandGate → minis-engineer identify/index/diagnose`；命令不存在、项目根不在允许范围或输出 schema 未知就阻断。最小验收：默认项目继承全局开时能得到只读报告且 `git diff` 不变；项目关闭时不产生命令；缺 capability 显示具体原因并可重新探测，不执行写操作。回滚是删除项目 override 恢复 inherit，不删除报告或源。
2. **迁移审计（只读）**：断点为 `Gate → manifest/.minisbak reader`，不是恢复器。最小验收：指定目录存在/缺失/损坏 manifest 三态分别显示 `ready`/`no manifest`/`unknown`；重复审计幂等；全程无 restore/delete/overwrite。解析失败保留原用户数据，关闭开关立即拒绝新的扫描。
3. **工程 MCP 查询（只读）**：断点为 `Gate → server identity/allowlist → read-only MCP request`。最小验收：未列 server、server 改称或读写契约未知均阻断；批准的 server 只能读已批准项目；断线/取消不自动换 server，迟到响应不能写入项目记录。回滚是撤销 project allowlist，不删除 server 配置。
4. **手动构建与测试**：断点为 `Gate → trusted-project/manual-run → minis-project run`，并保留 `--trusted-project --manual-run` 约束；这不是 Xcode 路径。最小验收：默认 off 不发命令；项目 on 但全局 off 仍阻断；确认内容必须包含 revision、命令、输出目录和测试范围；超时/取消不重跑且保留可识别的结果。回滚是关闭 project override/删除本次派生输出，不回滚源和历史会话。
5. **构建缓存（派生物）**：断点为 `Gate → build gate → marker/ccache/version/path`。最小验收：无 marker、跨项目 path 或版本不匹配时 cache 变为 off，并在 build 允许时明确走无缓存；缓存命中不得改变源码/测试选择；清除只能作用于本项目且需要再次确认。缓存损坏只丢弃该缓存，不回滚源或伪造命中。
6. **设备诊断（只读）**：断点为 `Gate → transport handshake → declared read-only probe`。最小验收：无连接或 capability 未证明时不发 probe；会话确认后只能调用 allowlist 中的只读探针；设备拒绝、断开、超时均显示 `unknown`，不重试写操作、不安装/加载/重启。回滚是结束 session 和清除短期 receipt，不触碰设备状态。

### 推荐决策表（本轮可直接采用）

| 维度 | 采用决定 | 理由 / 证据 | 未采用的候选行为 |
|---|---|---|---|
| 初始开启 | 仅 diagnostics 全局默认开，其余五项关 | 当前主线没有六项生产入口；host 六项全 true 只是本机状态，不是 main 能力证明 | 不复制候选的 migration=true、build=true，也不把 host 状态同步给应用 |
| UI 组织 | 审阅 / 执行 / 设备三组，显示 effective state + 阻断原因 + 依赖 | 把只读能力和副作用隔开，避免“Advanced”造成权限错觉 | 不把六项塞进普通用户 Tools 开关，也不重复 Sub Agents 所有权 |
| 授权模型 | 全局上限 + 每项目 override + 每次执行复核 | 独立项目不会互相污染；设备/构建可精确追责 | 不用单一 `UserDefaults` bool 代表所有项目，也不把 UI on 当执行 receipt |
| 失败策略 | 未知/过期/能力缺失 fail-closed；cache 单独可退无缓存 | 不把 stale capability 当授权；保留构建可诊断性 | 不自动 fallback 到别的 server/cache/device transport，不显示伪造 0/成功 |
| 当前 iOS 适配 | 只把 diagnostics 作为现阶段最合适的只读入口；build/cache 不宣称支持 Swift/Xcode | 候选 build/cache 是 CMake/Ninja/ccache 语义，不能推导 macOS/Xcode/iOS SDK | 不因工程开关亮起而编译、跑 CI、签名安装或碰设备 |
| 独立项目 | 每个项目单独 checkpoint、root/revision、确认和回滚；六项不能跨项目授权 | 见下方连续性清单 | 不合并 Stheno/R8、split-screen、Launcher36、F2S、R73 或历史 Share Route 记录 |


## 独立项目连续性清单（不得合并）

以下项目各自保留原有工作树、分支/记录、验收规则和回滚点。它们不是六个 Engineering 开关的子功能，也不因本报告的设计而合并到 `openminis-latest-direct-r1`；“继续”只能从该项目自己的最新 checkpoint 开始，并先核对它的 HEAD、工作树和未消费操作。

| 独立项目 | 本报告中的边界 | 连续性处理 / 下一步 | 明确不做 |
|---|---|---|---|
| **Stheno / R8** | 独立运行/研究线，不属于当前 OpenMinis `main` 的 Engineering policy | 保留 Stheno/R8 自己的 source root、revision、checkpoint 和验收；恢复时只读其最新交接，先做身份核对 | 不把 R8 的开关、补丁、二进制或设备结论倒灌到本项目；当前六开关不替它授权 |
| **independent split-screen** | 独立分屏/窗口行为线，不是 Tools 页分组、聊天 dashboard 或设备诊断 | 维持独立 UI 状态、窗口生命周期和手工验收；需要继续时仅沿其入口和自己的记录恢复 | 不把分屏状态塞进工程开关，不把 split-screen 验收当作当前主线 UI 通过 |
| **R16 Launcher36** | 独立 Launcher36 项目/发布线，不是当前项目的启动器改造 | 保留 Launcher36 的版本、资源、发布记录和回滚包；构建授权必须绑定该项目自己的 root/revision | `build` 开关不授权 Launcher36 构建、打包、签名、安装或发布；不合并其资源/配置 |
| **F2S rebuild** | 独立 rebuild/toolchain 线，不等同本项目的 CMake/Ninja 运行 | 保留 F2S 的工具链、依赖锁定、artifact 和失败记录；恢复前单独检查它的构建契约 | 不以当前 `build`/`cache` 推断 F2S 可构建，不共享 cache，不把其产物当 OpenMinis 证据 |
| **R73 AOJIT/JIT** | 独立 AOJIT/JIT runtime、AOT 资产与 build contract 线 | R73 继续使用自己的 runtime/build/device 授权和回滚；当前 dashboard 只能在已批准的范围显示 truthful、带 scope 的 telemetry | 不由 `device` 或 `build` 开关修改 JIT/AOT、修 APK、生成/加载 AOT 资产、写设备或宣称 speedup；不把 AOJIT 资产混进主线补丁 |
| **old Share Route records** | 历史行为记录/回归证据，不是可合并的 source branch | 保留旧记录供 Share Extension 行为比对；当前主线以 `ShareViewController → SharedContainerStore → DeepLinkRouter → ShareCoordinator → AIChatView` 现状为 source of truth | 不 cherry-pick 旧候选、不把记录当成当前能力证明、不让历史路由覆盖现有会话/用户数据 |

**连续性规则**：项目 identity 必须包含 canonical root 和 revision；确认 receipt、缓存、MCP allowlist、设备目标和输出目录均按项目隔离。任何跨项目引用只能是明确标注的只读证据，不能带来授权、代码合并或缓存复用。若某项目的 checkpoint 不存在或结果没有退出码，状态保持 `UNKNOWN`，不得凭文件存在或旧的“成功”字样继续执行。

## 用户确认范围与实施闸门

本轮只更新本报告，未改 Swift/Xcode/脚本，未构建、未跑 CI、未签名/安装、未加载/重启、未连接或操作设备；因此**现在不需要为执行任何开关作确认**。后续若进入实现或运行，按以下范围分别确认，不能用一次“同意高级设置”覆盖全部：

1. **设计确认**：确认上述六个显示名、三组组织、默认值（仅 diagnostics 全局开）以及“全局上限 + 每项目 override”的持久化语义。若希望 diagnostics 也默认关，应只改这一项，不连带打开其他开关。
2. **项目确认**：每次指定一个独立项目 key、canonical root、revision 和目标操作；不得用当前 main 的确认替 Stheno/R8、split-screen、R16、F2S、R73 或 Share Route records。
3. **工程执行确认**：build 每次确认精确命令、trusted-project、manual-run、输出和测试；cache 另确认路径/保留与清除。工程开关不等于 Xcode/macOS/CI/签名权限。
4. **数据与网络确认**：migration 只允许审计；若未来要恢复/删除用户数据，必须另立任务和回滚方案。MCP 必须确认 server 身份、transport、只读契约、项目范围及潜在源码/元数据外发；费用、provider 或网络访问另行确认。
5. **设备确认**：device 每个诊断会话确认目标和 allowlist 能力。任何写入、签名、安装、加载、重启、越狱/rootless、AOJIT/JIT 改动或 AOT 资产操作都不在本设计中，必须单独取得设备/环境授权。
6. **独立项目恢复确认**：只能选择一个项目继续；先读取该项目最新 checkpoint 并核对身份，未核实的操作不得重放。项目之间不合并、不共享 cache、不共享 receipt。

### 仍缺的证据

尚无当前 `main` 的六开关 UI、policy store、capability resolver 或实际 command gate，因此上表是可实施的设计决定，不是实现已通过的声明。仍缺：各 host/项目能力的真实 probe、只读 MCP server 合同、真实 migration manifest 样本、可信 CMake/Ninja 的授权构建、设备只读 transport，以及每个独立项目的最新 checkpoint 身份核对。实现前应先用纯规则测试覆盖默认值、继承/覆盖、全局 hard deny、能力未知、确认过期、项目隔离、cache 无缓存 fallback 和六项负向边界；本轮不运行这些测试。

## 额外 scope inventory（留待之后向用户确认；本轮未获执行授权）

1. **配置式 jailbreak/rootless 环境适配**：Dopamine / RootHide 仅作为兼容环境背景，不能按设备型号、UDID 或单一 jailbreak 品牌硬绑定；能力发现应来自可验证的 backend/capability 接口，未知/无权限即禁用。主线搜索未发现 Dopamine/RootHide integration（仅有 tweak selector guard）。任何设备端写入、加载、重启、签名/安装都不在本轮授权内，必须另行确认；不应把普通 iSH/root 当宿主 root。
2. **AOJIT + JIT build/runtime contract**：主线已有 `AOJITSettingsView`、`ISHKernel` `jit_control/jit_describe`、`AOJITCatalog`、`AOJITShellStats` 和 `AOJITTests.swift`。`ISHKernel.isAOJITEnabled` 在无 defaults key 时返回 YES，设置可即时 `applyAOJIT`；但 `deps/aot/README.md` 及 `AOJITTests.swift` 文件头写“off by default”，与实现冲突，先修文档/测试事实，再谈新能力。当前 docs 说明 `libish` 编译参数 `-Djit=true -Djit_emit=false`、AOT image 与 ish ABI/JIT_CODE_VERSION 必须同代、`.S` 资产 gitignored 且缺失时 `libish_aot.a` 可为空；checkout 的 `deps/ish` submodule 未初始化。`BUILDING.md` 需要 macOS/Xcode/iOS SDK。故本轮只确认源码契约，不声称编译/运行通过；实际 build、AOT 资产、runtime/device 测试须分别授权并在合适 macOS 环境执行。AOJIT 的确认式 APK 修复/rollback 是 Shell Container 用户数据副作用，不应混同 iOS rootless 操作。
3. **明确不扩大的边界**：Dashboard 的 AOJIT/JIT 状态显示是 #7 已请求的只读 telemetry 子项；这不等于新建/更改 AOJIT runtime。不要把 Dashboard 顺手变成 AOJIT 性能面板；不要把 jailbreak transport、AOJIT 资产和七项 chat 功能塞入同一补丁。AOJIT/JIT build/runtime contract 的实现/修正仍需另行定范围；先由用户确认是否纳入、目标平台/环境及后续授权。

## 给主代理后续确认用：本轮 Minis 功能范围摘要

- **已明确请求（当前 R6 七项）**：① Files/Share Extension 文件送入当前聊天；② persona 与 per-session permissions；③ Provider User-Agent selector；④ jailbreak 操作逐项批准；⑤ Tools 页 Common/Advanced 分组；⑥ 类 1.17 Web Search；⑦ 截图启发实时 chat run/context/token dashboard，并在 dashboard 中询问 AOJIT/JIT 输入加速状态。后者只显示 runtime 模式和有明确作用域的 AOT coverage 计数，不把 coverage 当 speedup；speedup 百分比须有同设备/工作负载基线实测才可出现。
- **明确请求的只读评估，不是代码变更**：diagnostics/build/cache/migration/MCP/device 六个 Engineering 开关的默认、门禁、可用性与适用性；主线 UI/候选 UI/host 当前状态需分开。
- **本轮仅提议、尚未确认加入产品改造**：可配置 Dopamine/RootHide 背景下的 rootless 环境集成；AOJIT/JIT build/runtime contract 的后续校验/修正文档或实现。它们是独立产品/工程范围，不因 #7 要求显示 AOJIT 状态而自动纳入。两者均需单独划范围；设备写、构建、签名/安装/加载/重启要另行授权。

## 本轮验证记录 / 尚缺证据

已做只读：`git status --short --branch`、`git rev-parse HEAD`、针对上述生产路径/测试文件的 `rg`/源码阅读、`minis-features show`、`git submodule status`。**本次交付仅改本报告，未运行任何项目测试或构建**（按授权要求）；未签名/安装、未操作设备。HEAD 仍以 `91901db77349579890c2449d607a19e93caf5274` 为报告基线；工作树中其他 source diff 不属于本交付，不作 reset/覆盖。尚缺：真实 Share Extension 手工验收、UI/线程实测、provider 网络行为与费用验收、真正 jailbreak transport、当前设备 AOJIT runtime 报告、macOS/Xcode 构建证据和截图参考文件。下一步若主代理批准实施，应先保持 HEAD 基线，按本报告的六开关纯规则和项目隔离验收实现；所有 device/build 写操作另取授权。

## Newly added browser scope: Web Search + GitHub page compatibility

- **Web Search is not omitted**: it is a direct-source feature #6. Clean `main` currently exposes `browser_use` but no `web_search` tool schema/dispatcher. The target UI should mirror the reference: opt-in toggle, `Follow Current Model` or selected model-group source, effective-source readback, and explicit unavailable state when the current provider cannot search. The implementation must reuse existing provider/config routing, validate citations, handle cancel/timeout without late message writes, and never claim support when the provider is unknown.
- **Hello GitFari package is not directly embeddable**: the uploaded 1.1.6 package is an arm64/arm64e MobileSubstrate tweak filtered to `com.apple.mobilesafari`; its dylib links WebKit and contains bundled GitHub DOM JavaScript/CSS. The user reports that after installing this package native Safari can click the Git/avatar account switch and other GitHub pages work, while Minis built-in browser still cannot switch accounts. This is the target observable behavior; it does not prove the dylib's exact mechanism. Minis must reimplement it in its own WebKit source rather than load the tweak. Recommended: a domain-scoped, opt-in GitHub compatibility module in `BrowserUseManager`/`BrowserTabPool`, with event delegation for dynamically replaced avatar/menu controls and route reapplication on SPA `pushState`/history changes; preserve ordinary links and forms, scope strictly to HTTPS `github.com`, and add negative tests for non-GitHub origins. Also cover GitHub commit times/history/menu/content completeness from GitFari's described behavior. Do not install/load the third-party deb/dylib; real GitHub interaction needs separate network/UI validation.


## Final six engineering controls redesign for this user (2026-12-24)

The earlier six IDs are retained only for migration compatibility. Their user-facing design is superseded by this more useful six-control layout:

| Stable ID / new label | Default | Why it fits this Minis workflow | Dependency / hard boundary |
|---|---:|---|---|
| `diagnostics` / **只读诊断** | ON | Lets Minis inspect project/toolchain/source and produce reports during normal development | Read-only only; no source writes, build, network service, credentials or device |
| `build` / **构建与测试** | OFF | Covers manual local/test/build preparation; one confirmation per exact command/revision/output | Never grants Xcode/macOS/CI/sign/install/device; every run re-confirms |
| `cache` / **制品证据与隔离缓存** | OFF | More useful than a standalone cache switch: keeps build artifacts, hashes, logs and cache project-scoped for public-build QA | Effective only when `build` is allowed; no cross-project reuse and no cache-only execution |
| `migration` / **迁移审计** | OFF | Read-only backup/manifest/version audit is useful without risking user data | Audit only; restore/delete/overwrite is a separate operation and confirmation |
| `mcp` / **外部工程工具** | OFF | Groups MCP/approved external engineering connectors under an explicit data-boundary control | Server/project allowlist and read-only contract required; no secrets/write/build fallback |
| `device` / **设备与 Rootless 只读诊断** | OFF | Gives a place to show device, RootHide/Dopamine/rootless capability status and read-only probes | Unknown/unconnected means unavailable; no install/load/restart/write/JIT mutation/root transport |

### Removed or folded behavior

- **Standalone Cache** is removed as an independent user-facing permission. It is now a subordinate `Evidence & Isolated Cache` capability under Build because a cache without a pinned build/revision is unsafe and not useful for this workflow.
- **Migration Apply** is not a switch. The switch is audit-only; restore, deletion and overwrite each remain separate confirmed actions.
- **Device Write / Rootless Operations** are not a switch. The Device control is read-only diagnostics; a future verified backend and each named action require a separate approval.
- **JIT/AOJIT mutation** is not granted by Build, Cache or Device. Runtime JIT remains its own developer-build contract (`MINIS_JIT_EMIT=true ... debug`) and the UI reports actual `jit_describe` state.

### Effective-state UI

Each card must show more than a Boolean:

```text
已开启 / 已关闭
继承 / 项目覆盖
已核实 / 未读取 / 不可用 / 能力未知
需要确认 / 已阻断
```

The effective policy is:

```text
global policy upper bound
∩ project override (may only narrow)
∩ current capability snapshot
∩ fresh operation confirmation
```

Global OFF is a hard deny. Unknown capability, stale revision, missing dependency, or expired confirmation is fail-closed. The UI toggle never calls a side-effecting command directly.

### Recommended implementation decision

Implement these six as one Engineering control plane in the official main source, with a stable-ID migration layer for existing settings. Put `只读诊断` in Review, `构建与测试` plus `制品证据与隔离缓存` in Execution, `迁移审计` and `外部工程工具` in Review/External, and `设备与 Rootless 只读诊断` in Device. Do not expose the controls as ordinary agent tools or mix them with the eight product features. This is the final recommended design for the user's Minis workflow; no additional sixth function should be added unless a later requirement replaces one of these.
