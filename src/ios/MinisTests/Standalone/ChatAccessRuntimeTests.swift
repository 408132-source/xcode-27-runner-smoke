// Compile with production policy + ScopedWorkspace blocks using check_chat_access.py.
import Foundation
@main struct AccessTests {
    private static func report(_ message: String) {
        FileHandle.standardError.write(Data((message + "\n").utf8))
    }

    @MainActor static func main() async {
        do {
            let n = try await runChecks()
            print("PASS \(n) chat policy + workspace checks")
        } catch {
            report("FAIL: unexpected Swift error: \(error)")
            exit(1)
        }
    }

    @MainActor private static func runChecks() async throws -> Int {
        report("chat-access: policy")
        var n = 0
        func check(_ value: Bool, _ label: String) {
            guard value else { report("FAIL: " + label); exit(1) }; n += 1
        }
        let suite = "access-test-" + UUID().uuidString
        let prefs = UserDefaults(suiteName: suite)!
        defer { prefs.removePersistentDomain(forName: suite) }
        let store = ChatAccessStore(prefs)
        let workspace = ChatAccess(profile: .init(mode: .workspace), persona: "简短", reviewActions: true)
        let restricted = ChatAccess(profile: .restricted)
        check(store.read(ChatAccessStore.chat("legacy")) == ChatAccess(), "legacy")
        check(store.save(workspace, to: ChatAccessStore.newChats), "save defaults")
        store.seed("a", parent: nil)
        store.save(restricted, to: ChatAccessStore.newChats)
        store.seed("b", parent: nil)
        check(store.read(ChatAccessStore.chat("a")) == workspace, "isolated prior default")
        check(store.read(ChatAccessStore.chat("b")) == restricted, "new default")
        check(store.save(workspace, to: ChatAccessStore.draft("draft")), "save draft")
        store.promote(store.read(ChatAccessStore.draft("draft")), draftID: "draft", sessionID: "b")
        check(store.read(ChatAccessStore.chat("b")) == workspace, "promotion")
        check(prefs.object(forKey: ChatAccessStore.draft("draft")) == nil, "draft cleanup")
        prefs.set(Data([0xff]), forKey: ChatAccessStore.chat("bad"))
        check(store.read(ChatAccessStore.chat("bad")) == .closed, "corrupt")
        check(!store.save(ChatAccess(persona: String(repeating: "x", count: 2001)), to: "bad"), "oversize")
        check(workspace.prompt.contains("简短") && ChatAccess().prompt.isEmpty, "style")
        for tool in ["read_image", "web_search", "browser_use", "memory_get", "subagent_task", "shell_execute", "unknown"] {
            check(!restricted.profile.allows(toolName: tool) && !workspace.profile.allows(toolName: tool), tool)
        }
        for tool in ["file_read", "user_ask"] { check(restricted.profile.allows(toolName: tool), tool) }
        for tool in ["file_write", "file_edit"] {
            check(!restricted.profile.allows(toolName: tool) && workspace.profile.allows(toolName: tool), tool)
        }
        for a in [ChatAccess(), workspace, restricted] {
            for b in [ChatAccess(), workspace, restricted] {
                let limited = a.narrowed(by: b)
                for tool in ["file_read", "file_write", "shell_execute"] {
                    check(limited.profile.allows(toolName: tool) == (a.profile.allows(toolName: tool) && b.profile.allows(toolName: tool)), "intersection")
                }
                check(limited.reviewActions == (a.reviewActions || b.reviewActions), "review intersection")
            }
        }
        let r = ChatActionReview(sessionID: "a", callID: "id", tool: "file_write", arguments: "{}", deadline: 120)
        for decision in [ChatActionReview.Decision.allow, .deny, .cancel] {
            check(r.accepts(decision, id:r.id, sessionID:"a", now:119, cancelled:false) == (decision == .allow), "decision")
        }
        check(!r.accepts(.allow, id:r.id, sessionID:"a", now:120, cancelled:false), "expiry")
        check(!r.accepts(.allow, id:r.id, sessionID:"b", now:1, cancelled:false), "wrong chat")
        check(!r.accepts(.allow, id:UUID(), sessionID:"a", now:1, cancelled:false), "stale")
        check(!r.accepts(.allow, id:r.id, sessionID:"a", now:1, cancelled:true), "cancel")
        report("chat-access: workspace setup")
        let fm = FileManager.default
        let base = fm.temporaryDirectory.appendingPathComponent(suite)
        try fm.createDirectory(at: base, withIntermediateDirectories: false)
        defer { try? fm.removeItem(at: base) }
        let sid = UUID().uuidString, prefix = "/var/minis/workspace/"
        let root = base.appendingPathComponent(sid + "/workspace")
        func run(_ name: String, _ path: String, _ args: [String: Any] = [:], session: String? = nil) async throws -> String {
            var obj = args; obj["path"] = path
            let json = String(decoding: try JSONSerialization.data(withJSONObject: obj), as: UTF8.self)
            return try await ScopedWorkspace.shared.perform(base: base, session: session ?? sid, tool: name, json: json)
        }
        report("chat-access: actor file I/O")
        let file = prefix + "dir/a"
        _ = try await run("file_write", file, ["create_dirs":true,"content":"abc\ndef"])
        report("chat-access: actor first write")
        check(try await run("file_read", file, ["offset":2]) == "def", "offset")
        report("chat-access: actor offset read")
        _ = try await run("file_write", file, ["append":true,"content":"中"])
        report("chat-access: actor append")
        _ = try await run("file_edit", file, ["old_string":"abc", "new_string":"updated"])
        report("chat-access: actor edit")
        check(try await run("file_read", file) == "updated\ndef中", "append+edit")
        report("chat-access: actor final read")
        report("chat-access: links and denials")
        let other = base.appendingPathComponent("outside")
        try Data("DO NOT CHANGE".utf8).write(to: other)
        try fm.createSymbolicLink(at: root.appendingPathComponent("symlink"), withDestinationURL: other)
        try fm.createSymbolicLink(at: root.appendingPathComponent("dirlink"), withDestinationURL: base)
        try fm.linkItem(at: other, to: root.appendingPathComponent("hard"))
        for bad in [prefix+"symlink", prefix+"dirlink/outside", prefix+"hard", prefix+"../outside", prefix+"dir/../a", prefix+"/a", "/var/minis/shared/a", prefix+"dir/a\0end", prefix+".", prefix] {
            for tool in ["file_read", "file_write"] {
                do { _ = try await run(tool, bad, ["content":"changed"]); check(false, bad) }
                catch { check(true, "denied") }
            }
        }
        do { _ = try await run("file_read", file, session:".."); check(false,"session traversal") }
        catch { check(true, "bad identity") }
        do { _ = try await run("file_read", file, session:UUID().uuidString); check(false, "cross session") }
        catch { check(true, "other session") }
        check(try Data(contentsOf: other) == Data("DO NOT CHANGE".utf8), "outside intact")
        report("chat-access: cleanup")
        return n
    }
}
