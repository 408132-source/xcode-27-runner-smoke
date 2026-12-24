import Foundation
import SwiftUI
import UserNotifications

struct ToolsSettingsView: View {
    @AppStorage(AgentToolSwitch.browser.key) private var browserEnabled: Bool = AgentToolSwitch.browser.defaultValue
    @AppStorage(AgentToolSwitch.webSearch.key) private var webSearchEnabled: Bool = AgentToolSwitch.webSearch.defaultValue
    @AppStorage(DirectSearchSettings.sourceKey) private var webSearchSource = DirectSearchSettings.currentSessionSource
    @ObservedObject private var providerStore = ProviderConfigStore.shared
    // [T-user-ask]
    @AppStorage(UserAskSettings.enabledKey) private var userAskEnabled: Bool = UserAskSettings.defaultEnabled
    @AppStorage(UserAskSettings.timeoutMinutesKey) private var userAskTimeout: Int = UserAskSettings.defaultTimeoutMinutes
    @AppStorage(UserAskSettings.notifyInBackgroundKey) private var userAskNotify: Bool = UserAskSettings.defaultNotifyInBackground
    @State private var notificationsDenied = false

    // Engineering switches are a separate policy plane. They do not own or
    // modify AgentToolSwitch, and they do not invoke any engineering action.
    @AppStorage(EngineeringCapability.diagnostics.storageKey)
    private var engineeringDiagnosticsEnabled: Bool = EngineeringCapability.diagnostics.defaultEnabled
    @AppStorage(EngineeringCapability.build.storageKey)
    private var engineeringBuildEnabled: Bool = EngineeringCapability.build.defaultEnabled
    @AppStorage(EngineeringCapability.cache.storageKey)
    private var engineeringCacheEnabled: Bool = EngineeringCapability.cache.defaultEnabled
    @AppStorage(EngineeringCapability.migration.storageKey)
    private var engineeringMigrationEnabled: Bool = EngineeringCapability.migration.defaultEnabled
    @AppStorage(EngineeringCapability.mcp.storageKey)
    private var engineeringMCPEnabled: Bool = EngineeringCapability.mcp.defaultEnabled
    @AppStorage(EngineeringCapability.device.storageKey)
    private var engineeringDeviceEnabled: Bool = EngineeringCapability.device.defaultEnabled

    var body: some View {
        Form {
            Section {
                toolRow(AppLocalized("Browser Use"), tool: "browser_use", icon: "globe", isOn: $browserEnabled)
            } header: {
                Text(AppLocalized("Common"))
            } footer: {
                Text(AppLocalized("Browse the web in the in-app browser: open pages, read them, click and type. Stable and on by default. When off, the tool is removed from every conversation — the model does not see it at all."))
            }
            directWebSearchSection
            rootlessEnvironmentSection
            engineeringPolicySections
            userAskSections
            // [T-sub-agents-v1] No Agents section here, and deliberately not
            // even a read-only pointer row: the switch belongs to the Sub Agents
            // page, next to the definitions it governs.
        }
        .navigationTitle(AppLocalized("Agent Tools"))
        .navigationBarTitleDisplayMode(.inline)
        .task {
            let status = await UNUserNotificationCenter.current().notificationSettings().authorizationStatus
            notificationsDenied = status == .denied
        }
    }

    // MARK: - Direct Web Search

    private var directWebSearchSection: some View {
        Section {
            toolRow(AppLocalized("Web Search"), tool: "web_search", icon: "magnifyingglass", isOn: $webSearchEnabled)
            if webSearchEnabled {
                Picker(selection: $webSearchSource) {
                    Text(AppLocalized("Follow Current Model")).tag(DirectSearchSettings.currentSessionSource)
                    ForEach(providerStore.modelGroups) { group in
                        Text(group.name).tag(group.id)
                    }
                } label: {
                    Text(AppLocalized("Search Source")).padding(.leading, Self.subRowIndent)
                }
                HStack {
                    Text(AppLocalized("Effective Now")).padding(.leading, Self.subRowIndent)
                    Spacer()
                    Text(searchAvailability)
                        .foregroundStyle(searchAvailability == AppLocalized("Available") ? .secondary : .orange)
                }
            }
        } header: {
            Text(AppLocalized("Advanced"))
        } footer: {
            Text(AppLocalized("Uses the selected official search-capable provider only. Search may incur provider charges. Unsupported sources show unavailable; Minis will not silently switch providers or retry."))
        }
    }

