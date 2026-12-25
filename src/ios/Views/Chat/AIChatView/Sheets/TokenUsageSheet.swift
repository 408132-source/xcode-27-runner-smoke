//
//  TokenUsageSheet.swift
//  Minis - chat page (AIChatView)
//
//  Token usage of this session (input / output / cache) and its StatRow.
//
//  Map of the AIChatView files: AIChatView/AIChatView.swift.
//

import AVFoundation
import AVKit
import Combine
import PhotosUI
import QuickLook
import QuickLook
import SwiftUI
import UIKit
import UniformTypeIdentifiers
import WebKit

// MARK: - Token Usage Sheet

struct TokenUsageSheet: View {
    @ObservedObject var vm: AIChatViewModel
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        NavigationStack {
            List {
                let s = vm.sessionTokenStats

                Section("Context") {
                    StatRow(label: "Context Used", value: formatted(s.context), icon: "text.alignleft")
                    if let window = vm.currentModelContextWindow {
                        StatRow(label: "Context Window", value: formatted(window), icon: "arrow.left.and.right")
                    }
                    if let maxOut = vm.currentModelMaxOutputTokens {
                        StatRow(label: "Max Output", value: formatted(maxOut), icon: "arrow.up.to.line")
                    }
                }

                if let thinkingInfo = vm.currentModelThinkingInfo {
                    Section("Thinking") {
                        StatRow(label: "Thinking", value: thinkingInfo.enabled ? "On" : "Off", icon: "lightbulb", customIcon: Image("ThinkingIcon"))
                        if thinkingInfo.enabled {
                            StatRow(label: "Level", value: thinkingInfo.level, icon: "slider.horizontal.3")
                        }
                        StatRow(label: "Supported", value: thinkingInfo.supported ? "Yes" : "No", icon: "checkmark.circle")
                    }
                }

                Section("Tokens (Session Total)") {
                    let inputTotal = s.input + s.cacheRead + s.cacheWrite
                    StatRow(label: "Input (incl. cache)", value: formatted(inputTotal), icon: "arrow.down.circle")
                    StatRow(label: "Output", value: formatted(s.output), icon: "arrow.up.circle")
                }

                Section("Cache (Session Total)") {
                    StatRow(label: "Cache Read", value: formatted(s.cacheRead), icon: "arrow.triangle.2.circlepath")
                    StatRow(label: "Cache Write", value: formatted(s.cacheWrite), icon: "square.and.arrow.down")
                    // [T-ios-token-usage-cache-hit-rate] Cache hit rate = cache read
                    // over total input (incl. cache) — the same denominator as the
                    // "Input (incl. cache)" row above (input + cacheRead + cacheWrite).
                    // Shows how much of this session's input was served from cache.
                    let totalInput = s.input + s.cacheRead + s.cacheWrite
                    if totalInput > 0 && s.cacheRead > 0 {
                        let hitRate = Double(s.cacheRead) / Double(totalInput) * 100
                        StatRow(label: "Cache Hit Rate", value: String(format: "%.1f%%", hitRate), icon: "percent")
                    }
                }

                Section("Speed") {
                    let speed = vm.sessionOutputTokensPerSecond
                    StatRow(label: "Output Speed", value: speed > 0 ? String(format: "%.1f tok/s", speed) : "—", icon: "speedometer")
                }

                Section("Agent Loop") {
                    StatRow(label: "Total Loops", value: "\(s.loopCount)", icon: "repeat")
                }
            }
            .navigationTitle("Session Token Usage")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .topBarTrailing) {
                    Button("Done") { dismiss() }
                }
            }
        }
    }

    private func formatted(_ n: Int) -> String {
        if n >= 1_000_000 { return String(format: "%.1fM", Double(n) / 1_000_000) }
        if n >= 1_000 { return String(format: "%.1fK", Double(n) / 1_000) }
        return "\(n)"
    }
}

/// Compact live context/token/AOJIT summary attached to the existing composer.
/// Runtime reports are sampled off the main actor and only while this chat is
/// visible; no Shell command is started and no AOJIT setting is changed.
struct LiveRunDashboard: View {
    @ObservedObject var vm: AIChatViewModel
    @Binding var showTokenUsage: Bool
    @State private var aojitReport: String?
    @State private var showAccess = false

    private var runtimeStatus: AOJITRuntimeStatus? {
        aojitReport.map(AOJITRuntimeStatus.init(report:))
    }

    var body: some View {
        let snapshot = vm.liveRunSnapshot
        HStack(spacing: 5) {
            usageButton(snapshot)
            if vm.helperConfig == nil && vm.remoteDeviceId == nil {
                Button { showAccess = true } label: {
                    Image(systemName: vm.sessionPermissionProfile.mode == .inherit ? "person.crop.circle" : "lock.shield.fill")
                        .font(.title3).frame(width: 44, height: 44)
                }
                .buttonStyle(.plain).accessibilityLabel("当前对话人格与权限")
            }
        }
        .sheet(isPresented: $showAccess) {
            NavigationStack { ChatAccessEditor(vm: vm) }
        }
        .sheet(item: Binding(get: { vm.pendingActionReview }, set: { value in
            if value == nil, let pending = vm.pendingActionReview { vm.resolveActionReview(pending.id, .cancel) }
        })) { review in
            ChatActionReviewSheet(vm: vm, review: review)
        }
    }

