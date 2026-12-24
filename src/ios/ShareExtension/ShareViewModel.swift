import Foundation
import UIKit
import UniformTypeIdentifiers

/// Processes NSExtensionItems from the share sheet, saves files to the shared
/// container, and writes a PendingShare for the main app to consume.
///
/// Main-actor bound: the view controller reads its state when the time limit
/// cuts processing short, while a provider load may still be suspended.
@MainActor
final class ShareViewModel {
    private var pendingItems: [PendingShare.Item] = []
    private let inlineTextLimit = 1000
    /// [T-share-one-link] What the providers returned, before the rules in
    /// `ShareItemRules.reduce` decide what one share keeps.
    private var candidates: [ShareItemRules.Candidate] = []
    private var currentGroup = 0

    /// How many items this share produced (after `processExtensionItems`).
    var itemCount: Int { pendingItems.count }

    /// Process all extension items from the share context.
    func processExtensionItems(_ extensionItems: [NSExtensionItem]) async {
        pendingItems.removeAll()
        candidates.removeAll()

        let fm = FileManager.default
        if let dir = SharedContainerStore.sharedFileDirectory {
            try? fm.createDirectory(at: dir, withIntermediateDirectories: true)
        }

        for (group, extensionItem) in extensionItems.enumerated() {
            guard let attachments = extensionItem.attachments else { continue }
            currentGroup = group

            for provider in attachments {
                if provider.hasItemConformingToTypeIdentifier(UTType.url.identifier) {
                    await processURL(provider)
                } else if provider.hasItemConformingToTypeIdentifier(UTType.plainText.identifier) {
                    await processText(provider)
                } else if provider.hasItemConformingToTypeIdentifier(UTType.image.identifier) {
                    await processImage(provider)
                } else if provider.hasItemConformingToTypeIdentifier(UTType.movie.identifier) {
                    await processVideo(provider)
                } else if provider.hasItemConformingToTypeIdentifier(UTType.item.identifier) {
                    await processFile(provider)
                }
            }
        }
        finalizeItems()
    }

    /// [T-share-one-link] Apply the rules, then turn what is left into items.
    /// Also called when processing is cut short by the extension's time limit,
    /// so whatever was loaded by then is still delivered.
    func finalizeItems() {
        let kept = ShareItemRules.reduce(candidates)
        if kept.count != candidates.count {
            NSLog("[ShareExt] rules kept %d of %d loaded values", kept.count, candidates.count)
        }
        pendingItems = kept.compactMap { candidate in
            switch candidate.source {
            case .attachment:
                return .init(kind: .attachment, value: candidate.value)
            case .webURL:
                return .init(kind: .inlineText, value: candidate.value)
            case .text:
                guard candidate.value.count > inlineTextLimit else {
                    return .init(kind: .inlineText, value: candidate.value)
                }
                let suggestedName = "shared-text-\(UUID().uuidString.prefix(8)).txt"
                guard let fileName = copyDataToShared(
                    Data(candidate.value.utf8), suggestedName: suggestedName) else { return nil }
                return .init(kind: .attachment, value: fileName)
            }
        }
    }

    private func add(_ source: ShareItemRules.Candidate.Source, _ value: String) {
        candidates.append(.init(source: source, value: value, group: currentGroup))
    }

    /// Save pending share and return true on success.
    /// [T-share-buffer-merge] MERGE with any unconsumed previous share instead
    /// of overwriting it. Rapid consecutive shares (user shares screenshot A,
    /// then B a few seconds later, before the main app ran
    /// processPendingShare) used to silently lose A: this save() replaced the
    /// App Group record wholesale. Attachment file names are UUID-suffixed so
    /// the merged item lists never collide on disk. The 300s window matches
    /// checkForPendingShare's staleness cutoff; anything older is abandoned
    /// content whose files the main app will clean up.
    func save() -> Bool {
        guard !pendingItems.isEmpty else { return false }
        var items = pendingItems
        if let existing = SharedContainerStore.loadPendingShare(),
           Date().timeIntervalSince(existing.timestamp) < 300 {
            NSLog("[ShareExt] save: merging %d existing unconsumed items with %d new",
                  existing.items.count, pendingItems.count)
            // [T-share-one-link] The same link shared twice in a row stays one line.
            items = ShareItemRules.merge(existing: existing.items, new: items)
        }
        let share = PendingShare(items: items, timestamp: Date())
        return SharedContainerStore.savePendingShare(share)
    }