    private var rootlessEnvironmentSection: some View {
        Section {
            LabeledContent(AppLocalized("Jailbreak environment")) {
                Text(AppLocalized("Not verified"))
                    .foregroundStyle(.orange)
            }
            LabeledContent(AppLocalized("Rootless integration")) {
                Text(AppLocalized("Not integrated in this build"))
                    .foregroundStyle(.secondary)
            }
            LabeledContent(AppLocalized("Shell container")) {
                Text(ISHKernel.shared.isBooted ? AppLocalized("Running") : AppLocalized("Not running"))
                    .foregroundStyle(ISHKernel.shared.isBooted ? Color.green : Color.secondary)
            }
        } header: {
            Text(AppLocalized("Runtime environment"))
        } footer: {
            Text(AppLocalized("The Shell Container is separate from device root access. This build has no verified Dopamine/RootHide transport; no device capability is implied or granted here."))
        }
    }

    @ViewBuilder
    private var engineeringPolicySections: some View {
        engineeringCapabilitySection(group: .review, capabilities: [.diagnostics, .migration])
        engineeringCapabilitySection(group: .execution, capabilities: [.build, .cache])
        engineeringCapabilitySection(group: .external, capabilities: [.mcp])
        engineeringCapabilitySection(group: .device, capabilities: [.device])
    }

    private func engineeringCapabilitySection(
        group: EngineeringCapabilityGroup,
        capabilities: [EngineeringCapability]
    ) -> some View {
        Section {
            ForEach(capabilities) { capability in
                engineeringCapabilityRow(capability)
            }
        } header: {
            Text(AppLocalized(group.title))
        } footer: {
            VStack(alignment: .leading, spacing: 4) {
                Text(AppLocalized(group.footer))
                if group == .review {
                    Text(AppLocalized("Every future engineering command still requires an explicit confirmation. This settings page only changes policy; it does not run commands or connect to a device."))
                }
                Text(AppLocalized("No active project is selected here. Project overrides apply only when a future entry point supplies a verified canonical project identity."))
                    .foregroundStyle(.secondary)
                Text(AppLocalized("Project overrides can only narrow an enabled global capability. A global OFF or unknown state always denies."))
                    .foregroundStyle(.secondary)
            }
        }
    }

    private func engineeringCapabilityRow(_ capability: EngineeringCapability) -> some View {
        let policy = EngineeringCapabilityPolicy.stored()
        let status = policy.status(for: capability)
        let effectiveState: EngineeringCapabilityState = capability == .cache &&
            policy.status(for: .build).effectiveState != .enabled
            ? .disabled : status.effectiveState
        let effectiveLabel = AppLocalized("Effective")
        return Toggle(isOn: engineeringBinding(for: capability)) {
            HStack(spacing: Self.toolIconSpacing) {
                Image(systemName: capability.systemImage)
                    .font(.system(size: 14))
                    .foregroundStyle(engineeringStateColor(status.effectiveState))
                    .frame(width: Self.toolIconColumn)
                VStack(alignment: .leading, spacing: 2) {
                    Text(AppLocalized(capability.title))
                    Text(AppLocalized(capability.description))
                        .font(.caption)
                        .foregroundStyle(.secondary)
                    Text("\(effectiveLabel): \(effectiveState.title)")
                        .font(.caption.monospaced())
                        .foregroundStyle(engineeringStateColor(effectiveState))
                }
            }
        }
            .disabled(status.globalState == .unknown || (capability == .cache && EngineeringCapabilityPolicy.stored().status(for: .build).effectiveState != .enabled))
            .accessibilityValue(effectiveState.title)
    }

    private func engineeringBinding(for capability: EngineeringCapability) -> Binding<Bool> {
        switch capability {
        case .diagnostics: return $engineeringDiagnosticsEnabled
        case .build: return $engineeringBuildEnabled
        case .cache: return $engineeringCacheEnabled
        case .migration: return $engineeringMigrationEnabled
        case .mcp: return $engineeringMCPEnabled
        case .device: return $engineeringDeviceEnabled
        }
    }

