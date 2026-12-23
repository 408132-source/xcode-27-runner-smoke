import Foundation

@main
struct ShareStoreTests {
    enum Failure: Error { case failed(String) }
    static func expect(_ condition: Bool, _ name: String) throws {
        guard condition else { throw Failure.failed(name) }
        print("PASS \(name)")
    }
    static func reject(_ name: String, _ block: () throws -> Void) throws {
        do { try block() } catch { print("PASS \(name)"); return }
        throw Failure.failed(name)
    }
    static func main() throws {
        let root = FileManager.default.temporaryDirectory.appendingPathComponent("minis-share-r2-\(UUID())")
        guard !FileManager.default.fileExists(atPath: root.path) else { throw Failure.failed("fresh root") }
        try FileManager.default.createDirectory(at: root, withIntermediateDirectories: true)
        // Same filesystem directory, deliberately stripped of URL's directory
        // hint. Ancestor traversal must compare canonical paths, not URL ==.
        SharedContainerStore.hostContainerURL = URL(fileURLWithPath: root.path, isDirectory: false)
        guard let files = SharedContainerStore.sharedFileDirectory else { throw Failure.failed("group") }
        try FileManager.default.createDirectory(at: files, withIntermediateDirectories: true)
        try Data([1,2,3]).write(to: files.appendingPathComponent("a.bin"))
        try expect(try SharedContainerStore.pendingRecordIDs().isEmpty, "old files not records")
        let share = PendingShare(items: [.init(kind: .attachment, value: "a.bin"),
            .init(kind: .inlineText, value: "hello")], timestamp: Date(timeIntervalSince1970: 1700000000))
        let a = UUID(), b = UUID()
        try SharedContainerStore.savePendingShare(share, id: a)
        try expect(try SharedContainerStore.loadRecord(a).share == share,
            "root without directory hint publishes and loads without ancestor loop")
        try SharedContainerStore.savePendingShare(share, id: a)
        try expect(try SharedContainerStore.pendingRecordIDs() == [a], "idempotent request")
        let folderDraft = "__new__folder-fixture"
        let folderRecordID = UUID()
        try SharedContainerStore.savePendingShare(share, target: folderDraft, id: folderRecordID)
        let folderRecord = try SharedContainerStore.loadRecord(folderRecordID)
        let folderProgress = try SharedContainerStore.progress(folderRecord)
        try expect(folderProgress?.matches(sessionId: nil, draftId: folderDraft) == true,
            "folder-drop share is durably bound to its new draft before publish")
        try expect(folderProgress?.terminal.isEmpty == true,
            "folder-drop bound share remains pending for user-visible attachment injection")
        try expect(try SharedContainerStore.pendingRecordIDs().contains(folderRecordID),
            "folder-drop commit point exposes the bound record")
        let emptyTargetID = UUID()
        try reject("empty bound target is not published") {
            try SharedContainerStore.savePendingShare(share, target: "", id: emptyTargetID)
        }
        try expect(!(try SharedContainerStore.pendingRecordIDs().contains(emptyTargetID)),
            "invalid folder target leaves no visible record")
        try reject("bound id collision cannot overwrite record") {
            try SharedContainerStore.savePendingShare(share, target: "different-draft", id: folderRecordID)
        }
        try expect(try SharedContainerStore.progress(try SharedContainerStore.loadRecord(folderRecordID))?.target == folderDraft,
            "bound folder target survives conflicting duplicate")
        let record = try SharedContainerStore.loadRecord(a)
        try expect(record.share == share, "payload roundtrip")
        _ = try SharedContainerStore.bind(record, target: "chat-A")
        try expect(try SharedContainerStore.bind(record, target: "chat-B").target == "chat-A", "no retarget")
        let owned = try SharedContainerStore.retainOwnedItem(record, index: 0)
        try SharedContainerStore.acknowledge(record, index: 0, target: "chat-A", ownedPath: owned.path)
        try SharedContainerStore.savePendingShare(share, id: b)
        try expect(try SharedContainerStore.loadRecord(b).id == b, "ACK A retains B")
        try expect(try SharedContainerStore.progress(record)?.accepted == [0], "partial ACK")
        try expect(FileManager.default.fileExists(atPath: files.appendingPathComponent("a.bin").path), "source retained")
        try reject("wrong target ACK") {
            try SharedContainerStore.acknowledge(record, index: 1, target: "other", ownedPath: "")
        }
        try reject("wrong item ACK") {
            try SharedContainerStore.acknowledge(record, index: 9, target: "chat-A", ownedPath: "")
        }
        try reject("empty not published") {
            try SharedContainerStore.savePendingShare(PendingShare(items: [], timestamp: Date()))
        }
        try reject("traversal not published") {
            try SharedContainerStore.savePendingShare(PendingShare(items: [
                .init(kind: .attachment, value: "../bad")], timestamp: Date()))
        }
        // Production decision interface: failed import/attachment never ACKs;
        // explicit cancellation is tracked separately from successful import.
        let c = UUID()
        try SharedContainerStore.savePendingShare(share, id: c)
        let cancelled = try SharedContainerStore.loadRecord(c)
        _ = try SharedContainerStore.bind(cancelled, target: "chat-C")
        try expect(SharedContainerStore.ProviderDecision.cancel.isTerminal, "cancel is terminal decision")
        try expect(!SharedContainerStore.ProviderDecision.importResult(false).isTerminal, "failed import retained decision")
        try SharedContainerStore.finishProvider(cancelled, index: 0, target: "chat-C",
            decision: .importResult(false), ownedPath: nil)
        try SharedContainerStore.finishProvider(cancelled, index: 1, target: "chat-C",
            decision: .attachmentResult(false), ownedPath: nil)
        try expect(try SharedContainerStore.progress(cancelled)?.terminal.isEmpty == true, "failed callbacks do not ACK")
        try SharedContainerStore.finishProvider(cancelled, index: 0, target: "chat-C", decision: .cancel, ownedPath: nil)
        let cp = try SharedContainerStore.progress(cancelled)
        try expect(cp?.dismissed == [0] && cp?.accepted.isEmpty == true && cp?.imported == nil,
            "cancel is dismissal not import success")
        try SharedContainerStore.finishProvider(cancelled, index: 0, target: "chat-C", decision: .cancel, ownedPath: nil)
        try expect(try SharedContainerStore.progress(cancelled)?.dismissed == [0], "late duplicate cancel idempotent")
        try SharedContainerStore.finishProvider(cancelled, index: 1, target: "chat-C", decision: .importResult(true), ownedPath: nil)
        try expect(try SharedContainerStore.progress(cancelled)?.terminal.count == 2, "multi item callbacks finish individually")
        try reject("wrong target provider cancel") {
            try SharedContainerStore.finishProvider(record, index: 1, target: "chat-C", decision: .cancel, ownedPath: nil)
        }
        let rb = try SharedContainerStore.loadRecord(b)
        _ = try SharedContainerStore.bind(rb, target: "chat-B")
        try expect(try SharedContainerStore.progress(record)?.target != SharedContainerStore.progress(rb)?.target,
            "two IDs different targets never merge")
        try expect(SharedContainerStore.attachmentCacheName(record, index: 0) != SharedContainerStore.attachmentCacheName(rb, index: 0),
            "same filename different requests separate cache identity")
        try reject("conflicting payload cannot overwrite request") {
            try SharedContainerStore.savePendingShare(PendingShare(items: [.init(kind: .inlineText, value: "changed")], timestamp: share.timestamp), id: a)
        }
        try expect(try SharedContainerStore.loadRecord(a).share == share, "conflict leaves committed payload intact")
        let draft = "__new__fixture", d = UUID()
        try SharedContainerStore.savePendingShare(share, id: d)
        let rd = try SharedContainerStore.loadRecord(d)
        _ = try SharedContainerStore.bind(rd, target: draft)
        try SharedContainerStore.migrateTarget(rd, draftId: "__new__wrong", sessionId: "wrong-real")
        try expect(try SharedContainerStore.progress(rd)?.target == draft, "unrelated draft cannot migrate")
        try SharedContainerStore.migrateTarget(rd, draftId: draft, sessionId: "real-D")
        let dp = try SharedContainerStore.progress(rd)
        try expect(dp?.target == "real-D" && dp?.matches(sessionId: nil, draftId: draft) == true,
            "draft migrates preserving late callback alias")
        try expect(dp?.matches(sessionId: "chat-B", draftId: "__new__other") == false,
            "wrong target cannot recover")
        try expect(!SharedContainerStore.needsTextRestore("hello", existing: "original\nhello\nmore"), "restored text not duplicated")
        try expect(!SharedContainerStore.needsTextRestore("hello\nworld", existing: "original\nhello\nworld"), "multiline restore not duplicated")
        try expect(SharedContainerStore.needsTextRestore("hello", existing: "original"), "missing text offered for explicit restore")
        try expect(try SharedContainerStore.progress(SharedContainerStore.loadRecord(a))?.accepted == [0],
            "reloaded accepted receipt available for explicit recovery")
        try expect(SharedContainerStore.errorCode(SharedContainerStore.StoreError.targetMismatch) == "targetMismatch",
            "error feedback is typed and contains no payload")
        try reject("missing owned file cannot ACK") {
            try SharedContainerStore.acknowledge(record, index: 1, target: "chat-A", ownedPath: files.appendingPathComponent("missing").path)
        }
        let probe = files.appendingPathComponent("probe.json")
        try Data(repeating: 32, count: 1_048_577).write(to: probe)
        try reject("provider probe bounded before JSON decode") { _ = try SharedContainerStore.providerProbeData(at: probe) }
        try reject("nonregular provider file rejected") { _ = try SharedContainerStore.providerProbeData(at: files) }
        let linked = files.appendingPathComponent("link.bin")
        try FileManager.default.createSymbolicLink(at: linked, withDestinationURL: files.appendingPathComponent("a.bin"))
        try reject("symlink attachment cannot publish") {
            try SharedContainerStore.savePendingShare(PendingShare(items: [.init(kind: .attachment, value: "link.bin")], timestamp: share.timestamp))
        }
        let path = root.appendingPathComponent("ShareHandoff-v2/records/\(b.uuidString).json")
        try Data("{".utf8).write(to: path, options: .atomic)
        try reject("corrupt record distinguished") { _ = try SharedContainerStore.loadRecord(b) }
        try Data(repeating: 32, count: 2*1024*1024+1).write(to: path, options: .atomic)
        try reject("oversized bounded") { _ = try SharedContainerStore.loadRecord(b) }
        // All fixture data is retained for inspection. No arguments/environment required.
        print("HOST COMPLETE fixtures=\(root.path)")
    }
}