    // MARK: - Processors

    private func processURL(_ provider: NSItemProvider) async {
        guard let item = try? await provider.loadItem(forTypeIdentifier: UTType.url.identifier),
              let url = item as? URL else { return }

        // file:// URLs are local files — treat them as file attachments, not
        // inline text.  Add the candidate only after a verified copy exists.
        if url.isFileURL {
            if let fileName = copyFileToShared(from: url) {
                add(.attachment, fileName)
            }
            return
        }

        add(.webURL, url.absoluteString)
    }

    /// Copy a local file URL to the shared container as an attachment.
    /// The source is read while its security scope is active; the destination
    /// is first written to a unique `.part` file, then moved into place.  A
    /// failed copy therefore produces no candidate and never overwrites a
    /// concurrent share's file.
    private func copyFileToShared(from url: URL, suggestedName: String? = nil) -> String? {
        let accessed = url.startAccessingSecurityScopedResource()
        defer { if accessed { url.stopAccessingSecurityScopedResource() } }

        // Keep the existing image behaviour for local image URLs.
        let ext = url.pathExtension.lowercased()
        if ["jpg", "jpeg", "png", "gif", "webp", "heic"].contains(ext),
           let data = try? Data(contentsOf: url),
           let image = UIImage(data: data),
           let jpegData = image.jpegData(compressionQuality: 0.85) {
            return copyDataToShared(jpegData, suggestedName: "shared-image.jpg")
        }

        return copyFileToSharedContainer(from: url, suggestedName: suggestedName ?? url.lastPathComponent)
    }

    /// Copy bytes supplied directly by an item provider.  This is the fallback
    /// for providers (including Files) that return Data rather than a URL.
    private func copyDataToShared(_ data: Data, suggestedName: String) -> String? {
        guard let dir = SharedContainerStore.sharedFileDirectory else { return nil }
        do {
            try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        } catch {
            NSLog("[ShareExt] cannot create shared directory: %@", error.localizedDescription)
            return nil
        }

        let fileName = uniqueSharedFileName(suggestedName)
        let destination = dir.appendingPathComponent(fileName)
        let temporary = dir.appendingPathComponent(".\(UUID().uuidString).part")
        do {
            try data.write(to: temporary, options: .atomic)
            try FileManager.default.moveItem(at: temporary, to: destination)
            guard isRegularSharedFile(destination) else {
                try? FileManager.default.removeItem(at: destination)
                return nil
            }
            return fileName
        } catch {
            try? FileManager.default.removeItem(at: temporary)
            NSLog("[ShareExt] cannot cache provider data: %@", error.localizedDescription)
            return nil
        }
    }

    private func copyFileToSharedContainer(from source: URL, suggestedName: String) -> String? {
        guard let dir = SharedContainerStore.sharedFileDirectory else { return nil }
        let fm = FileManager.default
        do {
            try fm.createDirectory(at: dir, withIntermediateDirectories: true)
        } catch {
            NSLog("[ShareExt] cannot create shared directory: %@", error.localizedDescription)
            return nil
        }

        // UUID names make parallel extension invocations independent.  The
        // destination is never passed with overwrite semantics.
        for _ in 0..<3 {
            let fileName = uniqueSharedFileName(suggestedName)
            let destination = dir.appendingPathComponent(fileName)
            let temporary = dir.appendingPathComponent(".\(UUID().uuidString).part")
            do {
                let accessed = source.startAccessingSecurityScopedResource()
                defer { if accessed { source.stopAccessingSecurityScopedResource() } }
                try fm.copyItem(at: source, to: temporary)
                guard isRegularSharedFile(temporary) else {
                    try? fm.removeItem(at: temporary)
                    return nil
                }
                try fm.moveItem(at: temporary, to: destination)
                guard isRegularSharedFile(destination) else {
                    try? fm.removeItem(at: destination)
                    return nil
                }
                return fileName
            } catch {
                // Only the private staging path is ours to remove.  Never
                // remove a destination that may belong to another invocation.
                try? fm.removeItem(at: temporary)
                NSLog("[ShareExt] cannot cache provider file: %@", error.localizedDescription)
            }
        }
        return nil
    }