    private func engineeringStateColor(_ state: EngineeringCapabilityState) -> Color {
        switch state {
        case .enabled: return .green
        case .disabled: return .secondary
        case .unknown: return .orange
        }
    }

    private var searchAvailability: String {
        if DirectSearchSettings.isCurrentSession(webSearchSource) {
            return AppLocalized("Checked in the active chat")
        }
        guard DirectSearchSettings.resolve(source: webSearchSource, sessionId: nil, current: { nil }) != nil else {
            return AppLocalized("Currently unavailable")
        }
        return AppLocalized("Available")
    }


    @ViewBuilder
    private var userAskSections: some View {
        Section {
            toolRow(AppLocalized("User Interaction"), tool: "user_ask", icon: "questionmark.bubble", isOn: $userAskEnabled)
            if userAskEnabled {
                // [T-tools-subrow-indent] Sub-settings of the tool: their labels
                // line up with the tool's title, past the icon column. The
                // indent is on the label, so the value / switch stays at the
                // trailing edge and the row separator follows the label in.
                Picker(selection: $userAskTimeout) {
                    ForEach(UserAskSettings.timeoutChoices, id: \.self) { m in
                        Text(m == 0 ? AppLocalized("Indefinitely") : AppLocalized("\(m) min")).tag(m)
                    }
                } label: {
                    Text(AppLocalized("Wait for an answer")).padding(.leading, Self.subRowIndent)
                }
                Toggle(isOn: $userAskNotify) {
                    Text(AppLocalized("Notify when in the background")).padding(.leading, Self.subRowIndent)
                }
            }
        } footer: {
            VStack(alignment: .leading, spacing: 4) {
                Text(AppLocalized("Lets the assistant ask you to choose between options, or to confirm a risky action before doing it, on a card in the chat. Only in chats you are in — never for sub agents, Shortcuts or scheduled tasks. When off, the assistant decides for itself and does not take risky actions without your go-ahead."))
                if userAskEnabled && userAskNotify && notificationsDenied {
                    Text(AppLocalized("Notifications are off for Minis in iOS Settings — questions will only show when you open the app."))
                        .foregroundStyle(.orange)
                }
            }
        }
    }

    /// toolRow's icon column (22) plus its spacing (10): where its title starts.
    static let toolIconColumn: CGFloat = 22
    static let toolIconSpacing: CGFloat = 10
    static let subRowIndent: CGFloat = toolIconColumn + toolIconSpacing

    func toolRow(_ title: String, tool: String, icon: String, iconSize: CGFloat = 14,
                 accent: Color = Color.accentColor, isOn: Binding<Bool>) -> some View {
        Toggle(isOn: isOn) {
            HStack(spacing: Self.toolIconSpacing) {
                Image(systemName: icon)
                    .font(.system(size: iconSize))
                    .foregroundStyle(isOn.wrappedValue ? accent : Color.secondary)
                    .frame(width: Self.toolIconColumn)
                VStack(alignment: .leading, spacing: 2) {
                    Text(title)
                    Text(tool).font(.caption.monospaced()).foregroundStyle(.secondary)
                }
            }
        }
    }
}


// MARK: - Engineering capability policy

/// Stable, opt-in gates for future engineering entry points. This enum is
/// intentionally separate from AgentToolSwitch: engineering capabilities are
/// policy metadata, not agent-tool ownership or command execution.
enum EngineeringCapability: String, CaseIterable, Identifiable, Codable, Hashable, Sendable {
    case diagnostics
    case build
    case cache
    case migration
    case mcp
    case device

    var id: String { rawValue }

    /// Stable UserDefaults keys. Values are booleans only; no credentials or
    /// project contents are stored by this policy plane.
    var storageKey: String { "engineering.capability.\(rawValue).global" }

    var defaultEnabled: Bool { self == .diagnostics }

    var title: String {
        switch self {
        case .diagnostics: return "Read-only Diagnostics"
        case .build: return "Build & Test"
        case .cache: return "Evidence & Isolated Cache"
        case .migration: return "Migration Audit"
        case .mcp: return "External Engineering Tools"
        case .device: return "Device & Rootless Read-only Diagnostics"
        }
    }

