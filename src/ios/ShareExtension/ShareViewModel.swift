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
    private var finalized = false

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
                guard !finalized, !Task.isCancelled else { return }
                if provider.hasItemConformingToTypeIdentifier(UTType.fileURL.identifier) {
                    await processURL(provider, type: UTType.fileURL.identifier)
                } else if provider.hasItemConformingToTypeIdentifier(UTType.url.identifier) {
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
        guard !finalized else { return }
        finalized = true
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
        guard !finalized, !Task.isCancelled else {
            if source == .attachment { SharedContainerStore.removeSharedFiles(named: [value]) }
            return
        }
        candidates.append(.init(source: source, value: value, group: currentGroup))
    }

    func save() -> Bool {
        guard !pendingItems.isEmpty else { return false }
        let saved = SharedContainerStore.updatePendingShare { existing in
            var items = pendingItems
            if let existing {
                items = ShareItemRules.merge(existing: existing.items, new: items)
            }
            return PendingShare(items: items, timestamp: Date())
        }
        if !saved { SharedContainerStore.removeSharedFiles(for: pendingItems) }
        return saved
    }

    // MARK: - Processors

    private func processURL(_ provider: NSItemProvider, type: String = UTType.url.identifier) async {
        guard let item = try? await provider.loadItem(forTypeIdentifier: type),
              let url = item as? URL else {
            if !finalized { await processFile(provider) }
            return
        }
        guard !finalized else { return }

        // file:// URLs are local files — treat them as file attachments, not
        // inline text.  Add the candidate only after a verified copy exists.
        if url.isFileURL {
            if let fileName = copyFileToShared(from: url) {
                add(.attachment, fileName)
            } else {
                await processFile(provider)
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
        guard url.isFileURL else { return nil }
        let accessed = url.startAccessingSecurityScopedResource()
        defer { if accessed { url.stopAccessingSecurityScopedResource() } }

        guard Self.isRegularSharedFile(url) else { return nil }
        // Keep the existing image behaviour for local image URLs.
        let ext = url.pathExtension.lowercased()
        if ["jpg", "jpeg", "png", "gif", "webp", "heic"].contains(ext),
           let data = try? Data(contentsOf: url),
           let image = UIImage(data: data),
           let jpegData = image.jpegData(compressionQuality: 0.85) {
            return copyDataToShared(jpegData, suggestedName: "shared-image.jpg")
        }

        return Self.copyFileToSharedContainer(from: url, suggestedName: suggestedName ?? url.lastPathComponent)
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

        let fileName = Self.uniqueSharedFileName(suggestedName)
        let destination = dir.appendingPathComponent(fileName)
        let temporary = dir.appendingPathComponent(".\(UUID().uuidString).part")
        do {
            try data.write(to: temporary, options: .atomic)
            try FileManager.default.moveItem(at: temporary, to: destination)
            guard Self.isRegularSharedFile(destination) else {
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

    private nonisolated static func copyFileToSharedContainer(from source: URL, suggestedName: String) -> String? {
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
            let fileName = Self.uniqueSharedFileName(suggestedName)
            let destination = dir.appendingPathComponent(fileName)
            let temporary = dir.appendingPathComponent(".\(UUID().uuidString).part")
            do {
                let accessed = source.startAccessingSecurityScopedResource()
                defer { if accessed { source.stopAccessingSecurityScopedResource() } }
                guard Self.isRegularSharedFile(source) else { return nil }
                try fm.copyItem(at: source, to: temporary)
                guard Self.isRegularSharedFile(temporary) else {
                    try? fm.removeItem(at: temporary)
                    return nil
                }
                try fm.moveItem(at: temporary, to: destination)
                guard Self.isRegularSharedFile(destination) else {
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

    private nonisolated static func uniqueSharedFileName(_ suggestedName: String) -> String {
        let base = URL(fileURLWithPath: suggestedName).lastPathComponent
        let safe = base.isEmpty || base == "." || base == ".." ? "shared-file" : base
        return "shared-\(UUID().uuidString.prefix(8))_\(safe)"
    }

    private nonisolated static func isRegularSharedFile(_ url: URL) -> Bool {
        guard FileManager.default.fileExists(atPath: url.path) else { return false }
        return (try? url.resourceValues(forKeys: [.isRegularFileKey]).isRegularFile) == true
    }

    private func processText(_ provider: NSItemProvider) async {
        guard let item = try? await provider.loadItem(forTypeIdentifier: UTType.plainText.identifier),
              !finalized else { return }
        // Files may advertise public.plain-text but vend the document URL;
        // preserve the file instead of dropping it on a failed String cast.
        if let url = item as? URL, url.isFileURL {
            if let fileName = copyFileToShared(from: url) { add(.attachment, fileName) }
        } else if let text = (item as? String) ?? (item as? Data).flatMap({ String(data: $0, encoding: .utf8) }),
                  !text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
            add(.text, text)
        }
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
        if let fileName = await stageFileRepresentation(from: provider, typeIdentifier: UTType.movie.identifier) {
            add(.attachment, fileName)
            return
        }

        guard !finalized else { return }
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

        if let fileName = await stageFileRepresentation(from: provider, typeIdentifier: typeIdentifier) {
            add(.attachment, fileName)
            return
        }

        if !finalized, let item = try? await provider.loadItem(forTypeIdentifier: typeIdentifier), !finalized {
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
            UTType.url.identifier, UTType.fileURL.identifier, UTType.plainText.identifier,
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

    /// The temporary URL expires as soon as this callback returns. Finish
    /// copying here (not on the awaiting main actor), and resume with our
    /// private basename. `add` discards a copy that raced the deadline.
    private func stageFileRepresentation(from provider: NSItemProvider, typeIdentifier: String) async -> String? {
        let suggestion = provider.suggestedName
        return await withCheckedContinuation { continuation in
            provider.loadFileRepresentation(forTypeIdentifier: typeIdentifier) { url, error in
                guard error == nil, let url, url.isFileURL else {
                    continuation.resume(returning: nil)
                    return
                }
                var name = suggestion ?? url.lastPathComponent
                if (name as NSString).pathExtension.isEmpty, !url.pathExtension.isEmpty {
                    name += "." + url.pathExtension
                }
                let staged = Self.copyFileToSharedContainer(from: url, suggestedName: name)
                continuation.resume(returning: staged)
            }
        }
    }
}
