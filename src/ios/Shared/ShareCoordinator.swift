import Foundation
import Combine

private let shareLog = AppLogger(category: "Share")

/// Singleton that bridges the Share Extension's pending content into the main app.
@MainActor
final class ShareCoordinator: ObservableObject {
    static let shared = ShareCoordinator()

    /// How long a buffered share remains consumable (seconds).
    /// Must be long enough for the launch session (new or last) to finish loading.
    /// [T-share-buffer-merge] Raised 30 → 300: consumption happens on
    /// AIChatView.onAppear, so the old 30s window silently dropped the share
    /// whenever the user lingered on the session list (or a slow cold start)
    /// before entering a chat. 300s matches checkForPendingShare's staleness
    /// cutoff — within that window the user's intent to inject clearly stands.
    private static let bufferTTL: TimeInterval = 300

    /// Set to true when a `minis://share` URL is received.
    @Published var hasPendingShare = false {
        didSet {
            shareLog.info("[Share] hasPendingShare changed: \(oldValue) → \(self.hasPendingShare)")
        }
    }

    /// True from the moment a raise is accepted until the flag is actually
    /// flipped 350ms later.
    ///
    /// [T-share-double-raise] `hasPendingShare` alone cannot coalesce
    /// concurrent raises: it stays false for the whole sleep, so a second call
    /// inside that window passed the guard and scheduled a SECOND flip. The URL
    /// genuinely arrives twice on every share — MinisApp.onOpenURL and
    /// AppDelegate's scene openURLContexts both route it to DeepLinkRouter —
    /// so this is the normal path, not an edge case.
    private var raiseInFlight = false

    /// Single funnel for raising `hasPendingShare`. Before flipping the
    /// flag we ask every fullScreenCover host to dismiss, then wait one
    /// dismiss-animation duration so SwiftUI has actually torn the prior
    /// cover down. Otherwise the share UI tries to surface while a stale
    /// gallery / WebApp / camera cover is still on top and the user sees
    /// nothing happen.
    @MainActor
    func raisePendingShare() {
        guard !hasPendingShare, !raiseInFlight else {
            shareLog.info("[Share] raisePendingShare: already pending (flag=\(self.hasPendingShare) inFlight=\(self.raiseInFlight)) — coalescing")
            return
        }
        raiseInFlight = true
        shareLog.info("[Share] raisePendingShare: dismissing immersive covers, then setting flag")
        NotificationCenter.default.post(name: .dismissAllImmersivePresentations, object: nil)
        Task { @MainActor in
            try? await Task.sleep(nanoseconds: 350_000_000)
            self.raiseInFlight = false
            self.hasPendingShare = true
        }
    }

    // MARK: - In-memory buffer (replaces pendingInjection)

    struct PendingShareBuffer {
        let share: PendingShare
        let bufferedAt: Date
        var targetSessionId: String?
        var failed = false
        var delivery: SharedContainerStore.Delivery?
    }

    private var queuedIDs: Set<UUID> {
        var ids = Set(waiting.compactMap { $0.delivery?.id })
        if let id = active?.buffer.delivery?.id { ids.insert(id) }
        return ids
    }

    // MARK: - Launch check

    func checkForPendingShare() {
        guard let inbox = SharedContainerStore.inbox() else { return }
        let known = queuedIDs
        if inbox.pending != nil || inbox.deliveries.contains(where: { !known.contains($0.id) }) {
            raisePendingShare()
        }
    }

    /// Commit the intended target before publishing. On restart, recover each
    /// outstanding delivery with its original target, identity and deadline.
    /// Return only a newly queued route, never a duplicate URL's suggestion.
    func stagePendingShares(for target: String) -> String? {
        clearBufferIfStale()
        guard let inbox = SharedContainerStore.inbox(routingTo: target) else { return nil }
        var known = queuedIDs
        var added: [PendingShareBuffer] = []
        for record in inbox.deliveries where known.insert(record.id).inserted {
            added.append(PendingShareBuffer(share: record.share, bufferedAt: record.share.timestamp,
                                            targetSessionId: record.target, delivery: record))
        }
        guard let route = added.last?.targetSessionId else { return nil }
        waiting.append(contentsOf: added)
        bufferVersion += 1
        return route
    }

    /// Only unclaimed, healthy deliveries for the same destination may merge.
    /// A broken file must not hold up a later share or follow a change of chat.
    private var waiting: [PendingShareBuffer] = []
    var pendingShareBuffer: PendingShareBuffer? { waiting.first ?? active?.buffer }
    @Published private(set) var bufferVersion = 0

