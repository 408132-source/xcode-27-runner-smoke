import Foundation

/// Deep Rootless action inventory and fail-closed approval contract. This is
/// deliberately transport-neutral: an unavailable backend can never report a
/// successful device mutation. The App does not become root by declaring these
/// actions; a separately reviewed helper must implement the protocol.
enum RootlessAction: String, CaseIterable, Codable, Equatable, Hashable, Identifiable, Sendable {
    case deviceStatus
    case installedPackages
    case processSnapshot
    case launchdSnapshot
    case logs
    case jbFileRead
    case jbFileWrite
    case packageInstall
    case packageRemove
    case launchdLoad
    case launchdUnload
    case processSignal
    case respring
    case reboot

    var id: String { rawValue }
    var isReadOnly: Bool {
        switch self {
        case .deviceStatus, .installedPackages, .processSnapshot, .launchdSnapshot, .logs, .jbFileRead: return true
        default: return false
        }
    }
    var title: String {
        switch self {
        case .deviceStatus: return "Device status"
        case .installedPackages: return "Installed packages"
        case .processSnapshot: return "Process snapshot"
        case .launchdSnapshot: return "launchd snapshot"
        case .logs: return "Device logs"
        case .jbFileRead: return "/var/jb read"
        case .jbFileWrite: return "/var/jb write"
        case .packageInstall: return "Install package"
        case .packageRemove: return "Remove package"
        case .launchdLoad: return "Load launchd service"
        case .launchdUnload: return "Unload launchd service"
        case .processSignal: return "Signal process"
        case .respring: return "Reload SpringBoard"
        case .reboot: return "Reboot device"
        }
    }
}

struct RootlessCapabilitySnapshot: Codable, Equatable, Sendable {
    var transportAvailable = false
    var targetID = ""
    var capabilities: Set<RootlessAction> = []
    var observedAt: Date?
    var revision = ""
    func isFresh(now: Date = Date()) -> Bool {
        guard let observedAt else { return false }
        return now.timeIntervalSince(observedAt) >= 0 && now.timeIntervalSince(observedAt) < RootlessControlPolicy.statusTTL
    }
    func supports(_ action: RootlessAction) -> Bool {
        transportAvailable && !targetID.isEmpty && capabilities.contains(action)
    }
}

enum RootlessControlDenial: String, Codable, Equatable, Sendable {
    case transportUnavailable
    case staleCapability
    case targetMissing
    case capabilityMissing
    case sessionMissing
    case confirmationRequired
    case expired
    case cancelled
    case targetChanged
}

enum RootlessControlDecision: Equatable, Sendable {
    case allowed
    case denied(RootlessControlDenial)
}

struct RootlessActionArguments: Codable, Equatable, Sendable {
    var path: String?
    var packageID: String?
    var serviceLabel: String?
    var processID: Int32?
    var signal: Int32?
    var logLimit: Int?

    func isValid(for action: RootlessAction) -> Bool {
        switch action {
        case .deviceStatus, .installedPackages, .processSnapshot, .launchdSnapshot, .respring, .reboot:
            return path == nil && packageID == nil && serviceLabel == nil && processID == nil && signal == nil && logLimit == nil
        case .logs:
            return path == nil && packageID == nil && serviceLabel == nil && processID == nil && signal == nil && (logLimit ?? 200) > 0 && (logLimit ?? 200) <= 1000
        case .jbFileRead, .jbFileWrite:
            guard let path, path.hasPrefix("/var/jb/"), !path.unicodeScalars.contains(where: { $0.value == 0 }) else { return false }
            let parts = path.split(separator: "/")
            return !parts.contains("..") && packageID == nil && serviceLabel == nil && processID == nil && signal == nil && logLimit == nil
        case .packageInstall:
            return packageID != nil && Self.validPackageID(packageID!) && path == nil && serviceLabel == nil && processID == nil && signal == nil && logLimit == nil
        case .packageRemove:
            return packageID != nil && Self.validPackageID(packageID!) && path == nil && serviceLabel == nil && processID == nil && signal == nil && logLimit == nil
        case .launchdLoad, .launchdUnload:
            return serviceLabel != nil && Self.validLabel(serviceLabel!) && path == nil && packageID == nil && processID == nil && signal == nil && logLimit == nil
        case .processSignal:
            return processID.map { $0 > 1 } == true && signal.map { [Int32(1), 2, 15].contains($0) } == true && path == nil && packageID == nil && serviceLabel == nil && logLimit == nil
        }
    }