    private func usageButton(_ snapshot: LiveRunSnapshot) -> some View {
        Button { showTokenUsage = true } label: {
            VStack(alignment: .leading, spacing: 3) {
                HStack(spacing: 6) {
                    Circle().fill(phaseColor(snapshot.phase)).frame(width: 6, height: 6)
                    Text(snapshot.phase.label).font(.caption.weight(.semibold))
                    if vm.isProcessing, let started = vm.liveRunStartedAt {
                        Text(started, style: .timer).font(.caption.monospacedDigit()).fixedSize()
                        if vm.liveTools.total > 0 {
                            Text(vm.liveTools.summary).font(.caption2.monospacedDigit())
                        }
                    } else if let model = snapshot.modelName {
                        Text(model).font(.caption2).foregroundStyle(.secondary)
                            .lineLimit(1).truncationMode(.middle).frame(maxWidth: 130, alignment: .leading)
                    }
                    Spacer(minLength: 4)
                    Text(snapshot.speedSummary).font(.caption2.monospacedDigit()).foregroundStyle(.secondary)
                }
                .lineLimit(1).minimumScaleFactor(0.75)
                HStack(spacing: 6) {
                    if let usage = snapshot.context {
                        ProgressView(value: min(1, max(0, usage.fraction)))
                            .progressViewStyle(.linear).frame(maxWidth: 58)
                            .tint(usage.tier == .critical ? Color.red : usage.tier == .warning ? Color.orange : Color.accentColor)
                    }
                    Text("Context \(snapshot.contextSummary)")
                    Spacer(minLength: 4)
                    Text(snapshot.tokenSummary)
                }
                .font(.caption2.monospacedDigit())
                .lineLimit(1).minimumScaleFactor(0.7)
                HStack(spacing: 4) {
                    Image(systemName: "cpu").accessibilityHidden(true)
                    Text("AOJIT · \(runtimeModeText)")
                    Spacer(minLength: 3)
                    Text(runtimeTelemetryText).lineLimit(1).minimumScaleFactor(0.65)
                }
                .font(.caption2)
                Text("Shell counters since boot · sampled blocks, not speedup")
                    .font(.system(size: 9)).foregroundStyle(.tertiary)
                    .lineLimit(1).minimumScaleFactor(0.7)
            }
            .foregroundStyle(.primary)
            .padding(.horizontal, 10)
            .padding(.vertical, 6)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(.ultraThinMaterial, in: RoundedRectangle(cornerRadius: 12))
            .contentShape(RoundedRectangle(cornerRadius: 12))
        }
        .buttonStyle(.plain)
        .accessibilityElement(children: .combine)
        .accessibilityLabel("\(snapshot.phase.label), context \(snapshot.contextSummary), \(snapshot.tokenSummary), AOJIT \(runtimeModeText), \(runtimeTelemetryText)")
        .task(id: vm.isProcessing) {
            while !Task.isCancelled {
                var report: String?
                if ISHKernel.shared.isBooted {
                    report = await Task.detached(priority: .utility) { ISHKernel.aojitStatusReport() }.value
                }
                guard !Task.isCancelled else { return }
                let trimmed = report?.trimmingCharacters(in: .whitespacesAndNewlines)
                let next = (trimmed?.isEmpty == false) ? trimmed : nil
                if aojitReport != next { aojitReport = next }
                try? await Task.sleep(for: .seconds(vm.isProcessing ? 5 : 30))
            }
        }
    }

    private var runtimeModeText: String {
        guard let status = runtimeStatus else { return "Shell not running / not connected" }
        switch status.mode {
        case .jit:
            return "JIT runtime · AOT \(aotSetting(status.aotEnabled))"
        case .aotOnly:
            switch status.aotEnabled {
            case true: return "AOT-only · images enabled"
            case false: return "AOT-only · images disabled"
            case nil: return "AOT-only · AOT unknown"
            }
        case .off: return "Runtime off"
        case .unknown: return "Unknown"
        }
    }

    private var runtimeTelemetryText: String {
        guard let status = runtimeStatus,
              let blocks = status.translatedOrLookedUpBlocks,
              let installs = status.aotInstalls, blocks > 0 else { return "No sample yet" }
        let moved = status.movedAOTInstalls.map(TokenCountFormatter.short) ?? "—"
        return "AOT \(TokenCountFormatter.short(installs)) · blocks \(TokenCountFormatter.short(blocks)) · moved \(moved)"
    }

    private func aotSetting(_ enabled: Bool?) -> String {
        switch enabled {
        case true: return "enabled"
        case false: return "disabled"
        case nil: return "unknown"
        }
    }

    private func phaseColor(_ phase: LiveRunPhase) -> Color {
        switch phase {
        case .idle: return .secondary
        case .running: return .blue
        case .toolRunning: return .orange
        case .compacting: return .purple
        case .failed: return .red
        }
    }
}

private struct StatRow: View {
    let label: LocalizedStringKey
    let value: String
    let icon: String
    var customIcon: Image?

    var body: some View {
        HStack {
            if let customIcon {
                Label {
                    Text(label)
                } icon: {
                    customIcon
                        .resizable()
                        .frame(width: 14, height: 14)
                }
            } else {
                Label(label, systemImage: icon)
            }
            Spacer()
            Text(value)
                .foregroundStyle(.secondary)
                .monospacedDigit()
        }
    }
}
