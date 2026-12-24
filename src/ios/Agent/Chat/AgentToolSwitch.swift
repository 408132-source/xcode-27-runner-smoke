import Foundation

// [T-tools-granular-switches] Two independent switches over the optional tools.
//
//   Browser Use  (`browser_use`)                   — Settings › Tools, default ON.
//   Sub Agents   (`subagent_task` + `agent_status`) — Settings › Sub Agents, default ON.
//
// They are independent: browser_use is a mature capability and was wrongly
// bundled under the one-round "CyberAgent" master switch (cdbfd4f75).
// agent_status rides with subagent_task (same `if`, appear and vanish
// together) — a status/cancel tool is meaningless without delegation.
//
// [T-sub-agents-v1] The agents switch is OWNED BY the Sub Agents page, which is
// where its definitions live; this page shows Browser Use alone and does not
// cross-reference it. The storage key is unchanged, so the two bypass guards
// that read it directly (minis-scheduled child-of-current, and the dispatcher's
// refusal of a stale subagent_task call) follow automatically.
//
// Every other registered tool (shell_execute, file_read/write/edit,
// read_image, memory_write/get) stays always available and does not
// appear here — decided in review: they are the model's basic working
// set, not something to withhold per user.
//
// Off means removed, not refused: `makeAgentTools()` leaves the definition
// out of the schema and the system prompt drops the sentences that
// advertise it, so the model never learns the tool exists. The dispatcher
// and the `minis-browser-use` CLI bridge keep a belt-and-braces refusal for
// a request built before the switch flipped. A helper (child agent) obeys
// the same switches — delegation passed its own gate, but a switch can flip
// mid-run and the child's next turn must honour it (T-tools-master-switch).
enum AgentToolSwitch: String, CaseIterable {
    case browser = "agent.tools.browser.enabled"
    case agents = "agent.tools.agents.enabled"
    /// [T-user-ask] Default ON. Exposure also needs an interactive run
    /// (AIChatViewModel.computeUserAskExposure).
    case userAsk = "agent.tools.userAsk.enabled"
    /// Direct web search uses only the official OpenAI Responses endpoint.
    /// It is opt-in because each search is an upstream request and may incur
    /// provider charges; unsupported providers are never silently substituted.
    case webSearch = "agent.tools.webSearch.enabled"

    var key: String { rawValue }

    /// [T-sub-agents-ga] Both default ON.
    ///
    /// Sub Agents shipped behind this default-OFF switch while the feature was
    /// still settling; it has since stabilised and Android has defaulted it ON
    /// all along (AgentToolSwitch.kt, `AGENTS(..., true)`), so the two
    /// platforms disagreed on what a fresh install does. This closes that.
    ///
    /// The cost the old default guarded against is real and has not gone away —
    /// a fan-out of background agents spends real tokens — but it is a property
    /// of USING the feature, not of the feature being unfinished, and the
    /// footer on the Sub Agents page states it plainly. Withholding a stable
    /// capability from everyone who never opened Settings is the worse trade.
    ///
    /// A user who already set either switch keeps their value: UserDefaults
    /// then HAS an entry and this default is never consulted. So this flip
    /// reaches only people who never touched it — anyone who deliberately
    /// turned Sub Agents OFF stays off.
    var defaultValue: Bool {
        switch self {
        case .browser: return true
        case .agents: return true
        case .userAsk: return UserAskSettings.defaultEnabled
        case .webSearch: return false
        }
    }

    /// Nonisolated so the shell / CLI bridges can read it off the main actor.
    ///
    /// [T-sub-agents-v1] The [T-agents-debug-only] Release gate that forced
    /// `.agents` to false here is REMOVED: sub agents ship to everyone. This is
    /// the single read every consumer goes through — makeAgentTools(), the
    /// prompt builder, the dispatcher and the CLI bridges — so the switch and
    /// its default are the whole story.
    nonisolated var isEnabled: Bool {
        (UserDefaults.standard.object(forKey: key) as? Bool) ?? defaultValue
    }

    /// The switch governing a tool name; nil = always available.
    nonisolated static func governing(_ toolName: String) -> AgentToolSwitch? {
        switch toolName {
        case "browser_use": return .browser
        case SubAgentDefinition.toolName: return .agents
        case UserAskTool.name: return .userAsk
        case "web_search": return .webSearch
        default: return nil
        }
    }

    nonisolated static func isToolEnabled(_ toolName: String) -> Bool {
        governing(toolName)?.isEnabled ?? true
    }
}

/// Settings shared by the switch, the selector, and the tool dispatcher.
/// Values are read at request time so a source change affects the next search
/// without rebuilding an agent/provider or falling back to another provider.
enum DirectSearchPolicy {
    static let officialBase = "api.openai.com"
    static func supports(model: String, base: String?, appendV1: Bool) -> Bool {
        guard base == nil, appendV1 else { return false }
        return !model.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
    }
}

enum DirectSearchSettings {
    static let sourceKey = "agent.tools.webSearch.source"
    static let currentSessionSource = "current-session"
    static var source: String {
        UserDefaults.standard.string(forKey: sourceKey) ?? currentSessionSource
    }

    // Resolve only one initial member. Never fall through to a different group
    // or to the chat model when an explicit group was removed or unsupported.
    @MainActor static func resolve(source: String, sessionId: String?,
                                   current: () -> ModelEntry?) -> ModelEntry? {
        let store = ProviderConfigStore.shared
        let candidate: ModelEntry?
        if source == currentSessionSource {
            candidate = current()
        } else {
            guard let group = store.group(for: source),
                  let id = ModelGroupRouter.resolve(group: group, sessionId: sessionId ?? "direct-web-search", store: store)
            else { return nil }
            candidate = store.entry(for: id)
        }
        guard let entry = candidate, !entry.isHidden,
              let instance = store.instance(for: entry.providerInstanceId), instance.isEnabled,
              instance.providerType == .openAI || instance.providerType == .openAIResponses,
              instance.credentialType == .apiKey, !instance.azureMode, !instance.isOpenCodeChannel,
              DirectSearchPolicy.supports(model: entry.model.id, base: instance.effectiveCustomBaseURL,
                                          appendV1: instance.appendV1Suffix),
              instance.hasAnyCredential else { return nil }
        return entry
    }
}

extension AIChatViewModel {
    /// Per-tool gate (Settings › Tools).
    nonisolated static func toolEnabled(_ sw: AgentToolSwitch) -> Bool { sw.isEnabled }

    /// The refusal a stale call gets if a request built before the switch
    /// flipped still names a gated tool.
    static let toolsDisabledMessage =
        "This tool is turned off in the app's settings. Tell the user they can enable it there; do not retry."
}