    private static func validPackageID(_ value: String) -> Bool {
        value.range(of: "^[A-Za-z0-9][A-Za-z0-9.+_-]{0,127}$", options: .regularExpression) != nil
    }
    private static func validLabel(_ value: String) -> Bool {
        value.range(of: "^[A-Za-z0-9][A-Za-z0-9._-]{0,191}$", options: .regularExpression) != nil
    }
}

struct RootlessActionRequest: Codable, Equatable, Sendable, Identifiable {
    let id: UUID
    let action: RootlessAction
    let targetID: String
    let sessionID: String
    let capabilityRevision: String
    let arguments: RootlessActionArguments
    let createdAt: Date
    let expiresAt: Date

    var isWellFormed: Bool {
        arguments.isValid(for: action) && !targetID.isEmpty && !sessionID.isEmpty &&
        !capabilityRevision.isEmpty && createdAt < expiresAt &&
        expiresAt.timeIntervalSince(createdAt) <= RootlessControlPolicy.requestTTL
    }

    func isValid(now: Date) -> Bool {
        isWellFormed && createdAt <= now && now < expiresAt
    }
}

struct RootlessIPCEnvelope: Codable, Equatable, Sendable {
    static let currentVersion = 1
    static let maximumEncodedBytes = 64 * 1024

    let version: Int
    let request: RootlessActionRequest

    init?(request: RootlessActionRequest) {
        guard request.isWellFormed else { return nil }
        version = Self.currentVersion
        self.request = request
    }

    func encodeCanonical() throws -> Data { try Self.encodeCanonical(self) }

    fileprivate static func encodeCanonical<T: Encodable>(_ message: T) throws -> Data {
        let encoder = JSONEncoder()
        encoder.outputFormatting = [.sortedKeys, .withoutEscapingSlashes]
        let data = try encoder.encode(message)
        guard data.count <= maximumEncodedBytes else { throw RootlessIPCError.messageTooLarge }
        return data
    }

    static func decode(_ data: Data, now: Date = Date()) throws -> RootlessIPCEnvelope {
        guard data.count <= maximumEncodedBytes else { throw RootlessIPCError.messageTooLarge }
        let envelope = try JSONDecoder().decode(Self.self, from: data)
        guard envelope.version == currentVersion else { throw RootlessIPCError.unsupportedVersion }
        // v1 accepts only canonical bytes: Codable alone drops unknown or duplicate keys.
        guard envelope.request.isValid(now: now), try envelope.encodeCanonical() == data else {
            throw RootlessIPCError.invalidRequest
        }
        return envelope
    }
}

enum RootlessIPCError: Error, Equatable {
    case unsupportedVersion
    case invalidRequest
    case invalidReply
    case messageTooLarge
}

struct RootlessHelperStatus: Codable, Equatable, Sendable {
    let protocolVersion: Int
    let helperVersion: String
    let targetID: String
    let capabilityRevision: String
    let available: Bool
    let capabilities: [RootlessAction]
    let observedAt: Date

    func isValid(now: Date = Date()) -> Bool {
        protocolVersion == RootlessIPCEnvelope.currentVersion &&
        !helperVersion.isEmpty && helperVersion.utf8.count <= 64 &&
        !targetID.isEmpty && !capabilityRevision.isEmpty && observedAt <= now &&
        now.timeIntervalSince(observedAt) < RootlessControlPolicy.statusTTL &&
        Set(capabilities).count == capabilities.count &&
        (available ? capabilities == [.deviceStatus] : capabilities.isEmpty)
    }
}

struct RootlessHelperReply: Codable, Equatable, Sendable {
    let protocolVersion: Int
    let requestID: UUID
    let sessionID: String
    let createdAt: Date
    let expiresAt: Date
    let status: RootlessHelperStatus

    func isValid(for request: RootlessActionRequest, now: Date = Date()) -> Bool {
        protocolVersion == RootlessIPCEnvelope.currentVersion && requestID == request.id &&
        request.action == .deviceStatus && request.isValid(now: now) && sessionID == request.sessionID &&
        createdAt == request.createdAt && expiresAt == request.expiresAt &&
        status.isValid(now: now) && status.observedAt >= createdAt &&
        status.targetID == request.targetID && status.capabilityRevision == request.capabilityRevision
    }

    func encodeCanonical() throws -> Data { try RootlessIPCEnvelope.encodeCanonical(self) }

