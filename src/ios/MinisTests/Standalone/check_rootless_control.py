"""Compile the production RootlessControlPolicy block and run pure gate tests."""
from pathlib import Path
import subprocess, tempfile, argparse

p=argparse.ArgumentParser(); p.add_argument('--minis-linux',action='store_true'); linux=p.parse_args().minis_linux
root=Path('/opt/minis-swift-linux/6.0.3-focal/rootfs')
ios=Path(__file__).resolve().parents[2]
block=(ios/'RootlessControl.swift').read_text()
harness=r'''
import Foundation
@main
struct RootlessPolicyTests {
    static func check(_ v: Bool, _ name: String) { precondition(v, name) }
    static func main() async {
        var n = 0
        func check(_ v: Bool, _ name: String) { precondition(v, name); n += 1 }
        let now = Date(timeIntervalSince1970: 1_000_000)
let live = RootlessCapabilitySnapshot(transportAvailable: true, targetID: "device-A",
    capabilities: Set(RootlessAction.allCases), observedAt: now, revision: "r1")
let readOnly = RootlessCapabilitySnapshot(transportAvailable: true, targetID: "device-A",
    capabilities: [.deviceStatus, .logs], observedAt: now, revision: "r1")
check(RootlessAction.allCases.count == 14, "inventory")
check(RootlessAction.deviceStatus.isReadOnly && !RootlessAction.reboot.isReadOnly, "risk")
check(RootlessControlPolicy.evaluate(action: .deviceStatus, snapshot: live, deviceCapabilityEnabled: false,
    projectIdentityPresent: true, sessionID: "s", explicitConfirmation: true, now: now) == .denied(.transportUnavailable), "global off")
check(RootlessControlPolicy.evaluate(action: .deviceStatus, snapshot: live, deviceCapabilityEnabled: true,
    projectIdentityPresent: false, sessionID: "s", explicitConfirmation: true, now: now) == .denied(.targetMissing), "project")
check(RootlessControlPolicy.evaluate(action: .deviceStatus, snapshot: live, deviceCapabilityEnabled: true,
    projectIdentityPresent: true, sessionID: nil, explicitConfirmation: true, now: now) == .denied(.sessionMissing), "session")
check(RootlessControlPolicy.evaluate(action: .deviceStatus, snapshot: live, deviceCapabilityEnabled: true,
    projectIdentityPresent: true, sessionID: "s", explicitConfirmation: false, now: now) == .denied(.confirmationRequired), "confirm")
check(RootlessControlPolicy.evaluate(action: .deviceStatus, snapshot: live, deviceCapabilityEnabled: true,
    projectIdentityPresent: true, sessionID: "s", explicitConfirmation: true, now: now) == .allowed, "read allow")
check(RootlessControlPolicy.evaluate(action: .reboot, snapshot: readOnly, deviceCapabilityEnabled: true,
    projectIdentityPresent: true, sessionID: "s", explicitConfirmation: true, now: now) == .denied(.capabilityMissing), "allowlist")
let stale = RootlessCapabilitySnapshot(transportAvailable: true, targetID: "device-A",
    capabilities: [.reboot], observedAt: now.addingTimeInterval(-61), revision: "r0")
check(RootlessControlPolicy.evaluate(action: .reboot, snapshot: stale, deviceCapabilityEnabled: true,
    projectIdentityPresent: true, sessionID: "s", explicitConfirmation: true, now: now) == .denied(.staleCapability), "stale")
let req = RootlessControlPolicy.request(action: .reboot, snapshot: live, sessionID: "s", arguments: RootlessActionArguments(), now: now)!
let approval = RootlessApproval(request: req, confirmed: true)!
check(approval.matches(req, now: now.addingTimeInterval(1)), "approval matches request")
let changedTarget = RootlessActionRequest(id: req.id, action: req.action, targetID: "device-B",
    sessionID: req.sessionID, capabilityRevision: req.capabilityRevision, arguments: req.arguments, createdAt: now, expiresAt: req.expiresAt)
let changedAction = RootlessActionRequest(id: req.id, action: .respring, targetID: req.targetID,
    sessionID: req.sessionID, capabilityRevision: req.capabilityRevision, arguments: req.arguments, createdAt: now, expiresAt: req.expiresAt)
let changedArgs = RootlessActionRequest(id: req.id, action: req.action, targetID: req.targetID,
    sessionID: req.sessionID, capabilityRevision: req.capabilityRevision,
    arguments: RootlessActionArguments(path: "/var/jb/other"), createdAt: now, expiresAt: req.expiresAt)
let changedRevision = RootlessActionRequest(id: req.id, action: req.action, targetID: req.targetID,
    sessionID: req.sessionID, capabilityRevision: "r2", arguments: req.arguments, createdAt: now, expiresAt: req.expiresAt)
check(!approval.matches(changedTarget, now: now), "target bound")
check(!approval.matches(changedAction, now: now), "action bound")
check(!approval.matches(changedArgs, now: now), "arguments bound")
check(!approval.matches(changedRevision, now: now), "capability revision bound")
check(approval.matches(req, snapshot: live, now: now), "current snapshot matches")
let changedSnapshot = RootlessCapabilitySnapshot(transportAvailable: true, targetID: "device-A",
    capabilities: Set(RootlessAction.allCases), observedAt: now, revision: "r2")
check(!approval.matches(req, snapshot: changedSnapshot, now: now), "changed snapshot rejected")
check(!approval.matches(req, now: now.addingTimeInterval(121)), "approval expiry")
check(RootlessApproval(request: req, confirmed: false) == nil, "unconfirmed")
check(RootlessActionArguments(packageID: "bad;command").isValid(for: .packageRemove) == false, "package injection rejected")
check(RootlessActionArguments(path: "/var/jb/../etc/passwd").isValid(for: .jbFileRead) == false, "path traversal rejected")
check(RootlessActionArguments(serviceLabel: "com.apple.test;reboot").isValid(for: .launchdUnload) == false, "service injection rejected")
check(RootlessActionArguments(processID: 1, signal: 9).isValid(for: .processSignal) == false, "protected pid and signal rejected")
check(RootlessActionArguments(logLimit: 1001).isValid(for: .logs) == false, "log bound")
let nulPath = "/var/jb/file" + String(UnicodeScalar(0)!) + "suffix"
check(RootlessActionArguments(path: nulPath).isValid(for: .jbFileRead) == false, "NUL path rejected")
let envelope = RootlessIPCEnvelope(request: req)!
let wire = try! envelope.encodeCanonical()
check(try! RootlessIPCEnvelope.decode(wire, now: now).request == req, "IPC round trip")
var badVersion = try! JSONSerialization.jsonObject(with: wire) as! [String: Any]
badVersion["version"] = 99
let badWire = try! JSONSerialization.data(withJSONObject: badVersion)
var versionRejected = false
do { _ = try RootlessIPCEnvelope.decode(badWire, now: now) } catch { versionRejected = error as? RootlessIPCError == .unsupportedVersion }
check(versionRejected, "IPC version rejection")
let oversized = Data(repeating: 0x20, count: RootlessIPCEnvelope.maximumEncodedBytes + 1)
var sizeRejected = false
do { _ = try RootlessIPCEnvelope.decode(oversized, now: now) } catch { sizeRejected = error as? RootlessIPCError == .messageTooLarge }
check(sizeRejected, "IPC size rejection")
let expired = RootlessActionRequest(id: req.id, action: req.action, targetID: req.targetID, sessionID: req.sessionID,
    capabilityRevision: req.capabilityRevision, arguments: req.arguments,
    createdAt: now.addingTimeInterval(-90), expiresAt: now.addingTimeInterval(-1))
let expiredWire = try! RootlessIPCEnvelope(request: expired)!.encodeCanonical()
var expiryRejected = false
do { _ = try RootlessIPCEnvelope.decode(expiredWire, now: now) } catch { expiryRejected = error as? RootlessIPCError == .invalidRequest }
check(expiryRejected, "expired envelope rejected")
let longLifetime = RootlessActionRequest(id: req.id, action: req.action, targetID: req.targetID, sessionID: req.sessionID,
    capabilityRevision: req.capabilityRevision, arguments: req.arguments,
    createdAt: now, expiresAt: now.addingTimeInterval(121))
check(RootlessIPCEnvelope(request: longLifetime) == nil, "long TTL envelope rejected")
let statusRequest = RootlessControlPolicy.request(action: .deviceStatus, snapshot: live, sessionID: "s", arguments: RootlessActionArguments(), now: now)!
let helperEnvelope = RootlessIPCEnvelope(request: statusRequest)!
check(RootlessHelperPolicy.evaluate(helperEnvelope, verifiedPeerBundleID: "com.openminis.app",
    expectedTargetID: "device-A", currentCapabilityRevision: "r1", now: now) == .allowStatusOnly, "helper status-only permit")
check(RootlessHelperPolicy.evaluate(helperEnvelope, verifiedPeerBundleID: nil,
    expectedTargetID: "device-A", currentCapabilityRevision: "r1", now: now) == .deny(.unauthenticatedPeer), "helper requires authenticated peer")
check(RootlessHelperPolicy.evaluate(helperEnvelope, verifiedPeerBundleID: "com.openminis.app.ShareExtension",
    expectedTargetID: "device-A", currentCapabilityRevision: "r1", now: now) == .deny(.unexpectedPeer), "helper rejects extension")
check(RootlessHelperPolicy.evaluate(helperEnvelope, verifiedPeerBundleID: "com.openminis.app",
    expectedTargetID: "other-device", currentCapabilityRevision: "r1", now: now) == .deny(.targetMismatch), "helper rejects wrong target")
check(RootlessHelperPolicy.evaluate(helperEnvelope, verifiedPeerBundleID: "com.openminis.app",
    expectedTargetID: "device-A", currentCapabilityRevision: "r2", now: now) == .deny(.capabilityRevisionMismatch), "helper revision mismatch")
let rebootRequest = RootlessControlPolicy.request(action: .reboot, snapshot: live, sessionID: "s", arguments: RootlessActionArguments(), now: now)!
let rebootEnvelope = RootlessIPCEnvelope(request: rebootRequest)!
check(RootlessHelperPolicy.evaluate(rebootEnvelope, verifiedPeerBundleID: "com.openminis.app",
    expectedTargetID: "device-A", currentCapabilityRevision: "r1", now: now) == .deny(.unsupportedAction), "helper rejects privileged action")
let core = RootlessHelperCore(helperVersion: "fixture-1", targetID: "device-A", capabilityRevision: "r1")
let peer = "com.openminis.app" // Fixture only, not OS authentication.
let coreWire = try! helperEnvelope.encodeCanonical()
func reply(at time: Date) -> RootlessHelperReply {
    guard case .reply(let result) = core.handle(coreWire, verifiedPeerBundleID: peer, now: time) else {
        preconditionFailure("expected status reply")
    }
    return result
}
func receive(_ bytes: Data, at time: Date, session: String? = "s") -> RootlessHelperReply? {
    try? RootlessHelperReply.decode(bytes, for: statusRequest, currentSession: session, now: time)
}
// Mutate the bytes directly: a JSON dictionary would collapse duplicate keys.
func replacing(_ data: Data, _ key: String, _ replacement: String) -> Data {
    let text = String(decoding: data, as: UTF8.self)
    precondition(text.contains(key), key)
    return Data(text.replacingOccurrences(of: key, with: replacement).utf8)
}
let coreReply = reply(at: now)
let replyWire = try! coreReply.encodeCanonical()
check(coreReply.isValid(for: statusRequest, now: now), "helper core typed reply")
check(receive(replyWire, at: now.addingTimeInterval(59)) == coreReply, "v1 status wire round trip")
check(receive(replyWire, at: now.addingTimeInterval(60)) == nil, "stale at 60s")
check(receive(replyWire, at: now, session: nil) == nil, "closed session")
check(receive(replyWire, at: now, session: "other") == nil, "switched session")
let lateWire = try! reply(at: now.addingTimeInterval(119)).encodeCanonical()
check(receive(lateWire, at: statusRequest.expiresAt) == nil, "expired request despite fresh reply")
check(receive(lateWire, at: now) == nil, "future observation")
let observed = Int(now.timeIntervalSinceReferenceDate)
let earlier = replacing(replyWire, "\"observedAt\":\(observed)", "\"observedAt\":\(observed - 1)")
check(receive(earlier, at: now) == nil, "fresh observation predates creation")
for (key, replacement) in [
    (#""protocolVersion":1,"requestID""#, #""protocolVersion":2,"requestID""#),
    (#""protocolVersion":1,"targetID""#, #""protocolVersion":2,"targetID""#),
    (statusRequest.id.uuidString, UUID().uuidString), ("device-A", "device-B"), ("r1", "r2"),
    (#""sessionID":"s""#, #""sessionID":"other""#),
    (#""requestID":""#, #""extra":1,"requestID":""#),
    (#""status":{"#, #""status":{"extra":1,"#),
    (#""sessionID":"s""#, #""sessionID":"s","sessionID":"s""#),
    (#""available":true"#, #""available":true,"available":true"#),
    (#"["deviceStatus"]"#, #"["deviceStatus","logs"]"#)
] {
    check(receive(replacing(replyWire, key, replacement), at: now) == nil, "reply rejects \(replacement)")
}
check(receive(oversized, at: now) == nil, "oversized reply")
let malformed = Data("{".utf8)
let forgedPeer = replacing(coreWire, #""version":1"#, #""verifiedPeerBundleID":"com.openminis.app","version":1"#)
for unverified in [nil, "", "other", "com.openminis.app.ShareExtension"] as [String?] {
    for data in [coreWire, forgedPeer, malformed, oversized] {
        check(core.handle(data, verifiedPeerBundleID: unverified, now: now) == .noReply, "silent before parsing")
    }
}
for data in [forgedPeer, malformed, badWire, expiredWire,
             replacing(coreWire, #""version":1"#, #""version":1,"version":1"#),
             replacing(coreWire, #""request":{"#, #""request":{"extra":1,"#),
             replacing(coreWire, #""arguments":{}"#, #""arguments":{},"arguments":{}"#),
             replacing(coreWire, #""arguments":{}"#, #""arguments":{"extra":1}"#),
             replacing(coreWire, #""arguments":{}"#, #""arguments":{"logLimit":1}"#)] {
    check(core.handle(data, verifiedPeerBundleID: peer, now: now) == .denied(.staleOrInvalidRequest), "invalid wire")
}
check(core.handle(coreWire, verifiedPeerBundleID: peer, now: now.addingTimeInterval(-1)) == .denied(.staleOrInvalidRequest), "not yet created")
let otherRevision = RootlessHelperCore(helperVersion: "fixture-1", targetID: "device-A", capabilityRevision: "r2")
check(otherRevision.handle(coreWire, verifiedPeerBundleID: peer, now: now) == .denied(.capabilityRevisionMismatch), "core revision")
for action in RootlessAction.allCases where action != .deviceStatus {
    let args: RootlessActionArguments
    switch action {
    case .logs: args = .init(logLimit: 1)
    case .jbFileRead, .jbFileWrite: args = .init(path: "/var/jb/fixture")
    case .packageInstall, .packageRemove: args = .init(packageID: "fixture")
    case .launchdLoad, .launchdUnload: args = .init(serviceLabel: "fixture")
    case .processSignal: args = .init(processID: 42, signal: 2)
    default: args = .init()
    }
    let other = RootlessControlPolicy.request(action: action, snapshot: live, sessionID: "s", arguments: args, now: now)!
    let data = try! RootlessIPCEnvelope(request: other)!.encodeCanonical()
    check(core.handle(data, verifiedPeerBundleID: peer, now: now) == .denied(.unsupportedAction), "unsupported \(action)")
}
let wrongTargetCore = RootlessHelperCore(helperVersion: "fixture-1", targetID: "other-device", capabilityRevision: "r1")
if case .denied(.targetMismatch) = wrongTargetCore.handle(coreWire, verifiedPeerBundleID: "com.openminis.app", now: now) {
    check(true, "helper core rejects target mismatch")
} else { check(false, "helper core rejects target mismatch") }
let badWireOutcome = core.handle(Data(repeating: 0, count: RootlessIPCEnvelope.maximumEncodedBytes + 1),
                                 verifiedPeerBundleID: "com.openminis.app", now: now)
check(badWireOutcome == .denied(.staleOrInvalidRequest), "helper core bounds wire data")
let helperStatus = RootlessHelperStatus(protocolVersion: 1, helperVersion: "fixture-1", targetID: "device-A",
    capabilityRevision: "r1", available: true, capabilities: [.deviceStatus], observedAt: now)
check(helperStatus.isValid(now: now), "typed status response valid")
let helperClaimsWrite = RootlessHelperStatus(protocolVersion: 1, helperVersion: "fixture-1", targetID: "device-A", capabilityRevision: "r1",
    available: true, capabilities: [.deviceStatus, .jbFileWrite], observedAt: now)
check(!helperClaimsWrite.isValid(now: now), "status response cannot claim writes")
let helperDuplicate = RootlessHelperStatus(protocolVersion: 1, helperVersion: "fixture-1", targetID: "device-A", capabilityRevision: "r1",
    available: true, capabilities: [.deviceStatus, .deviceStatus], observedAt: now)
check(!helperDuplicate.isValid(now: now), "status response rejects duplicate capabilities")
let helperFutureStatus = RootlessHelperStatus(protocolVersion: 1, helperVersion: "fixture-1", targetID: "device-A", capabilityRevision: "r1",
    available: true, capabilities: [.deviceStatus], observedAt: now.addingTimeInterval(1))
check(!helperFutureStatus.isValid(now: now), "status response rejects future time")
// Keep both altered windows live so a mere expiry check cannot satisfy these tests.
for (start, end) in [(1.0, 120.0), (0.0, 119.0)] {
    func shifted(_ r: RootlessActionRequest) -> RootlessActionRequest {
        RootlessActionRequest(id: r.id, action: r.action, targetID: r.targetID, sessionID: r.sessionID,
            capabilityRevision: r.capabilityRevision, arguments: r.arguments,
            createdAt: now.addingTimeInterval(start), expiresAt: now.addingTimeInterval(end))
    }
    let t = now.addingTimeInterval(2)
    check(!approval.matches(shifted(req), now: t), "approval binds both dates")
    check(!reply(at: t).isValid(for: shifted(statusRequest), now: t), "reply binds both dates")
}
check(!approval.matches(req, now: now.addingTimeInterval(-1)), "approval before creation")
check(!approval.matches(req, now: req.expiresAt), "expiry boundary")
check(RootlessApproval(request: longLifetime, confirmed: true) == nil, "approval TTL cap")
let ledger = RootlessApprovalLedger()
check(await ledger.record(approval), "first record")
check(!(await ledger.record(approval)), "no overwrite while pending")
let consume1 = await ledger.consume(approval.id, for: req, snapshot: live, currentSession: "s", now: now)
check(!(await ledger.record(approval)), "cannot record after consume")
let consume2 = await ledger.consume(approval.id, for: req, snapshot: live, currentSession: "s", now: now)
check(consume1 && !consume2, "one shot")
let cancelled = RootlessApproval(request: req, confirmed: true)!
check(await ledger.record(cancelled), "independent confirmation")
await ledger.cancel(cancelled.id)
check(!(await ledger.record(cancelled)), "cannot record after cancellation")
check(!(await ledger.consume(cancelled.id, for: req, snapshot: live, currentSession: "s", now: now)), "cancelled")
let delayed = RootlessApproval(request: req, confirmed: true)!
await ledger.cancel(delayed.id)
check(!(await ledger.record(delayed)), "cancellation before record")
for (snapshot, session) in [(changedSnapshot, "s"), (live, "other"), (live, nil)] as [(RootlessCapabilitySnapshot, String?)] {
    let failed = RootlessApproval(request: req, confirmed: true)!
    await ledger.record(failed)
    check(!(await ledger.consume(failed.id, for: req, snapshot: snapshot, currentSession: session, now: now)), "invalid context")
    check(!(await ledger.record(failed)), "failed attempt burns receipt")
    check(!(await ledger.consume(failed.id, for: req, snapshot: live, currentSession: "s", now: now)), "no retry")
}
let concurrent = RootlessApproval(request: req, confirmed: true)!
await ledger.record(concurrent)
let winners = await withTaskGroup(of: Bool.self) { group in
    for _ in 0..<32 {
        group.addTask {
            await ledger.consume(concurrent.id, for: req, snapshot: live, currentSession: "s", now: now)
        }
    }
    var count = 0
    for await success in group where success { count += 1 }
    return count
}
check(winners == 1, "exactly one concurrent consume succeeds")
check(!(await ledger.record(concurrent)), "no replay after contention")
let unavailable = UnavailableRootlessTransport()
let result = await unavailable.probeStatus()
check(result == .unavailable, "unavailable read-only transport")
        print("PASS RootlessControlPolicy: \(n) checks; approval replay blocked")
    }
}
'''
with tempfile.TemporaryDirectory(dir=root/'work' if linux else None, prefix='rootless-policy-') as t:
    d=Path(t); path='/work/'+d.name if linux else t
    (d/'main.swift').write_text(block+'\n'+harness)
    subprocess.run([('minis-swift-linux' if linux else 'swiftc'),'-swift-version','5','-parse-as-library',path+'/main.swift','-o',path+'/test'],check=True)
    run=['chroot',str(root),'/usr/bin/env','-i','HOME='+path,'TMPDIR='+path,'LD_LIBRARY_PATH=/usr/lib/swift/linux:/usr/lib/swift/host:/usr/lib'] if linux else []
    subprocess.run(run+[path+'/test'],check=True)
