//
//  ContentView+PendingShare.swift
//  Minis - home screen (session list, navigation, settings entry)
//
//  ContentView, share extension: picks up a share handed over by the share
//  extension (via ShareCoordinator) and opens a chat to receive it.
//
//  Map of the ContentView files: ContentView/ContentView.swift.
//

import SwiftUI

private let shareLog = AppLogger(category: "Share")

extension ContentView {
    // MARK: - Share Extension Handling

    func processPendingShare() {
        shareLog.info("[Share] processPendingShare called")

        let foreground = foregroundShareTarget
        shareCoordinator.hasPendingShare = false
        guard let target = shareCoordinator.stagePendingShares(for: foreground ?? Self.makeNewSessionId()) else {
            shareLog.info("[Share] No new delivery (duplicate raise or unavailable inbox)")
            return
        }
        QuickActionWorkflow.shared.resetIfStale(olderThan: 10, reason: "incoming share takeover")
        // A relaunch may already have restored a different launch-screen
        // session. Reopen only the journaled destination, including its exact
        // synthetic draft id; do not mint a replacement draft for a retry.
        if target != foreground {
            var tx = Transaction()
            tx.disablesAnimations = true
            withTransaction(tx) { openSession(target) }
        }
    }

    /// [FIX-261025-04] The chat on screen that an incoming share goes into,
    /// as the id its AIChatView answers to (ShareCoordinator.bufferTargets);
    /// nil when no chat is on screen, and a new session receives it.
    ///
    /// The share routing only asked the navigation stack - one column - so in
    /// two columns (iPad, iPhone Duo's inner screen), where the open chat is
    /// the detail column's `selectedSessionId` and the stack is always empty,
    /// every share opened a new session instead of landing in the chat the
    /// user had open. Read-only remote routes must not alias a writable local
    /// conversation with the same id. With no writable target use a new draft.
    var foregroundShareTarget: String? {
        let onScreen: String? = isWideLayout
            ? selectedSessionId
            : (navigationPath.isEmpty ? nil : currentStackSessionId)
        guard let id = onScreen, !id.isEmpty, !id.hasPrefix("remote:") else { return nil }
        if Self.isNewSessionId(id), activeDraftId == id, let real = newSessionRealId {
            return real
        }
        return id
    }
}