    static func decode(_ data: Data, for request: RootlessActionRequest, currentSession: String?,
                       now: Date = Date()) throws -> Self {
        guard data.count <= RootlessIPCEnvelope.maximumEncodedBytes else { throw RootlessIPCError.messageTooLarge }
        let reply = try JSONDecoder().decode(Self.self, from: data)
        guard currentSession == request.sessionID, reply.isValid(for: request, now: now),
              try reply.encodeCanonical() == data else { throw RootlessIPCError.invalidReply }
        return reply
    }
}

enum RootlessHelperDenial: Equatable, Sendable {
    case unauthenticatedPeer
    case unexpectedPeer
    case targetMismatch
    case staleOrInvalidRequest
    case unsupportedAction
    case capabilityRevisionMismatch
}

enum RootlessHelperDecision: Equatable, Sendable {
    case allowStatusOnly
    case deny(RootlessHelperDenial)
}

/// Pure service-side policy. `verifiedPeerBundleID` must come from a future
/// OS-authenticated transport adapter; a field inside the request is never a
/// substitute. This function itself does not authenticate any process.
enum RootlessHelperPolicy {
    static let expectedClientBundleID = "com.openminis.app"

    static func evaluate(_ envelope: RootlessIPCEnvelope,
                         verifiedPeerBundleID: String?,
                         expectedTargetID: String,
                         currentCapabilityRevision: String,
                         now: Date = Date()) -> RootlessHelperDecision {
        guard let verifiedPeerBundleID, !verifiedPeerBundleID.isEmpty else { return .deny(.unauthenticatedPeer) }
        guard verifiedPeerBundleID == expectedClientBundleID else { return .deny(.unexpectedPeer) }
        guard !expectedTargetID.isEmpty, envelope.request.targetID == expectedTargetID else { return .deny(.targetMismatch) }
        let request = envelope.request
        guard envelope.version == RootlessIPCEnvelope.currentVersion,
              request.isValid(now: now) else { return .deny(.staleOrInvalidRequest) }
        guard request.capabilityRevision == currentCapabilityRevision else { return .deny(.capabilityRevisionMismatch) }
        guard request.action == .deviceStatus else { return .deny(.unsupportedAction) }
        return .allowStatusOnly
    }
}

/// Pure service core for offline simulation. `verifiedPeerBundleID` is supplied
/// by a future authenticated OS transport adapter; this type cannot verify a
/// process and deliberately has no filesystem, process, launchd or package APIs.
enum RootlessHelperCoreOutcome: Equatable, Sendable {
    case noReply
    case denied(RootlessHelperDenial)
    case reply(RootlessHelperReply)
}

struct RootlessHelperCore: Sendable {
    let helperVersion: String
    let targetID: String
    let capabilityRevision: String

    func handle(_ data: Data, verifiedPeerBundleID: String?, now: Date = Date()) -> RootlessHelperCoreOutcome {
        guard let peer = verifiedPeerBundleID, peer == RootlessHelperPolicy.expectedClientBundleID else { return .noReply }
        let envelope: RootlessIPCEnvelope
        do { envelope = try RootlessIPCEnvelope.decode(data, now: now) }
        catch { return .denied(.staleOrInvalidRequest) }
        switch RootlessHelperPolicy.evaluate(envelope, verifiedPeerBundleID: peer,
                                             expectedTargetID: targetID,
                                             currentCapabilityRevision: capabilityRevision, now: now) {
        case .deny(let denial): return .denied(denial)
        case .allowStatusOnly:
            let status = RootlessHelperStatus(protocolVersion: RootlessIPCEnvelope.currentVersion,
                                              helperVersion: helperVersion, targetID: targetID,
                                              capabilityRevision: capabilityRevision, available: true,
                                              capabilities: [.deviceStatus], observedAt: now)
            guard status.isValid(now: now) else { return .denied(.staleOrInvalidRequest) }
            let request = envelope.request
            return .reply(RootlessHelperReply(protocolVersion: RootlessIPCEnvelope.currentVersion,
                                              requestID: request.id, sessionID: request.sessionID,
                                              createdAt: request.createdAt, expiresAt: request.expiresAt, status: status))
        }
    }
}

struct RootlessApproval: Codable, Equatable, Sendable, Identifiable {
    let id: UUID
    let requestID: UUID
    let action: RootlessAction
    let targetID: String
    let sessionID: String
    let capabilityRevision: String
    let arguments: RootlessActionArguments
    let createdAt: Date
    let expiresAt: Date

    init?(request: RootlessActionRequest, confirmed: Bool) {
        guard confirmed, request.isWellFormed else { return nil }
        id = UUID()
        requestID = request.id
        action = request.action
        targetID = request.targetID
        sessionID = request.sessionID
        capabilityRevision = request.capabilityRevision
        arguments = request.arguments
        createdAt = request.createdAt
        expiresAt = request.expiresAt
    }

