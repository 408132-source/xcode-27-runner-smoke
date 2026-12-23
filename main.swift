import Foundation
import CryptoKit

// Check the exact public build input independently of the Python verifier.
let patchURL = URL(fileURLWithPath: "share-route-r1-combined.patch")
let data = try Data(contentsOf: patchURL)
func digest(_ bytes: Data) -> String {
    SHA256.hash(data: bytes).map { String(format: "%02x", $0) }.joined()
}
precondition(digest(data) == "1dfaa5bcf906c0c1e1fe0069331dfee37aa251ace288fcd0a0188c3b53264c8e", "unreviewed patch")
let patch = String(decoding: data, as: UTF8.self)
// Reviewed guest path constants, test fixtures and one no-keychain assertion.
let reviewed = patch.components(separatedBy: "\n").filter {
    $0.contains("ProviderKeychainHelper") || $0.contains("/var/minis")
}
precondition(reviewed.count == 15 && digest(Data(reviewed.joined(separator: "\n").utf8)) ==
    "86bc578a3ad9211388c6e48ff3fd295af162a141d1d356ded0fabc97346149f7", "unexpected path/keychain reference")
let requiredMarkers = [
    "engineering.diagnostics.enabled",
    "engineering.build.enabled",
    "engineering.cache.enabled",
    "engineering.migration.enabled",
    "engineering.mcp.enabled",
    "engineering.device.enabled",
    "MINIS_JIT_EMIT",
    "MINIS_LEGACY_SDK",
]
for marker in requiredMarkers {
    precondition(patch.contains(marker), "missing public marker: \(marker)")
}
// The two reviewed literals above are pinned by count, content and whole patch.
// Reject credential APIs and private host paths even on a reviewed line.
for forbidden in [
    "SecItemAdd(",
    "SecItemDelete(",
    "SecItemCopyMatching(",
    "SecItemUpdate(",
    "saveAPIKey(",
    "/var/mobile",
    "/private/var/",
    "/Users/",
    "BEGIN PRIVATE KEY",
] {
    precondition(!patch.contains(forbidden), "forbidden public marker: \(forbidden)")
}
print("PASS public scope smoke: \(requiredMarkers.count) required markers; no credential write path or signing material")
