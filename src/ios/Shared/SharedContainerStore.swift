import Foundation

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

    // MARK: - Write (called by Share Extension)

    /// Save a pending share and report whether the App Group accepted it.
    /// A false result must never be treated as a successful hand-off: the
    /// extension will cancel instead of opening the app with a missing file.
    @discardableResult
    static func savePendingShare(_ share: PendingShare) -> Bool {
        guard let defaults = sharedDefaults else { return false }
        let encoder = JSONEncoder()
        encoder.dateEncodingStrategy = .iso8601
        guard let data = try? encoder.encode(share) else { return false }
        defaults.set(data, forKey: pendingShareKey)
        guard defaults.synchronize() else { return false }
        // cfprefsd is the cross-process store used by the app and extension;
        // read back the exact bytes so an I/O failure cannot become a success.
        return defaults.data(forKey: pendingShareKey) == data
    }

    // MARK: - Read & Consume (called by main app)

    static func loadPendingShare() -> PendingShare? {
        guard let defaults = sharedDefaults,
              let data = defaults.data(forKey: pendingShareKey) else { return nil }
        let decoder = JSONDecoder()
        decoder.dateDecodingStrategy = .iso8601
        return try? decoder.decode(PendingShare.self, from: data)
    }

    static func clearPendingShare() {
        sharedDefaults?.removeObject(forKey: pendingShareKey)
        sharedDefaults?.synchronize()
    }

    /// Remove only the attachment files named by a consumed/stale record.
    /// Never sweep the whole directory: another share may have copied a file
    /// there after this record was read.
    static func removeSharedFiles(for items: [PendingShare.Item]) {
        removeSharedFiles(named: items.compactMap { item in
            item.kind == .attachment ? item.value : nil
        })
    }

    static func removeSharedFiles(named names: [String]) {
        guard let dir = sharedFileDirectory else { return }
        let fm = FileManager.default
        let directory = dir.standardizedFileURL
        for name in Set(names) {
            // PendingShare values are generated basenames, not paths.  Reject
            // malformed values so cleanup can never escape the App Group.
            guard !name.isEmpty, name == URL(fileURLWithPath: name).lastPathComponent,
                  name != ".", name != ".." else { continue }
            let file = directory.appendingPathComponent(name).standardizedFileURL
            guard file.deletingLastPathComponent() == directory else { continue }
            try? fm.removeItem(at: file)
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