    var description: String {
        switch self {
        case .diagnostics: return "Project inspection, source and toolchain health; read-only."
        case .build: return "Future manual build/test entry points; every run needs confirmation."
        case .cache: return "Build-scoped evidence and isolated cache; requires Build & Test."
        case .migration: return "Read-only backup and manifest audit; no restore or delete."
        case .mcp: return "Approved external engineering servers only; no secret or write access."
        case .device: return "Device/rootless status and allowlisted read-only probes only."
        }
    }

    var systemImage: String {
        switch self {
        case .diagnostics: return "stethoscope"
        case .build: return "hammer"
        case .cache: return "internaldrive"
        case .migration: return "arrow.triangle.2.circlepath"
        case .mcp: return "square.stack.3d.up"
        case .device: return "iphone"
        }
    }
}

enum EngineeringCapabilityGroup: String, CaseIterable, Equatable, Sendable {
    case review
    case execution
    case external
    case device

    var title: String {
        switch self {
        case .review: return "Review"
        case .execution: return "Execution"
        case .external: return "External Tools"
        case .device: return "Device"
        }
    }

    var footer: String {
        switch self {
        case .review: return "Read-only review capabilities are available by default."
        case .execution: return "Build & test and related evidence/cache are off by default."
        case .external: return "External tools are off by default and require an approved server."
        case .device: return "Device and rootless capabilities are read-only and off by default."
        }
    }
}

enum EngineeringCapabilityState: String, CaseIterable, Codable, Equatable, Sendable {
    case enabled
    case disabled
    case unknown

    var title: String {
        switch self {
        case .enabled: return "On"
        case .disabled: return "Off"
        case .unknown: return "Unknown"
        }
    }
}

/// The only project override values exposed by the policy are inherit and
/// disabled. There is deliberately no per-project `enabled` case, so a
/// project can never widen a global capability.
enum EngineeringProjectOverride: String, Codable, Equatable, Sendable {
    case inherit
    case disabled
}

/// Canonical, non-secret project identity used by future entry points.
struct EngineeringProjectIdentity: Hashable, Codable, Sendable {
    let canonicalPath: String

    init?(path: String) {
        let raw = path.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !raw.isEmpty, !raw.contains("\0") else { return nil }

        let expanded = NSString(string: raw).expandingTildeInPath
        let url: URL
        if expanded.hasPrefix("/") {
            url = URL(fileURLWithPath: expanded)
        } else {
            url = URL(fileURLWithPath: expanded,
                      relativeTo: URL(fileURLWithPath: FileManager.default.currentDirectoryPath))
        }
        let canonical = url.standardizedFileURL.resolvingSymlinksInPath().path
        guard canonical.hasPrefix("/") else { return nil }
        canonicalPath = canonical
    }

    /// A stable opaque key avoids putting the project path in UserDefaults.
    /// It is not a security boundary; it only keeps policy metadata small and
    /// free of project names and contents.
    var storageID: String {
        var value: UInt64 = 14_695_981_039_346_656_037
        for byte in canonicalPath.utf8 {
            value ^= UInt64(byte)
            value = value &* 1_099_511_628_211
        }
        return String(value, radix: 16)
    }
}

enum EngineeringCapabilityStatusReason: String, Codable, Equatable, Sendable {
    case globalEnabled
    case globalDisabled
    case projectDisabled
    case unknownProjectOverride
    case unknownGlobalState
    case invalidProjectIdentity
}

struct EngineeringCapabilityStatus: Equatable, Sendable {
    let capability: EngineeringCapability
    let globalState: EngineeringCapabilityState
    let projectOverride: EngineeringProjectOverride
    let effectiveState: EngineeringCapabilityState
    let reason: EngineeringCapabilityStatusReason
}

/// Pure policy resolution. Consumers provide the project identity and then
/// gate their own future entry point; this type never executes an operation.
struct EngineeringCapabilityPolicy: Equatable, Sendable {
    let globalStates: [EngineeringCapability: EngineeringCapabilityState]
    let projectDisabledIDs: [EngineeringCapability: Set<String>]
    let projectUnknownIDs: [EngineeringCapability: Set<String>]

    init(
        globalStates: [EngineeringCapability: EngineeringCapabilityState],
        projectDisabledIDs: [EngineeringCapability: Set<String>] = [:],
        projectUnknownIDs: [EngineeringCapability: Set<String>] = [:]
    ) {
        self.globalStates = globalStates
        self.projectDisabledIDs = projectDisabledIDs
        self.projectUnknownIDs = projectUnknownIDs
    }

