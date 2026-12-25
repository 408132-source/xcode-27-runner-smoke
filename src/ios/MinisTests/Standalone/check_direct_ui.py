"""Offline Swift tests of production dashboard, JIT report and UA logic.
Use --minis-linux for the isolated local Swift toolchain. No provider calls.
"""
import argparse
from pathlib import Path
import subprocess
import tempfile

parser = argparse.ArgumentParser()
parser.add_argument('--minis-linux', action='store_true')
linux = parser.parse_args().minis_linux
ios = Path(__file__).resolve().parents[2]

def read(name):
    return (ios / name).read_text(encoding='utf-8')

def between(text, start, end):
    begin = text.index(start)
    return text[begin:text.index(end, begin)] + '\n'

models = read('Agent/Chat/ChatModels.swift')
loop = read('Agent/Chat/AIChatViewModel+AgentLoop.swift')
assert loop.count('receivedLiveToolResult(for: liveRunID)') == loop.count('harvested += 1') == 3
assert 'while added - harvested >= batchLimit' in loop
assert 'let batchLimit = chatAccess.reviewActions ? 1 :' in loop
catalog = read('Agent/ISH/AOJITCatalog.swift')
settings = read('Views/Rootfs/AOJITSettingsView.swift')
assert 'let images = model.runtime.usableImages' in settings
assert settings.count('guard mayChangePackage(image) else') == 2
assert 'full speed' not in settings.lower() and '2–4×' not in settings
provider = read('Providers/ProviderInstance.swift')
types = read('Providers/ProviderTypes.swift')
channel = read('Providers/OpenAI/OpenCodeChannel.swift')
editor = read('Views/Providers/ProviderInstanceDetailView.swift')
# Keep platform substitutions at UI, device, and store boundaries only.
swift = '''import Foundation
#if canImport(Darwin)
import Darwin
#else
import Glibc
#endif
typealias LocalizedStringKey = String
func AppLocalized(_ key: String) -> String { key }
'''
swift += between(models, 'struct ContextUsage: Equatable', '// BEGIN SessionPermissionProfile')
swift += between(models, 'enum TokenCountFormatter {', 'struct TokenUsage {')
swift += between(catalog, 'struct AOJITBuild:', 'enum AOJITModuleProbe {')
swift += catalog[catalog.index('struct AOJITRuntimeStatus {'):]
swift += between(types, 'enum ProviderType:', '    var displayName:') + '}\n'
swift += types[types.index('enum ProviderCredential:'):]
swift += 'enum OpenCodeChannel {\n' + between(channel, '    private static let serviceHost =', '    static func looksLikeOpenCodeBaseURL(')
pos = channel.index('    static func looksLikeOpenCodeBaseURL(')
swift += channel[pos:channel.index('\n    }', pos)] + '\n    }\n}\n'
swift += provider[:provider.index('    /// Returns the base URL to use for API requests.')] + '}\n'
swift += '''final class Store {
    var current: ProviderInstance?
    var writes = 0
    func instance(for id: String) -> ProviderInstance? { current?.id == id ? current : nil }
    func updateInstance(_ instance: ProviderInstance) { writes += 1; current = instance }
}
final class Editor {
    let store = Store()
    var editingCustomUserAgent = ""
    func save(_ instance: ProviderInstance) { saveCustomUserAgent(instance) }
'''
swift += between(editor, '    private func saveCustomUserAgent(', '    // MARK: - Image Generation Endpoint') + '}\n'
swift += r'''
var count = 0
func check(_ ok: Bool, _ line: Int = #line) {
    guard ok else { print("Failed at generated line \(line)"); exit(1) }
    count += 1
}
var progress = LiveToolProgress()
let initial = progress.runID
progress.receive(for: initial)
progress.enqueue(-2)
check(progress.total == 0 && progress.completed == 0)
progress.enqueue(3)
progress.receive(for: initial)
progress.enqueue(2)
check(progress.summary == "工具 1/5")
for _ in 0..<6 { progress.receive(for: initial) }
check(progress.completed == 5)
progress = LiveToolProgress()
progress.enqueue(1)
progress.receive(for: initial)
check(progress.completed == 0)
for active in [true,false] {
    for compact in [true,false] {
        for tool in [true,false] {
            for error in [true,false] {
                let phase = LiveRunPhase.resolve(isProcessing:active, isCompacting:compact, hasRunningTool:tool, hasFailure:error)
                check(phase == (compact ? .compacting : active ? (tool ? .toolRunning : .running) : error ? .failed : .idle))
            }
        }
    }
}
func snap(_ speed: Double?, _ ctx: ContextUsage? = nil) -> LiveRunSnapshot {
    .init(phase:.idle, modelName:nil, context:ctx, inputTokens:nil, outputTokens:nil,
          cacheReadTokens:nil, cacheWriteTokens:nil, outputTokensPerSecond:speed)
}
for speed: Double? in [nil,0,-1,.infinity,.nan] { check(snap(speed).speedSummary == "— tok/s") }
check(snap(36.44).speedSummary.contains("36.4"))
check(snap(nil).contextSummary == "—")
check(snap(nil,.init(usedTokens:54260,windowTokens:1000000)).contextSummary.hasSuffix("5%"))
check(ContextUsage(usedTokens:70,windowTokens:100).tier == .warning)
check(ContextUsage(usedTokens:80,windowTokens:100).tier == .critical)
print("Dashboard: \(count) checks")
let dash = count
'''
swift += r'''
let busybox = AOJITImage.catalog.first { $0.module == "/bin/busybox" }!
let imageReport = "\nAOT: on (new processes)\nimages: 1 in use, 0 rejected (abi 12345678)\n  ok        /bin/busybox (3 translations, family busybox)\n"
func status(_ mode: String) -> AOJITRuntimeStatus {
    AOJITRuntimeStatus(report: "mode: " + mode + imageReport)
}
for value in ["JIT", "JIT, position-independent"] {
    let s = status(value)
    check(s.mode == .jit && s.usableImages == [busybox])
    check(s.abi == "12345678")
}
let aot = "AOT images only (no executable memory)"
check(status(aot).mode == .aotOnly && status(aot).canUse(busybox))
check(status("off (gadgets only)").mode == .off && status("off").usableImages.isEmpty)
for bad in ["", "jit unavailable", "JIT, unknown", "JIT\nmode: off", "off\nmode: JIT"] {
    check(status(bad).mode == .unknown && status(bad).usableImages.isEmpty)
}
check(AOJITRuntimeStatus(report:"no dynamic-codesigning entitlement").runtimeJITState == .missingEntitlement)
check(AOJITRuntimeStatus(report:"debugger attached").mode == .unknown)
check(AOJITRuntimeStatus(report:"ISH_JIT_EMIT=true").runtimeJITState == .unknown)
check(AOJITRuntimeStatus(report:"ISH_JIT_EMIT=false").runtimeJITState == .buildNotEmitting)
check(AOJITRuntimeStatus(report:"mode: JIT\nAOT: on").usableImages.isEmpty)
check(AOJITRuntimeStatus(report:"mode: JIT"+imageReport+"rejected /bin/busybox\n").usableImages.isEmpty)
check(AOJITRuntimeStatus(report:"mode: JIT"+imageReport.replacingOccurrences(of:"AOT: on",with:"AOT: off")).usableImages.isEmpty)
let s = AOJITRuntimeStatus(report:"mode: JIT"+imageReport+"blocks translated or looked up: 118, AOT installs: 50 (moved: 12, with pc-relative immediates fixed: 1)\n/bin/busybox 118 / 50 / 12\n")
check(s.translatedOrLookedUpBlocks == 118 && s.aotInstalls == 50 && s.movedAOTInstalls == 12)
check(s.coverage(for:busybox) == .init(blocks:118,hits:50,moved:12))
print("AOJIT runtime parser: \(count-dash) checks")
let jit = count
let base = "https://example.invalid/v1"
func instance(_ kind:ProviderType, _ auth:ProviderCredential = .apiKey, _ url:String? = base) -> ProviderInstance {
    .init(label:"fixture",providerType:kind,credentialType:auth,customBaseURL:url,customUserAgent:"  Minis/Test-1  ")
}
for kind in ProviderType.allCases {
    check(instance(kind,.oauth).effectiveCustomUserAgent == nil)
    check(instance(kind,.apiKey,nil).effectiveCustomUserAgent == nil)
    let expected = [ProviderType.openAI,.openAIResponses,.openRouter,.xAI,.kimiCode,.anthropic].contains(kind)
    let p = instance(kind)
    check(p.supportsCustomUserAgent == expected)
    let decoded = try JSONDecoder().decode(ProviderInstance.self, from:JSONEncoder().encode(p))
    check(decoded.customUserAgent == p.customUserAgent)
    check(decoded.effectiveCustomUserAgent == (expected ? "Minis/Test-1" : nil))
}
for url in ["https://opencode.ai/v1", "https://api.opencode.ai", "  "] {
    check(instance(.openAIResponses,.apiKey,url).effectiveCustomUserAgent == nil)
}
let edit = Editor(), original = instance(.openAI)
let store = edit.store
store.current = original
for bad in ["one\ntwo", "one\rtwo", "\t", "\u{7f}", "字", String(repeating:"x",count:513)] {
    check(ProviderInstance.normalizedUserAgent(bad) == nil)
    edit.editingCustomUserAgent = bad
    edit.save(original)
    check(store.writes == 0)
}
check(ProviderInstance.normalizedUserAgent(String(repeating:"x",count:512))?.count == 512)
edit.editingCustomUserAgent = "New/2"
store.current?.customUserAgent = nil
edit.save(original)
check(store.writes == 0 && store.current?.customUserAgent == nil)
store.current = original
store.current?.customBaseURL = "https://other.invalid"
edit.save(original)
check(store.writes == 0)
store.current = original
store.current?.label = "edited"
edit.save(original)
check(store.writes == 1 && store.current?.label == "edited" && store.current?.effectiveCustomUserAgent == "New/2")
edit.editingCustomUserAgent = " "
edit.save(original)
check(store.writes == 1)
edit.save(store.current!)
check(store.writes == 2 && store.current?.effectiveCustomUserAgent == nil)
print("Provider UA: \(count-jit) checks")
'''
swift += between(read('Views/Settings/SettingsSheet.swift'), 'private enum MinisStarter:', '@MainActor\nprivate struct MinisDevelopmentPanel')
swift += r'''
func checkStarters() throws {
    let fm = FileManager.default
    let base = fm.temporaryDirectory.appendingPathComponent(UUID().uuidString, isDirectory:true)
    try fm.createDirectory(at:base, withIntermediateDirectories:false)
    defer { try? fm.removeItem(at:base) }
    let bin = base.appendingPathComponent("usr/bin", isDirectory:true)
    try fm.createDirectory(at:bin.appendingPathComponent("make"), withIntermediateDirectories:true)
    let file = bin.appendingPathComponent("clang")
    try Data([1]).write(to:file)
    try fm.createSymbolicLink(at:bin.appendingPathComponent("gcc"), withDestinationURL:file)
    try fm.createSymbolicLink(at:base.appendingPathComponent("bin"), withDestinationURL:bin)
    let tools = MinisStarter.inventory(at:base)
    check(tools.count == 9 && tools.contains("clang · /usr/bin/clang"))
    check(tools.filter { $0.contains(" · /") }.count == 1)
    check(MinisStarter.allCases.count == 4)
    for template in MinisStarter.allCases {
        let first = try template.export(to:base)
        let second = try template.export(to:base)
        let bytes = try Data(contentsOf:first)
        check(first != second && first.lastPathComponent == template.fileName)
        check(!bytes.isEmpty && bytes == Data(template.source.utf8))
        check(try Data(contentsOf:second) == bytes)
        check(!template.plan.isEmpty)
        if template == .preferenceBundle {
            let plist = try PropertyListSerialization.propertyList(from:bytes, format:nil) as? [String:Any]
            check(plist?["PreferenceSpecifiers"] is [Any])
        }
    }
}
let beforeStarters = count
try checkStarters()
print("Development panel: \(count-beforeStarters) checks; PASS \(count) offline checks")
'''
root = Path('/opt/minis-swift-linux/6.0.3-focal/rootfs')
with tempfile.TemporaryDirectory(prefix='direct-ui-',dir=root/'work' if linux else None) as tmp:
    folder = Path(tmp)
    path = '/work/' + folder.name if linux else tmp
    (folder/'main.swift').write_text(swift)
    cmd = 'minis-swift-linux' if linux else 'swiftc'
    subprocess.run([cmd,'-swift-version','5',path+'/main.swift','-o',path+'/tests'],check=True)
    run=['chroot',str(root),'/usr/bin/env','-i','HOME='+path,'TMPDIR='+path,'LD_LIBRARY_PATH=/usr/lib/swift/linux:/usr/lib/swift/host:/usr/lib'] if linux else []
    subprocess.run(run+[path+'/tests'],check=True)