    private func uniqueSharedFileName(_ suggestedName: String) -> String {
        let base = URL(fileURLWithPath: suggestedName).lastPathComponent
        let safe = base.isEmpty || base == "." || base == ".." ? "shared-file" : base
        return "shared-\(UUID().uuidString.prefix(8))_\(safe)"
    }

    private func isRegularSharedFile(_ url: URL) -> Bool {
        guard FileManager.default.fileExists(atPath: url.path) else { return false }
        return (try? url.resourceValues(forKeys: [.isRegularFileKey]).isRegularFile) == true
    }

    private func processText(_ provider: NSItemProvider) async {
        guard let item = try? await provider.loadItem(forTypeIdentifier: UTType.plainText.identifier),
              let text = item as? String else { return }

        // Long text becomes a file in `finalizeItems`, after the rules ran.
        add(.text, text)
    }

    private func processImage(_ provider: NSItemProvider) async {
        if let item = try? await provider.loadItem(forTypeIdentifier: UTType.image.identifier) {
            var image: UIImage?
            if let uiImage = item as? UIImage {
                image = uiImage
            } else if let imageData = item as? Data {
                image = UIImage(data: imageData)
            } else if let url = item as? URL, let data = try? Data(contentsOf: url) {
                image = UIImage(data: data)
            }

            if let image,
               let jpegData = image.jpegData(compressionQuality: 0.85),
               let fileName = copyDataToShared(jpegData, suggestedName: "shared-image.jpg") {
                add(.attachment, fileName)
            }
        }
    }

    private func processVideo(_ provider: NSItemProvider) async {
        if let url = await loadFileRepresentation(from: provider, typeIdentifier: UTType.movie.identifier),
           let fileName = copyFileToShared(from: url, suggestedName: url.lastPathComponent) {
            add(.attachment, fileName)
            return
        }

        // A few providers expose a URL only through loadItem.
        if let item = try? await provider.loadItem(forTypeIdentifier: UTType.movie.identifier),
           let url = (item as? URL) ?? (item as? NSURL).map({ $0 as URL }),
           let fileName = copyFileToShared(from: url, suggestedName: url.lastPathComponent) {
            add(.attachment, fileName)
        }
    }

    /// Files.app may advertise a concrete data type (for example a Debian
    /// package) rather than `public.item`, and may return either a temporary
    /// file URL or Data.  Use the provider's registered type instead of
    /// assuming `loadItem(public.item)` returns URL.
    private func processFile(_ provider: NSItemProvider) async {
        guard let typeIdentifier = fileTypeIdentifier(for: provider) else { return }
        let suggestedName = provider.suggestedName ?? "shared-file"

        if let url = await loadFileRepresentation(from: provider, typeIdentifier: typeIdentifier),
           let fileName = copyFileToShared(from: url, suggestedName: suggestedName) {
            add(.attachment, fileName)
            return
        }

        if let item = try? await provider.loadItem(forTypeIdentifier: typeIdentifier) {
            if let url = (item as? URL) ?? (item as? NSURL).map({ $0 as URL }),
               let fileName = copyFileToShared(from: url, suggestedName: suggestedName) {
                add(.attachment, fileName)
                return
            }
            if let data = item as? Data,
               let fileName = copyDataToShared(data, suggestedName: suggestedName) {
                add(.attachment, fileName)
            }
        }
    }

    private func fileTypeIdentifier(for provider: NSItemProvider) -> String? {
        let ignored: Set<String> = [
            UTType.url.identifier, UTType.plainText.identifier,
            UTType.image.identifier, UTType.movie.identifier
        ]
        let registered = provider.registeredTypeIdentifiers.filter { !ignored.contains($0) }
        if let dataType = registered.first(where: {
            UTType($0)?.conforms(to: .data) == true
        }) {
            return dataType
        }
        if let itemType = registered.first(where: {
            UTType($0)?.conforms(to: .item) == true
        }) {
            return itemType
        }
        return provider.hasItemConformingToTypeIdentifier(UTType.item.identifier)
            ? UTType.item.identifier : registered.first
    }

    private func loadFileRepresentation(from provider: NSItemProvider,
                                        typeIdentifier: String) async -> URL? {
        await withCheckedContinuation { continuation in
            provider.loadFileRepresentation(forTypeIdentifier: typeIdentifier) { url, _ in
                continuation.resume(returning: url)
            }
        }
    }
}