    func matches(_ request: RootlessActionRequest, now: Date = Date()) -> Bool {
        return requestID == request.id && action == request.action && targetID == request.targetID &&
        sessionID == request.sessionID && capabilityRevision == request.capabilityRevision &&
        arguments == request.arguments && createdAt == request.createdAt &&
        expiresAt == request.expiresAt && request.isValid(now: now)
    }

    func matches(_ request: RootlessActionRequest, snapshot: RootlessCapabilitySnapshot,
                 now: Date = Date()) -> Bool {
        matches(request, now: now) && snapshot.isFresh(now: now) && snapshot.supports(request.action) &&
        snapshot.targetID == targetID && snapshot.revision == capabilityRevision
    }
}

/// Actor isolation consumes the receipt before transport begins. Repeated or
/// concurrent submissions therefore fail closed, including unknown outcomes.
actor RootlessApprovalLedger {
    private var pending: [UUID: RootlessApproval] = [:]
    // Retain IDs, not payloads, for this ledger's lifetime, even after a failed consume.
    private var seen: Set<UUID> = []

    @discardableResult
    func record(_ approval: RootlessApproval) -> Bool {
        guard seen.insert(approval.id).inserted else { return false }
        pending[approval.id] = approval
        return true
    }

    func consume(_ approvalID: UUID, for request: RootlessActionRequest,
                 snapshot: RootlessCapabilitySnapshot, currentSession: String?, now: Date = Date()) -> Bool {
        guard let approval = pending.removeValue(forKey: approvalID) else { return false }
        return approval.sessionID == currentSession && approval.matches(request, snapshot: snapshot, now: now)
    }

    func cancel(_ approvalID: UUID) {
        seen.insert(approvalID) // Cancellation may arrive before record.
        pending.removeValue(forKey: approvalID)
    }
}

enum RootlessTransportDenial: String, Codable, Equatable, Sendable {
    case unauthenticatedPeer
    case unexpectedPeer
    case staleOrInvalidRequest
    case unsupportedAction
    case capabilityRevisionMismatch
}

enum RootlessTransportResult: Equatable, Sendable {
    case unavailable
    case unknown
    case denied(RootlessTransportDenial)
    case status(RootlessHelperStatus)
}

protocol RootlessTransport: Sendable {
    var snapshot: RootlessCapabilitySnapshot { get async }
    func probeStatus() async -> RootlessTransportResult
}

struct UnavailableRootlessTransport: RootlessTransport {
    var snapshot: RootlessCapabilitySnapshot { get async { RootlessCapabilitySnapshot() } }
    func probeStatus() async -> RootlessTransportResult { .unavailable }
}

enum RootlessControlPolicy {
    static let statusText = "No verified Rootless transport; actions are unavailable"
    static let requestTTL: TimeInterval = 120
    static let statusTTL: TimeInterval = 60

    static func evaluate(
        action: RootlessAction,
        snapshot: RootlessCapabilitySnapshot,
        deviceCapabilityEnabled: Bool,
        projectIdentityPresent: Bool,
        sessionID: String?,
        explicitConfirmation: Bool,
        now: Date = Date()
    ) -> RootlessControlDecision {
        guard deviceCapabilityEnabled else { return .denied(.transportUnavailable) }
        guard projectIdentityPresent else { return .denied(.targetMissing) }
        guard let sessionID, !sessionID.isEmpty else { return .denied(.sessionMissing) }
        guard snapshot.transportAvailable else { return .denied(.transportUnavailable) }
        guard snapshot.isFresh(now: now) else { return .denied(.staleCapability) }
        guard snapshot.supports(action) else { return .denied(.capabilityMissing) }
        guard explicitConfirmation else { return .denied(.confirmationRequired) }
        return .allowed
    }

    static func request(
        action: RootlessAction,
        snapshot: RootlessCapabilitySnapshot,
        sessionID: String,
        arguments: RootlessActionArguments,
        now: Date = Date()
    ) -> RootlessActionRequest? {
        guard snapshot.supports(action), snapshot.isFresh(now: now), !sessionID.isEmpty,
              !snapshot.revision.isEmpty, arguments.isValid(for: action) else { return nil }
        return RootlessActionRequest(id: UUID(), action: action, targetID: snapshot.targetID,
                                     sessionID: sessionID, capabilityRevision: snapshot.revision,
                                     arguments: arguments, createdAt: now,
                                     expiresAt: now.addingTimeInterval(requestTTL))
    }
}
