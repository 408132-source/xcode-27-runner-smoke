// swiftc -D ENGINEERING_POLICY_TEST ../../Views/Settings/ToolsSettingsView.swift EngineeringPolicyTests.swift -o /tmp/engineering-test && /tmp/engineering-test
// Compile the real policy. No app defaults, network, project sources or commands.
import Foundation

@main
struct EngineeringPolicyTests {
    typealias Policy = EngineeringCapabilityPolicy
    typealias Project = EngineeringProjectIdentity

    static func main() throws {
        let suite = "minis-test-\(UUID().uuidString)"
        let store = UserDefaults(suiteName: suite)!
        let fm = FileManager.default
        let base = fm.temporaryDirectory.appendingPathComponent(suite, isDirectory: true)
        defer {
            store.removePersistentDomain(forName: suite)
            try? fm.removeItem(at: base)
        }
        var count = 0
        func check(_ ok: Bool, line: Int = #line) {
            precondition(ok, "Failed line \(line)")
            count += 1
        }
        func workspace(_ id: String) -> URL {
            base.appendingPathComponent(id).appendingPathComponent("workspace")
        }
        let first = UUID().uuidString, second = UUID().uuidString
        for id in [first, second] {
            try fm.createDirectory(at: workspace(id), withIntermediateDirectories: true)
        }
        func validated(_ id: String) -> Project? {
            .sessionWorkspace(id: id, base: base, directory: workspace(id))
        }
        let a = validated(first)!, b = validated(second)!
        check(a.storageID != b.storageID && a == validated(first))
        check(validated("shared") == nil && validated(UUID().uuidString) == nil)
        check(Project.sessionWorkspace(id: first, base: base, directory: workspace(second)) == nil)
        for bad in ["", "relative", "/", "~", "/bad\0xx", base.path + "/.."] { check(Project(path: bad) == nil) }
        let third = UUID().uuidString
        try fm.createSymbolicLink(at: base.appendingPathComponent(third),
                                  withDestinationURL: base.appendingPathComponent(second))
        check(validated(third) == nil)
        let fourth = UUID().uuidString
        try fm.createDirectory(at: base.appendingPathComponent(fourth), withIntermediateDirectories: true)
        try fm.createSymbolicLink(at: workspace(fourth), withDestinationURL: workspace(first))
        check(validated(fourth) == nil)

        func load(_ scope: Project? = a) -> Policy { .stored(for: scope, from: store) }
        func gate(_ policy: Policy, _ cap: EngineeringCapability, _ scope: Project? = a,
                  confirmed: Bool = true) -> EngineeringCommandGateDecision {
            EngineeringCommandGate.evaluate(policy: policy, capability: cap, project: scope,
                                            explicitConfirmation: confirmed)
        }
        check(EngineeringCapability.allCases.map(\.rawValue) == ["diagnostics", "build", "cache", "migration", "mcp", "device"])
        check(gate(load(nil), .diagnostics, nil) == .denied(.capabilityUnknown))
        check(gate(load(nil), .diagnostics) == .denied(.capabilityUnknown))
        check(gate(load(b), .diagnostics) == .denied(.capabilityUnknown))
        check(gate(load(), .diagnostics, confirmed: false) == .denied(.confirmationRequired))
        check(gate(load(), .diagnostics) == .allowed)
        for cap in EngineeringCapability.allCases {
            let state = load().status(for: cap, project: a)
            check(state.globalState == (cap == .diagnostics ? .enabled : .disabled))
            check(state.projectOverride == .inherit)
            check(Policy.setStoredProjectOverride(.disabled, for: cap, project: a, defaults: store))
            check(load().status(for: cap, project: a).projectOverride == .disabled)
            check(gate(load(), cap) == .denied(cap == .diagnostics ? .projectDisabled : .globallyDisabled))
            check(load(b).status(for: cap, project: b).projectOverride == .inherit)
            check(Policy.setStoredProjectOverride(.inherit, for: cap, project: a, defaults: store))
            check(load().status(for: cap, project: a) == state)
        }
        func set(_ cap: EngineeringCapability, _ enabled: Bool) -> Bool {
            Policy.setStoredGlobal(enabled, for: cap, defaults: store)
        }
        check(!set(.cache, true))
        check(set(.build, true) && set(.cache, true))
        check(gate(load(), .cache) == .allowed)
        check(Policy.setStoredProjectOverride(.disabled, for: .build, project: a, defaults: store))
        check(load().status(for: .cache, project: a).reason == .dependencyDisabled)
        check(gate(load(), .cache) == .denied(.dependencyDisabled))
        check(gate(load(b), .cache, b) == .allowed)
        check(set(.build, false))
        let suspended = load(nil).status(for: .cache)
        check(suspended.globalState == .enabled && suspended.effectiveState == .disabled)
        check(set(.build, true))
        let key = EngineeringCapability.build.storageKey
        let projectKey = "\(key).project.\(a.storageID)"
        let malformed: [Any] = [1, 0, "true", "0", 2.5, Data([1]), [1]]
        for (index, raw) in (malformed + [false]).enumerated() {
            // A stored CFBoolean true and NSNumber(1) can compare equal on
            // Darwin. Do not rely on an equal-value write changing plist type.
            store.removeObject(forKey: projectKey)
            check(store.object(forKey: projectKey) == nil)
            store.set(raw, forKey: projectKey)
            let override = load().status(for: .build, project: a).projectOverride
            precondition(override == nil, "Malformed project fixture \(index) accepted")
            count += 1
            check(!Policy.setStoredProjectOverride(.inherit, for: .build, project: a, defaults: store))
            check(load().status(for: .cache, project: a).reason == .dependencyUnknown)
            check(gate(load(), .cache) == .denied(.capabilityUnknown))
            check(gate(load(b), .cache, b) == .allowed)
            check(Policy.setStoredProjectOverride(.disabled, for: .build, project: a, defaults: store))
            check(load().status(for: .build, project: a).projectOverride == .disabled)
            check(gate(load(), .cache) == .denied(.dependencyDisabled))
        }
        check(Policy.setStoredProjectOverride(.disabled, for: .build, project: a, defaults: store))
        check(Policy.setStoredProjectOverride(.inherit, for: .build, project: a, defaults: store))
        for raw in malformed {
            // Isolate the global fixture too: a preceding Bool may compare
            // equal to the next integer in Darwin's preferences cache.
            store.removeObject(forKey: key)
            check(store.object(forKey: key) == nil)
            store.set(raw, forKey: key)
            check(load().status(for: .build).globalState == .unknown)
            check(gate(load(), .cache) == .denied(.capabilityUnknown))
            check(!set(.build, true))
            check(load().status(for: .build).globalState == .unknown)
            check(set(.build, false))
            check(load().status(for: .build).globalState == .disabled)
            check(gate(load(), .cache) == .denied(.dependencyDisabled))
        }
        print("EngineeringPolicyTests: \(count) checks passed")
    }
}
