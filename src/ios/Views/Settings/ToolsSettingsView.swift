import Foundation
import CoreFoundation

#if !ENGINEERING_POLICY_TEST
import Combine
import SwiftUI
import UserNotifications

@MainActor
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

    // Use the same strict snapshot as the gate, never AppStorage's permissive
    // Bool conversion. These preferences do not change AgentToolSwitch.
    @State private var engineeringPolicy = EngineeringCapabilityPolicy.stored()
    @State private var engineeringWriteFailed = false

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
        .onAppear { engineeringPolicy = .stored() }
        .onReceive(NotificationCenter.default.publisher(for: UserDefaults.didChangeNotification)
            .receive(on: RunLoop.main)) { _ in
                engineeringPolicy = .stored()
            }
        .alert("Could not save the engineering preference", isPresented: $engineeringWriteFailed) {
            Button("OK", role: .cancel) {}
        }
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
                    let availability = searchAvailability
                    Text(availability)
                        .foregroundStyle(availability == AppLocalized("Currently unavailable") ? Color.orange : Color.secondary)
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
            LabeledContent("Deep Rootless control") {
                Text(RootlessControlPolicy.statusText)
                    .foregroundStyle(.secondary)
            }
            Section("Rootless action surface") {
                ForEach(RootlessAction.allCases) { action in
                    HStack {
                        Text(action.title)
                        Spacer()
                        Text(action.isReadOnly ? "Read-only" : "Write / high risk")
                            .font(.caption).foregroundStyle(action.isReadOnly ? Color.secondary : Color.orange)
                    }
                }
            }
        } header: {
            Text(AppLocalized("Runtime environment"))
        } footer: {
            Text(AppLocalized("The Shell Container is separate from device root access. This build has no verified Dopamine/RootHide transport; no device capability is implied or granted here."))
        }
    }

    @ViewBuilder
    private var engineeringPolicySections: some View {
        Section {
            NavigationLink {
                EngineeringWorkspaceList()
            } label: {
                Label("Choose Session Workspace", systemImage: "folder")
            }
        } header: {
            Text("Engineering • Global Preferences")
        } footer: {
            Text("Project overrides are unavailable until you select a local workspace. Global switches only set limits. They do not verify capabilities, authorize operations, or grant access to a device.")
        }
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
            Text(LocalizedStringKey(group.title))
        } footer: {
            VStack(alignment: .leading, spacing: 4) {
                Text(LocalizedStringKey(group.footer))
                if group == .review {
                    Text("Every future engineering command still requires explicit confirmation. Changing preferences does not run commands.")
                }
            }
        }
    }

    @ViewBuilder
    private func engineeringCapabilityRow(_ capability: EngineeringCapability) -> some View {
        let status = engineeringPolicy.status(for: capability)
        let label = HStack(spacing: Self.toolIconSpacing) {
            Image(systemName: capability.systemImage)
                .font(.system(size: 14))
                .foregroundStyle(engineeringStateColor(status.effectiveState))
                .frame(width: Self.toolIconColumn)
            VStack(alignment: .leading, spacing: 2) {
                Text(LocalizedStringKey(capability.title))
                Text(LocalizedStringKey(capability.description))
                    .font(.caption)
                    .foregroundStyle(.secondary)
                EngineeringPolicySummary(status: status)
            }
        }
        if status.globalState == .unknown {
            label
            Button("Repair by Switching Off") { saveGlobal(false, for: capability) }
        } else {
            Toggle(isOn: Binding(
                get: { status.globalState == .enabled },
                set: { saveGlobal($0, for: capability) }
            )) { label }
            // Preserve a saved Cache preference if Build is suspended, but
            // allow the user to turn it off. Never silently enable Build.
            .disabled(capability == .cache && status.globalState != .enabled &&
                      engineeringPolicy.status(for: .build).effectiveState != .enabled)
        }
    }

    private func saveGlobal(_ enabled: Bool, for capability: EngineeringCapability) {
        engineeringWriteFailed = !EngineeringCapabilityPolicy.setStoredGlobal(enabled, for: capability)
        engineeringPolicy = .stored()
    }

    private func engineeringStateColor(_ state: EngineeringCapabilityState) -> Color {
        switch state {
        case .enabled: return .green
        case .disabled: return .secondary
        case .unknown: return .orange
        }
    }

    private var searchAvailability: String {
        if webSearchSource == DirectSearchSettings.currentSessionSource {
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

// Project selection is explicit and local to this navigation stack. A title
// or the guest's shared /var/minis/workspace mount is never used as a key.
@MainActor
private struct EngineeringWorkspaceList: View {
    @State private var choices: [ChatSession]?

    var body: some View {
        List {
            Section {
                if let choices {
                    if choices.isEmpty { Text("No local sessions available.") }
                    ForEach(choices) { session in
                        NavigationLink {
                            EngineeringWorkspaceOverrides(sessionID: session.id)
                        } label: {
                            VStack(alignment: .leading) {
                                Text(session.title ?? AppLocalized("Untitled"))
                                Text("\(session.id)/workspace").font(.caption).foregroundStyle(.secondary)
                            }
                        }
                    }
                } else {
                    ProgressView()
                }
            } footer: {
                Text("Choose an existing workspace as the project boundary. Restrictions apply to the entire workspace, not individual repositories. This does not mark its contents as trusted.")
            }
        }
        .navigationTitle("Session Workspace")
        .task {
            let sessions = await ChatStore.shared.listSessions()
            guard !Task.isCancelled else { return }
            choices = sessions.filter { !$0.isChild && !$0.isRemote && UUID(uuidString: $0.id) != nil }
        }
    }
}

@MainActor
private struct EngineeringWorkspaceOverrides: View {
    let sessionID: String
    @Environment(\.scenePhase) private var phase
    @State private var project: EngineeringProjectIdentity?
    @State private var policy = EngineeringCapabilityPolicy.defaults
    @State private var loading = true
    @State private var saving = false
    @State private var writeFailed = false

    var body: some View {
        Form {
            Section {
                Text("\(sessionID)/workspace").font(.caption.monospaced())
                if loading {
                    ProgressView()
                } else if project == nil {
                    Text("Workspace unavailable. Select an existing, local session directory that is not a link.")
                        .foregroundStyle(.orange)
                }
            } footer: {
                Text("Overrides can only turn features off. Inherit removes the restriction; it never overrides a global limit or grants permission to run a command.")
            }
            if let project {
                ForEach(EngineeringCapability.allCases) { capability in
                    overrideSection(for: capability, project: project)
                }
                .disabled(saving)
            }
        }
        .navigationTitle("Project Overrides")
        .task(id: phase) {
            project = nil
            loading = true
            guard phase == .active else { return }
            let verified = await Self.verify(sessionID)
            guard !Task.isCancelled else { return }
            if let verified { policy = .stored(for: verified) }
            project = verified
            loading = false
        }
        .onDisappear { project = nil }
        .onReceive(NotificationCenter.default.publisher(for: UserDefaults.didChangeNotification)
            .receive(on: RunLoop.main)) { _ in
                if let project { policy = .stored(for: project) }
            }
        .alert("Could not save the workspace restriction", isPresented: $writeFailed) {
            Button("OK", role: .cancel) {}
        }
    }

    private func overrideSection(for capability: EngineeringCapability, project: EngineeringProjectIdentity) -> some View {
        let status = policy.status(for: capability, project: project)
        return Section {
            if let restriction = status.projectOverride {
                Picker("Workspace restriction", selection: Binding(
                    get: { restriction },
                    set: { save($0, for: capability, project: project) }
                )) {
                    Text("Inherit Global").tag(EngineeringProjectOverride.inherit)
                    Text("Disable Here").tag(EngineeringProjectOverride.disabled)
                }
                .pickerStyle(.segmented)
            } else {
                Text("Invalid override • Blocked").foregroundStyle(.orange)
                Button("Repair by Disabling for Workspace") {
                    save(.disabled, for: capability, project: project)
                }
            }
            EngineeringPolicySummary(status: status)
        } header: {
            Text(LocalizedStringKey(capability.title))
        }
    }

    // Re-check the live database and the host directory before every edit,
    // outside the UI actor. Never create a missing directory or follow a link.
    nonisolated private static func verify(_ id: String) async -> EngineeringProjectIdentity? {
        let sessions = await ChatStore.shared.listSessions()
        guard sessions.contains(where: { $0.id == id && !$0.isChild && !$0.isRemote }) else { return nil }
        return .sessionWorkspace(id: id, base: AIChatViewModel.minisPersistentBase,
                                 directory: AIChatViewModel.minisWorkspacePersistentDir(for: id))
    }

    private func save(_ restriction: EngineeringProjectOverride, for capability: EngineeringCapability,
                      project expected: EngineeringProjectIdentity) {
        guard !saving else { return }
        saving = true
        Task { @MainActor in
            defer { saving = false }
            let current = await Self.verify(sessionID)
            guard project == expected, phase == .active else { return }
            guard current == expected else { project = nil; return }
            writeFailed = !EngineeringCapabilityPolicy.setStoredProjectOverride(
                restriction, for: capability, project: expected)
            policy = .stored(for: expected)
        }
    }
}

private struct EngineeringPolicySummary: View {
    let status: EngineeringCapabilityStatus

    var body: some View {
        let global = AppLocalized(String.LocalizationValue(status.globalState.title))
        let effective = AppLocalized(String.LocalizationValue(status.effectiveState.title))
        VStack(alignment: .leading, spacing: 2) {
            Text("Global: \(global) • Policy: \(effective)")
            switch status.reason {
            case .globalEnabled: Text("Capability unverified • Execution blocked")
            case .globalDisabled: Text("Blocked globally")
            case .projectDisabled: Text("Blocked for this workspace")
            case .unknownGlobalState: Text("Invalid global setting • Blocked")
            case .dependencyDisabled: Text("Blocked • Build & Test is off")
            case .dependencyUnknown: Text("Blocked • Build & Test is unknown")
            case .invalidProjectIdentity, .unknownProjectOverride: Text("Workspace policy unknown • Blocked")
            }
        }
        .font(.caption)
        .foregroundStyle(status.effectiveState == .unknown ? Color.orange : Color.secondary)
    }
}
#endif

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
        case .review: return "Only read-only diagnostics is on by default. Migration Audit is off."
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
enum EngineeringProjectOverride: String, Codable, Hashable, Sendable {
    case inherit
    case disabled
}

/// A scope, not proof of trust. Do not synthesize Decodable: that would
/// bypass directory validation. The guest mount is shared across sessions.
struct EngineeringProjectIdentity: Hashable, Sendable {
    let canonicalPath: String

    init?(path: String) {
        guard path.hasPrefix("/"), !path.contains("\0"), !path.split(separator: "/").contains("..") else { return nil }
        let dir = URL(fileURLWithPath: path, isDirectory: true).resolvingSymlinksInPath().standardizedFileURL
        var isDirectory: ObjCBool = false
        guard dir.path != "/", FileManager.default.fileExists(atPath: dir.path, isDirectory: &isDirectory),
              isDirectory.boolValue else { return nil }
        canonicalPath = dir.path
    }

    static func sessionWorkspace(id: String, base: URL, directory: URL) -> Self? {
        guard UUID(uuidString: id) != nil, base.isFileURL, directory.isFileURL else { return nil }
        let session = base.appendingPathComponent(id, isDirectory: true)
        let expected = session.appendingPathComponent("workspace", isDirectory: true)
        guard expected.path == directory.path else { return nil }
        for url in [base, session, expected] {
            guard let attrs = try? FileManager.default.attributesOfItem(atPath: url.path),
                  attrs[.type] as? FileAttributeType == .typeDirectory else { return nil }
        }
        guard let root = Self(path: base.path), let project = Self(path: expected.path),
              project.canonicalPath == "\(root.canonicalPath)/\(id)/workspace" else { return nil }
        return project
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
    case dependencyDisabled
    case dependencyUnknown
}

struct EngineeringCapabilityStatus: Equatable, Sendable {
    let capability: EngineeringCapability
    let globalState: EngineeringCapabilityState
    /// nil means corrupt or unread, never inherit.
    let projectOverride: EngineeringProjectOverride?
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

    // A global-only disk snapshot cannot stand in for an unread project's
    // overrides. Pure in-memory fixtures contain their complete rule set.
    private enum Scope: Equatable, Sendable {
        case inMemory
        case stored(EngineeringProjectIdentity?)
    }
    private var scope = Scope.inMemory

    private static func strictBool(_ raw: Any) -> Bool? {
        // NSNumber(1) as? Bool can succeed on Darwin; the plist type matters.
        guard let number = raw as? NSNumber, CFGetTypeID(number) == CFBooleanGetTypeID() else { return nil }
        return number.boolValue
    }

    @discardableResult
    static func setStoredGlobal(_ enabled: Bool, for capability: EngineeringCapability,
                                defaults: UserDefaults = .standard) -> Bool {
        let policy = stored(from: defaults)
        if enabled {
            guard policy.globalStates[capability] != .unknown,
                  capability != .cache || policy.status(for: .build).effectiveState == .enabled else { return false }
        }
        // A malformed numeric 0/1 must not compare equal to the requested
        // Boolean in the Darwin preferences cache. Keep the value unknown
        // (never remove it and inherit a permissive default) during repair.
        if !enabled, policy.globalStates[capability] == .unknown {
            defaults.set("invalid", forKey: capability.storageKey)
        }
        defaults.set(enabled, forKey: capability.storageKey)
        return defaults.object(forKey: capability.storageKey).flatMap(strictBool) == enabled
    }

    /// Malformed persisted values are unknown, never silently enabled.
    static func stored(from defaults: UserDefaults = .standard) -> EngineeringCapabilityPolicy {
        var states: [EngineeringCapability: EngineeringCapabilityState] = [:]
        for capability in EngineeringCapability.allCases {
            guard let raw = defaults.object(forKey: capability.storageKey) else {
                states[capability] = capability.defaultEnabled ? .enabled : .disabled
                continue
            }
            guard let value = strictBool(raw) else {
                states[capability] = .unknown
                continue
            }
            states[capability] = value ? .enabled : .disabled
        }
        var policy = EngineeringCapabilityPolicy(globalStates: states)
        policy.scope = .stored(nil)
        return policy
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
            if strictBool(raw) == true {
                disabled[capability, default: []].insert(project.storageID)
            } else {
                // Only a missing key means inherit. Even boolean false is invalid.
                unknown[capability, default: []].insert(project.storageID)
            }
        }
        policy = EngineeringCapabilityPolicy(
            globalStates: policy.globalStates,
            projectDisabledIDs: disabled,
            projectUnknownIDs: unknown
        )
        policy.scope = .stored(project)
        return policy
    }

    @discardableResult
    static func setStoredProjectOverride(
        _ override: EngineeringProjectOverride,
        for capability: EngineeringCapability,
        project: EngineeringProjectIdentity,
        defaults: UserDefaults = .standard
    ) -> Bool {
        let key = projectStorageKey(capability, project)
        switch override {
        case .inherit:
            if let raw = defaults.object(forKey: key), strictBool(raw) != true { return false }
            defaults.removeObject(forKey: key)
            return defaults.object(forKey: key) == nil
        case .disabled:
            // Do not let a cached NSNumber(1) suppress a Bool(true) write.
            // Missing means inherit, so never remove a malformed restriction.
            if let raw = defaults.object(forKey: key), strictBool(raw) == nil {
                defaults.set("invalid", forKey: key)
            }
            defaults.set(true, forKey: key)
            return defaults.object(forKey: key).flatMap(strictBool) == true
        }
    }

    func status(
        for capability: EngineeringCapability,
        project: EngineeringProjectIdentity? = nil
    ) -> EngineeringCapabilityStatus {
        let global = globalStates[capability] ?? .unknown
        var restriction: EngineeringProjectOverride? = .inherit
        var validScope = true
        if let project {
            if case let .stored(loaded) = scope, loaded != project {
                validScope = false
                restriction = nil
            } else if projectUnknownIDs[capability]?.contains(project.storageID) == true {
                restriction = nil
            } else if projectDisabledIDs[capability]?.contains(project.storageID) == true {
                restriction = .disabled
            }
        }
        func result(_ state: EngineeringCapabilityState,
                    _ reason: EngineeringCapabilityStatusReason) -> EngineeringCapabilityStatus {
            EngineeringCapabilityStatus(capability: capability, globalState: global,
                                        projectOverride: restriction, effectiveState: state, reason: reason)
        }
        if global == .unknown { return result(.unknown, .unknownGlobalState) }
        if global == .disabled { return result(.disabled, .globalDisabled) }
        if !validScope { return result(.unknown, .invalidProjectIdentity) }
        if restriction == nil { return result(.unknown, .unknownProjectOverride) }
        if restriction == .disabled { return result(.disabled, .projectDisabled) }
        if capability == .cache {
            switch status(for: .build, project: project).effectiveState {
            case .unknown: return result(.unknown, .dependencyUnknown)
            case .disabled: return result(.disabled, .dependencyDisabled)
            case .enabled: break
            }
        }
        return result(.enabled, .globalEnabled)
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
                projectOverride: nil,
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
        var policy = EngineeringCapabilityPolicy(
            globalStates: globalStates,
            projectDisabledIDs: next,
            projectUnknownIDs: nextUnknown
        )
        policy.scope = scope
        return policy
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
        switch status.effectiveState {
        case .unknown:
            return .denied(.capabilityUnknown)
        case .disabled:
            if status.globalState == .disabled { return .denied(.globallyDisabled) }
            if status.reason == .dependencyDisabled { return .denied(.dependencyDisabled) }
            return .denied(.projectDisabled)
        case .enabled:
            guard project != nil else { return .denied(.capabilityUnknown) }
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
