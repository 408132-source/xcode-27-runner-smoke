# Minis iOS public development build

This public branch targets the upstream `ios-v1.17-beta-build16` source at commit `91901db77349579890c2449d607a19e93caf5274`.

The patch contains only the Minis development-tool surface:

- persistent native SwiftUI switches for engineering diagnostics, manual builds, cache, migration checks, read-only MCP, and read-only device diagnostics;
- local `minis-engineer`, `minis-project`, `minis-migration`, `minis-features`, `minis-ccache`, `minis-device`, and `minis-engineering-mcp` helpers;
- AI tool-routing guidance for the engineering helpers;
- iSH JIT emission configuration and pre-iOS-27 SDK compatibility guards;
- a narrowly gated iOS ARM64 dynamic-JIT stop-the-world region-reuse candidate with lazy address-space tracking and cancellation safety.

The workflow verifies the pinned JIT patch and runs local host-model tests for the feature gate, multi-address-space lazy registration, cancellation, repeated reset and allocation-full path before the AOT recording/build gate.
The JIT patch is a build candidate, not runtime proof. It does not alter `ISH_OPT`, AOT-only mode, mapping permissions, or signing. Public R73 lacks the external AOT `.S` assets, so this patch does not restore AOT image coverage.

It does **not** change the provider Keychain/API-key implementation, include user IPA/backup data, or contain signing materials. The CI workflow applies the patch to a clean public upstream checkout, verifies the exact path scope, runs syntax and scope checks, and attempts an unsigned iOS device build on GitHub-hosted macOS with Xcode.

An unsigned archive is for engineering inspection only. A successful CI run does not prove signing, installation, Keychain behavior, device startup, JIT execution, or persistence after an app restart. Do not use this branch to recover credentials. Follow the pinned upstream `BUILDING.md` for local work and keep secrets and local configuration outside this repository.
