import Foundation
#if canImport(Darwin)
import Darwin
#else
import Glibc
#endif

/// Reads and writes PendingShare data to the App Group shared container.
/// Compiled into both the main app target and the Share Extension target.
enum SharedContainerStore {
    static let appGroupID = "group.com.openminis.app"

    private static let pendingShareKey = "pendingShare"

    static var sharedDefaults: UserDefaults? {
        UserDefaults(suiteName: appGroupID)
    }

    /// Directory in the shared container for transferring attachment files.
    static var sharedFileDirectory: URL? {
        // Also compiled by the iOS Share Extension, which has no AppDirectories.
        #if os(macOS)
        AppDirectories.appGroupContainer(appGroupID)?
            .appendingPathComponent("ShareExtension", isDirectory: true)
        #else
        FileManager.default
            .containerURL(forSecurityApplicationGroupIdentifier: appGroupID)?
            .appendingPathComponent("ShareExtension", isDirectory: true)
        #endif
    }

    // MARK: - Cross-process handoff

    /// A delivery is immutable from routing until ACK. Its id survives process
    /// death; it is not the short-lived token for a particular UI attempt.
    struct Delivery: Codable, Equatable {
        let id: UUID
        let target: String
        let share: PendingShare
    }

    struct Inbox: Codable, Equatable {
        var pending: PendingShare?
        var deliveries: [Delivery] = []

        var isEmpty: Bool { pending == nil && deliveries.isEmpty }
        var items: [PendingShare.Item] { (pending?.items ?? []) + deliveries.flatMap { $0.share.items } }
    }

    static let lifetime: TimeInterval = 300

    private static func persist(_ inbox: Inbox, to url: URL) throws {
        let encoder = JSONEncoder()
        encoder.dateEncodingStrategy = .iso8601
        try encoder.encode(inbox).write(to: url, options: .atomic)
    }

    /// Both the extension and Open In write here. Lock a stable inode, NOT the
    /// manifest replaced by .atomic. Only metadata IO runs under this lock.
    /// A failed read/write leaves the previous handoff untouched.
    private static func transaction(_ mutate: (inout Inbox) -> Void) -> Inbox? {
        guard let root = sharedFileDirectory?.deletingLastPathComponent() else {
            NSLog("[Share] transaction stage=root unavailable")
            return nil
        }
        let lock = root.appendingPathComponent(".pendingShare.lock")
        var fd: Int32
        repeat { fd = open(lock.path, O_CREAT | O_RDWR | O_CLOEXEC, mode_t(0o600)) } while fd < 0 && errno == EINTR
        guard fd >= 0 else { NSLog("[Share] transaction stage=open errno=%d", errno); return nil }
        defer { close(fd) }
        while flock(fd, LOCK_EX) != 0 {
            let code = errno
            if code == EINTR { continue }
            NSLog("[Share] transaction stage=flock errno=%d", code)
            return nil
        }
        defer { flock(fd, LOCK_UN) }
        let url = root.appendingPathComponent(".pendingShare.json")
        var stage = "read"
        do {
            let bytes: Data
            do {
                bytes = try Data(contentsOf: url)
            } catch CocoaError.fileReadNoSuchFile {
                // One-time upgrade from the previous App Group defaults. A
                // consumed manifest remains empty so this cannot replay.
                bytes = sharedDefaults?.data(forKey: pendingShareKey) ?? Data()
            }
            stage = "decode"
            let decoder = JSONDecoder()
            decoder.dateDecodingStrategy = .iso8601
            let old: Inbox
            if bytes.isEmpty {
                old = Inbox()
            } else if let inbox = try? decoder.decode(Inbox.self, from: bytes) {
                old = inbox
            } else {
                // Pre-journal single-record manifest (or the legacy defaults).
                old = Inbox(pending: try decoder.decode(PendingShare.self, from: bytes))
            }
            var inbox = old
            mutate(&inbox)
            if old != inbox {
                stage = "encode-write"
                try Self.persist(inbox, to: url)
                stage = "cleanup"
                sharedDefaults?.removeObject(forKey: pendingShareKey)
                // Never delete a file still referenced by another delivery.
                // No cleanup on a failed commit, including a failed ACK.
                let kept = Set(inbox.items.filter { $0.kind == .attachment }.map(\.value))
                removeSharedFiles(for: old.items.filter { $0.kind == .attachment && !kept.contains($0.value) })
            }
            return inbox
        } catch {
            let failure = error as NSError
            NSLog("[Share] transaction stage=%@ domain=%@ code=%ld", stage, failure.domain, failure.code)
            if let reason = failure.userInfo[NSUnderlyingErrorKey] as? NSError {
                NSLog("[Share] transaction stage=%@ underlying domain=%@ code=%ld", stage, reason.domain, reason.code)
            }
            return nil
        }
    }