    static let defaults: EngineeringCapabilityPolicy = {
        var states: [EngineeringCapability: EngineeringCapabilityState] = [:]
        for capability in EngineeringCapability.allCases {
            states[capability] = capability.defaultEnabled ? .enabled : .disabled
        }
        return EngineeringCapabilityPolicy(globalStates: states)
    }()

    /// Malformed persisted values are unknown, never silently enabled.
    static func stored(from defaults: UserDefaults = .standard) -> EngineeringCapabilityPolicy {
        var states: [EngineeringCapability: EngineeringCapabilityState] = [:]
        for capability in EngineeringCapability.allCases {
            guard let raw = defaults.object(forKey: capability.storageKey) else {
                states[capability] = capability.defaultEnabled ? .enabled : .disabled
                continue
            }
            guard let value = raw as? Bool else {
                states[capability] = .unknown
                continue
            }
            states[capability] = value ? .enabled : .disabled
        }
        return EngineeringCapabilityPolicy(globalStates: states)
    }

    /// Project overrides are keyed by the opaque canonical identity and can
    /// only be written through `setStoredProjectOverride` below.
    private static func projectStorageKey(
        _ capability: EngineeringCapability,
        _ project: EngineeringProjectIdentity
    ) -> String {
        "\(capability.storageKey).project.\(project.storageID)"
    }

    static func stored(
        for project: EngineeringProjectIdentity?,
        from defaults: UserDefaults = .standard
    ) -> EngineeringCapabilityPolicy {
        var policy = stored(from: defaults)
        guard let project else { return policy }

        var disabled = policy.projectDisabledIDs
        var unknown = policy.projectUnknownIDs
        for capability in EngineeringCapability.allCases {
            let key = projectStorageKey(capability, project)
            guard let raw = defaults.object(forKey: key) else { continue }
            var disabledIDs = disabled[capability] ?? []
            var unknownIDs = unknown[capability] ?? []
            if let value = raw as? Bool, value {
                disabledIDs.insert(project.storageID)
                unknownIDs.remove(project.storageID)
            } else {
                // `false` would be a widening override; malformed data also
                // fails closed instead of being treated as inherit.
                unknownIDs.insert(project.storageID)
                disabledIDs.remove(project.storageID)
            }
            disabled[capability] = disabledIDs
            unknown[capability] = unknownIDs
        }
        policy = EngineeringCapabilityPolicy(
            globalStates: policy.globalStates,
            projectDisabledIDs: disabled,
            projectUnknownIDs: unknown
        )
        return policy
    }

    static func setStoredProjectOverride(
        _ override: EngineeringProjectOverride,
        for capability: EngineeringCapability,
        project: EngineeringProjectIdentity,
        defaults: UserDefaults = .standard
    ) {
        let key = projectStorageKey(capability, project)
        switch override {
        case .inherit:
            defaults.removeObject(forKey: key)
        case .disabled:
            defaults.set(true, forKey: key)
        }
    }

    func status(
        for capability: EngineeringCapability,
        project: EngineeringProjectIdentity? = nil
    ) -> EngineeringCapabilityStatus {
        let global = globalStates[capability] ?? .unknown
        switch global {
        case .unknown:
            return EngineeringCapabilityStatus(
                capability: capability,
                globalState: .unknown,
                projectOverride: .inherit,
                effectiveState: .unknown,
                reason: .unknownGlobalState
            )
        case .disabled:
            return EngineeringCapabilityStatus(
                capability: capability,
                globalState: .disabled,
                projectOverride: .inherit,
                effectiveState: .disabled,
                reason: .globalDisabled
            )
        case .enabled:
            guard let project else {
                return EngineeringCapabilityStatus(
                    capability: capability,
                    globalState: .enabled,
                    projectOverride: .inherit,
                    effectiveState: .enabled,
                    reason: .globalEnabled
                )
            }
            if projectUnknownIDs[capability]?.contains(project.storageID) == true {
                return EngineeringCapabilityStatus(
                    capability: capability,
                    globalState: .enabled,
                    projectOverride: .inherit,
                    effectiveState: .unknown,
                    reason: .unknownProjectOverride
                )
            }
            if projectDisabledIDs[capability]?.contains(project.storageID) == true {
                return EngineeringCapabilityStatus(
                    capability: capability,
                    globalState: .enabled,
                    projectOverride: .disabled,
                    effectiveState: .disabled,
                    reason: .projectDisabled
                )
            }
            return EngineeringCapabilityStatus(
                capability: capability,
                globalState: .enabled,
                projectOverride: .inherit,
                effectiveState: .enabled,
                reason: .globalEnabled
            )
        }
    }