    struct Claim {
        fileprivate let id = UUID()
        fileprivate let buffer: PendingShareBuffer
        var share: PendingShare { buffer.share }
    }
    private var active: Claim?

    func storeBuffer(_ pending: PendingShare?, target: () -> String? = { nil }) {
        guard let pending, !pending.items.isEmpty else { return }
        clearBufferIfStale()
        let destination = target() ?? pendingShareBuffer?.targetSessionId
        // Duplicate notifications can include a file already owned by another
        // batch. Never queue two references to the same staged file.
        let owned = (waiting + [active?.buffer].compactMap { $0 }).flatMap { $0.share.items }
        let items = pending.items.filter { $0.kind != .attachment || !owned.contains($0) }
        guard !items.isEmpty else { return }
        let index = waiting.firstIndex { $0.delivery == nil && !$0.failed && $0.targetSessionId == destination }
        if let index {
            let existing = waiting[index]
            let merged = ShareItemRules.merge(existing: existing.share.items, new: items)
            let share = PendingShare(items: merged, timestamp: pending.timestamp)
            waiting[index] = PendingShareBuffer(share: share, bufferedAt: Date(),
                                                targetSessionId: existing.targetSessionId)
        } else {
            let share = PendingShare(items: items, timestamp: pending.timestamp)
            waiting.insert(PendingShareBuffer(share: share, bufferedAt: Date(), targetSessionId: destination), at: 0)
        }
        bufferVersion += 1
    }

    func setBufferTarget(_ sessionId: String) {
        guard !waiting.isEmpty, waiting[0].targetSessionId == nil else { return }
        waiting[0].targetSessionId = sessionId
    }

    func bufferTargets(_ sessionId: String?, draftId: String?) -> Bool {
        if waiting.dropFirst().contains(where: { $0.matches(sessionId, draftId) }) { return true }
        guard let target = pendingShareBuffer?.targetSessionId else { return true }
        return target == sessionId || target == draftId
    }

    func beginBufferConsumption(sessionId: String?, draftId: String?) -> Claim? {
        guard active == nil else { return nil }
        clearBufferIfStale()
        guard let index = waiting.firstIndex(where: { $0.matches(sessionId, draftId) }) else { return nil }
        let claim = Claim(buffer: waiting.remove(at: index))
        active = claim
        return claim
    }

    /// Acknowledgements are unique per attempt, including retries of the same
    /// record. A delayed finish cannot clear a successor or its files.
    @discardableResult
    func finishBufferConsumption(_ claim: Claim, succeeded: Bool) -> Bool {
        guard active?.id == claim.id else { return false }
        defer { active = nil }
        if succeeded {
            if let delivery = claim.buffer.delivery {
                if SharedContainerStore.acknowledge(delivery) { return true }
            } else {
                SharedContainerStore.removeSharedFiles(for: claim.share.items)
                return true
            }
        }
        var retry = claim.buffer
        retry.failed = true
        waiting.append(retry)
        return false
    }

    /// Bound each injection pass to one attempt per matching delivery.
    func pendingCount(sessionId: String?, draftId: String?) -> Int {
        clearBufferIfStale()
        return waiting.filter { $0.matches(sessionId, draftId) }.count
    }

    func retryBufferedShareIfNeeded() {
        clearBufferIfStale()
        if active == nil, !waiting.isEmpty { bufferVersion += 1 }
    }

    func consumeBuffer() -> PendingShare? {
        clearBufferIfStale()
        guard active == nil, let first = waiting.first, first.delivery == nil else { return nil }
        return waiting.removeFirst().share
    }

    func clearBufferIfStale() {
        let now = Date()
        let expired = waiting.filter { now.timeIntervalSince($0.bufferedAt) >= Self.bufferTTL }
        guard !expired.isEmpty else { return }
        waiting.removeAll { now.timeIntervalSince($0.bufferedAt) >= Self.bufferTTL }
        if expired.contains(where: { $0.delivery != nil }) {
            _ = SharedContainerStore.inbox() // journal prunes and cleans under lock
        }
        SharedContainerStore.removeSharedFiles(for: expired.filter { $0.delivery == nil }.flatMap { $0.share.items })
        #if os(iOS)
        ShareFeedbackToast.show(AppLocalized("Shared content expired. Please share again."))
        #else
        MinisToast.show(AppLocalized("Shared content expired. Please share again."), systemImage: "exclamationmark.triangle.fill")
        #endif
    }
}

private extension ShareCoordinator.PendingShareBuffer {
    func matches(_ sessionId: String?, _ draftId: String?) -> Bool {
        targetSessionId == nil || targetSessionId == sessionId || targetSessionId == draftId
    }
}
