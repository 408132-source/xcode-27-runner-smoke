// Pure regression coverage for the session permission profile and the actual
// tool dispatcher hard gate. The model block is extracted from shipped source
// and compiled, so this does not maintain a second implementation of policy.
//
// Standalone: `swift SessionPermissionProfileTests.swift` from this directory.

import Foundation

var failures = 0
func check(_ name: String, _ ok: Bool) {
    print(ok ? "  ✅ \(name)" : "  ❌ \(name)")
    if !ok { failures += 1 }
}

let ios = URL(fileURLWithPath: #filePath)
    .deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
func read(_ path: String) -> String {
    (try? String(contentsOf: ios.appendingPathComponent(path), encoding: .utf8)) ?? ""
}

let models = read("Agent/Chat/ChatModels.swift")
guard let begin = models.range(of: "// BEGIN SessionPermissionProfile"),
      let end = models.range(of: "// END SessionPermissionProfile") else {
    print("❌ SessionPermissionProfile source markers not found")
    exit(1)
}
let profileBlock = String(models[begin.lowerBound..<end.upperBound])

let dispatcher = read("Agent/Chat/AIChatViewModel+ConcurrentTools.swift")
let gate = "guard sessionPermissionProfile.allows(toolName: tu.name) else {"
check("dispatcher has a per-call profile gate", dispatcher.contains(gate))
if let gateRange = dispatcher.range(of: gate),
   let loopRange = dispatcher.range(of: "let loopPreCheck") {
    check("gate precedes loop/preflight work", gateRange.lowerBound < loopRange.lowerBound)
} else {
    check("gate precedes loop/preflight work", false)
}
let gateRefusalText = dispatcher.range(of: gate).map {
    String(dispatcher[$0.lowerBound...].prefix(500)).contains("Self.toolsDisabledMessage")
} ?? false
check("gate uses the existing refusal message", gateRefusalText)
check("dispatcher routes narrower modes through descriptor-relative I/O",
      dispatcher.contains("ScopedWorkspace.shared.perform(") && dispatcher.contains("guard await authorizeTool("))

let harness = "import Foundation\n" + profileBlock + #"""

func emit(_ label: String, _ value: Bool) { print("\(label)=\(value)") }
let inherited = SessionPermissionProfile.inherited
emit("inherit", inherited.allows(toolName: "shell_execute") && inherited.allows(toolName: "not-a-tool"))
let restricted = SessionPermissionProfile.restricted
let readable = ["file_read", "user_ask"]
emit("restrictedAllowed", readable.allSatisfy { restricted.allows(toolName: $0) })
emit("restrictedDenied", ["shell_execute", "file_write", "file_edit", "subagent_task", "not-a-tool"].allSatisfy { !restricted.allows(toolName: $0) })
let roundTrip = (try? JSONDecoder().decode(SessionPermissionProfile.self,
                                             from: JSONEncoder().encode(restricted))) == restricted
emit("roundTrip", roundTrip)
"""#

let tmp = FileManager.default.temporaryDirectory.appendingPathComponent("session-permission-\(UUID().uuidString)")
try! FileManager.default.createDirectory(at: tmp, withIntermediateDirectories: true)
let main = tmp.appendingPathComponent("main.swift")
try! harness.write(to: main, atomically: true, encoding: .utf8)
func run(_ exe: String, _ args: [String]) -> (Int32, String) {
    let process = Process()
    process.executableURL = URL(fileURLWithPath: exe)
    process.arguments = args
    let pipe = Pipe()
    process.standardOutput = pipe
    process.standardError = pipe
    try! process.run()
    process.waitUntilExit()
    return (process.terminationStatus,
            String(data: pipe.fileHandleForReading.readDataToEndOfFile(), encoding: .utf8) ?? "")
}
let bin = tmp.appendingPathComponent("profile-test").path
let (compileStatus, compileOutput) = run("/usr/bin/xcrun", ["swiftc", "-suppress-warnings", "-o", bin, main.path])
check("shipped profile compiles standalone", compileStatus == 0)
if compileStatus != 0 {
    print(compileOutput)
    exit(1)
}
let (runStatus, output) = run(bin, [])
let lines = Set(output.split(separator: "\n").map(String.init))
for label in ["inherit=true", "restrictedAllowed=true", "restrictedDenied=true", "roundTrip=true"] {
    check("profile \(label)", lines.contains(label))
}
check("profile harness exits successfully", runStatus == 0)
try? FileManager.default.removeItem(at: tmp)
print(failures == 0 ? "🎉 SessionPermissionProfileTests passed" : "💥 \(failures) failed")
exit(failures == 0 ? 0 : 1)