    func status(for capability: EngineeringCapability, projectPath: String?) -> EngineeringCapabilityStatus {
        guard let projectPath else { return status(for: capability, project: nil) }
        // Global OFF/unknown is resolved before project identity. This keeps
        // the global-off hard deny invariant even for malformed paths.
        let global = globalStates[capability] ?? .unknown
        guard global == .enabled else { return status(for: capability, project: nil) }
        guard let project = EngineeringProjectIdentity(path: projectPath) else {
            return EngineeringCapabilityStatus(
                capability: capability,
                globalState: .enabled,
                projectOverride: .inherit,
                effectiveState: .unknown,
                reason: .invalidProjectIdentity
            )
        }
        return status(for: capability, project: project)
    }

    /// Returns a new policy. `.disabled` is the only narrowing override;
    /// `.inherit` removes the project restriction.
    func setting(
        _ override: EngineeringProjectOverride,
        for capability: EngineeringCapability,
        project: EngineeringProjectIdentity
    ) -> EngineeringCapabilityPolicy {
        var next = projectDisabledIDs
        var nextUnknown = projectUnknownIDs
        var disabled = next[capability] ?? []
        var unknown = nextUnknown[capability] ?? []
        switch override {
        case .inherit:
            disabled.remove(project.storageID)
            unknown.remove(project.storageID)
        case .disabled:
            disabled.insert(project.storageID)
            unknown.remove(project.storageID)
        }
        next[capability] = disabled
        nextUnknown[capability] = unknown
        return EngineeringCapabilityPolicy(
            globalStates: globalStates,
            projectDisabledIDs: next,
            projectUnknownIDs: nextUnknown
        )
    }
}

enum EngineeringCommandGateDenial: String, Codable, Equatable, Sendable {
    case globallyDisabled
    case projectDisabled
    case capabilityUnknown
    case dependencyDisabled
    case confirmationRequired
}

enum EngineeringCommandGateDecision: Equatable, Sendable {
    case allowed
    case denied(EngineeringCommandGateDenial)
}

/// Pure command gate for future entry points. It does not know how to run a
/// command, access a device, or perform transport; callers must supply an
/// explicit confirmation every time the effective capability is enabled.
enum EngineeringCommandGate {
    static func evaluate(
        policy: EngineeringCapabilityPolicy,
        capability: EngineeringCapability,
        project: EngineeringProjectIdentity? = nil,
        explicitConfirmation: Bool
    ) -> EngineeringCommandGateDecision {
        let status = policy.status(for: capability, project: project)
        let dependencyState = capability == .cache ? policy.status(for: .build, project: project).effectiveState : .enabled
        guard capability != .cache || dependencyState == .enabled else {
            if dependencyState == .unknown { return .denied(.capabilityUnknown) }
            return .denied(.dependencyDisabled)
        }
        switch status.effectiveState {
        case .unknown:
            return .denied(.capabilityUnknown)
        case .disabled:
            if status.globalState == .disabled { return .denied(.globallyDisabled) }
            return .denied(.projectDisabled)
        case .enabled:
            guard explicitConfirmation else { return .denied(.confirmationRequired) }
            return .allowed
        }
    }

    static func evaluate(
        policy: EngineeringCapabilityPolicy,
        capability: EngineeringCapability,
        projectPath: String,
        explicitConfirmation: Bool
    ) -> EngineeringCommandGateDecision {
        guard let project = EngineeringProjectIdentity(path: projectPath) else {
            let status = policy.status(for: capability, projectPath: projectPath)
            if status.globalState == .disabled { return .denied(.globallyDisabled) }
            return .denied(.capabilityUnknown)
        }
        return evaluate(
            policy: policy,
            capability: capability,
            project: project,
            explicitConfirmation: explicitConfirmation
        )
    }
}