    /// The extension and Open In must both merge inside the same transaction.
    @discardableResult
    static func savePendingShare(_ share: PendingShare) -> Bool {
        updatePendingShare { existing in
            PendingShare(items: ShareItemRules.merge(existing: existing?.items ?? [], new: share.items),
                         timestamp: share.timestamp)
        }
    }

    static func updatePendingShare(_ make: (PendingShare?) -> PendingShare) -> Bool {
        var accepted = false
        let committed = transaction { inbox in
            let fresh = inbox.pending.flatMap { Date().timeIntervalSince($0.timestamp) < lifetime ? $0 : nil }
            let share = make(fresh)
            guard !share.items.isEmpty else { return }
            inbox.pending = share
            accepted = true
        }
        return accepted && committed != nil
    }

    /// Only the unaddressed slot can take the current route. Reopening the app
    /// cannot retarget any previously routed record, nor restart its TTL.
    static func inbox(routingTo target: String? = nil) -> Inbox? {
        transaction { inbox in
            let now = Date()
            inbox.deliveries.removeAll { now.timeIntervalSince($0.share.timestamp) >= lifetime }
            guard let share = inbox.pending else { return }
            guard now.timeIntervalSince(share.timestamp) < lifetime else {
                inbox.pending = nil
                return
            }
            guard let target, !target.isEmpty else { return }
            let ownedFiles = Set(inbox.deliveries.flatMap { $0.share.items }
                .filter { $0.kind == .attachment }.map(\.value))
            let items = share.items.filter { $0.kind != .attachment || !ownedFiles.contains($0.value) }
            inbox.pending = nil
            if !items.isEmpty {
                let payload = PendingShare(items: items, timestamp: share.timestamp)
                inbox.deliveries.append(Delivery(id: UUID(), target: target, share: payload))
            }
        }
    }

    /// Fail closed: a stale receipt or IO error cannot confirm a different
    /// batch. The caller must roll back tentative composer changes on false.
    static func acknowledge(_ delivery: Delivery) -> Bool {
        var matched = false
        let committed = transaction { inbox in
            guard let index = inbox.deliveries.firstIndex(of: delivery) else { return }
            inbox.deliveries.remove(at: index)
            matched = true
        }
        return matched && committed != nil
    }

    /// Remove only the attachment files named by a consumed/stale record.
    /// Never sweep the whole directory: another share may have copied a file
    /// there after this record was read.
    static func removeSharedFiles(for items: [PendingShare.Item]) {
        removeSharedFiles(named: items.compactMap { item in
            item.kind == .attachment ? item.value : nil
        })
    }

    /// Both injection and cleanup require an actual regular file, not a
    /// directory, a symlink or a path supplied by a corrupt record.
    static func attachmentURL(named name: String) -> URL? {
        guard !name.isEmpty, name != ".", name != "..", !name.contains("/"),
              !name.utf8.contains(0), let dir = sharedFileDirectory else { return nil }
        let url = dir.appendingPathComponent(name, isDirectory: false)
        guard let attrs = try? FileManager.default.attributesOfItem(atPath: url.path),
              attrs[.type] as? FileAttributeType == .typeRegular else { return nil }
        return url
    }

    static func removeSharedFiles(named names: [String]) {
        for name in Set(names) {
            guard let file = attachmentURL(named: name) else { continue }
            try? FileManager.default.removeItem(at: file)
        }
    }

    /// Legacy full sweep retained for callers outside the hand-off path.
    /// Production share consumption uses `removeSharedFiles(for:)` above.
    static func cleanSharedFiles() {
        guard let dir = sharedFileDirectory else { return }
        let fm = FileManager.default
        if let files = try? fm.contentsOfDirectory(at: dir, includingPropertiesForKeys: nil) {
            for file in files {
                try? fm.removeItem(at: file)
            }
        }
    }
}
