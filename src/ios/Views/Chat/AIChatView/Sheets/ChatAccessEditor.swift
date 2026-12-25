import SwiftUI

/// Two explicit targets. Editing a default never mutates an existing chat.
@MainActor
struct ChatAccessEditor: View {
    let vm: AIChatViewModel?
    private let session: String?
    private let draft: String?
    @Environment(\.dismiss) private var dismiss
    @State private var value: ChatAccess
    @State private var failed = false

    init(vm: AIChatViewModel?) {
        self.vm = vm
        session = vm?.sessionId
        draft = vm?.draftId
        _value = State(initialValue: vm?.chatAccess ?? ChatAccessStore().read(ChatAccessStore.newChats))
    }
    var body: some View {
        Form {
            Section {
                Picker("工具权限", selection: $value.profile.mode) {
                    Text("只读工作区").tag(SessionPermissionMode.restricted)
                    Text("工作区内修改").tag(SessionPermissionMode.workspace)
                    Text("遵循应用权限").tag(SessionPermissionMode.inherit)
                }
                .pickerStyle(.inline)
            } header: { Text(vm == nil ? "新对话默认值" : "仅当前对话") }
              footer: {
                Text(value.profile.mode == .inherit
                     ? "使用应用已启用的工具。不会授予设备、越狱、安装或其他系统权限。"
                     : "只允许当前工作区的普通文本文件和询问用户。禁用 Shell、浏览器、委派、外部搜索及其他工具；不改变模型的聊天上下文或全局记忆设置。")
            }
            Section {
                Toggle("每次使用工具前询问", isOn: $value.reviewActions)
            } footer: {
                Text("询问用户本身除外。仅在前台批准本次参数；两分钟后失效。后台、未获批准或已有其他审批时拒绝执行。不能撤销已开始的操作。")
            }
            Section {
                TextEditor(text: $value.persona).frame(minHeight: 110)
                    .accessibilityLabel("对话风格补充")
                HStack {
                    Button("清空") { value.persona = "" }.disabled(value.persona.isEmpty)
                    Spacer()
                    Text("\(value.persona.count) / \(ChatAccess.personaLimit)").font(.caption.monospacedDigit())
                        .foregroundColor(value.persona.count > ChatAccess.personaLimit ? .red : .secondary)
                }
            } header: { Text("人格补充") }
              footer: { Text("例如：先给结论，附可复现步骤。保留全局人格和系统规则。本机保存，随模型请求发送；请勿填写密钥。留空仅使用原有人格。") }
            if let vm, vm.isProcessing {
                Text("任务正在运行，结束后可修改权限。")
            }
            if failed { Text("未保存：请检查对话是否已切换或正在运行。").foregroundColor(.red) }
        }
        .navigationTitle(vm == nil ? "新对话默认值" : "人格与权限")
        .toolbar {
            ToolbarItem(placement: .confirmationAction) {
                Button("保存") {
                    if let vm {
                        guard session == vm.sessionId, draft == vm.draftId,
                              vm.applyChatAccess(value) else { failed = true; return }
                    } else if !ChatAccessStore().save(value, to: ChatAccessStore.newChats) {
                        failed = true; return
                    }
                    dismiss()
                }
                .disabled(value.persona.count > ChatAccess.personaLimit || vm?.isProcessing == true)
            }
        }
    }
}

struct ChatActionReviewSheet: View {
    @ObservedObject var vm: AIChatViewModel
    let review: ChatActionReview
    @Environment(\.scenePhase) private var scenePhase
    var body: some View {
        NavigationStack {
            VStack(alignment: .leading, spacing: 12) {
                Text(verbatim: review.tool).font(.headline.monospaced())
                Text("请核对本次完整参数，尤其是命令、覆盖文件或发送到外部的数据。只批准一次。")
                    .font(.callout).foregroundStyle(.secondary)
                ScrollView {
                    Text(verbatim: review.arguments).font(.footnote.monospaced())
                        .frame(maxWidth: .infinity, alignment: .leading).textSelection(.enabled)
                }
                HStack {
                    Button("拒绝", role: .cancel) { vm.resolveActionReview(review.id, .deny) }
                        .buttonStyle(.bordered)
                    Spacer()
                    Button("仅允许这一次") { vm.resolveActionReview(review.id, .allow) }
                        .buttonStyle(.borderedProminent).disabled(scenePhase != .active)
                }
            }
            .padding().navigationTitle("工具执行确认")
            .onChange(of: scenePhase) { phase in
                if phase != .active { vm.resolveActionReview(review.id, .cancel) }
            }
            .onDisappear { vm.resolveActionReview(review.id, .cancel) }
        }
    }
}
