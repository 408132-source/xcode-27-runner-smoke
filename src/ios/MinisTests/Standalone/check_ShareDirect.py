"""Offline Swift test of production share code. Run with --minis-linux in the isolated Swift 6 rootfs."""
from pathlib import Path
import argparse, tempfile, subprocess

p = argparse.ArgumentParser()
p.add_argument('--minis-linux', action='store_true')
linux = p.parse_args().minis_linux
root = Path('/opt/minis-swift-linux/6.0.3-focal/rootfs')
ios = Path(__file__).resolve().parents[2]
def read(rel): return (ios / rel).read_text()
store = read('Shared/SharedContainerStore.swift')
coord = read('Shared/ShareCoordinator.swift')
# Stub only platform boundaries: isolated App Group, UI signals, logger and toast.
store = store[:store.index('    static var sharedFileDirectory:')] + '''
    static var sharedFileDirectory: URL? { URL(fileURLWithPath: CommandLine.arguments[1]).appendingPathComponent("ShareExtension", isDirectory: true) }
''' + store[store.index('    // MARK:', store.index('    static var sharedFileDirectory:')):]
store = store.replace('"group.com.openminis.app"', '"test.share." + URL(fileURLWithPath: CommandLine.arguments[1]).lastPathComponent')
coord = coord.replace('import Combine', '''
protocol ObservableObject {}
@propertyWrapper struct Published<T> { var wrappedValue:T }
struct AppLogger { let category:String; func info(_ s:String) {} }
extension Notification.Name { static let dismissAllImmersivePresentations = Self("cover") }
func AppLocalized(_ s:String) -> String { s }
struct MinisToast { static func show(_ s:String, systemImage:String) {} }
''')
injection = read('Views/Chat/AIChatView/AIChatView+ShareInjection.swift')
injection = injection[injection.index('    func injectPendingShareIfNeeded()'):injection.index('    // MARK: - Pending Transfer')]
# Drive the real rollback/injection code with a synchronous cache and a
# controllable failure. SwiftUI focus and provider JSON parsing are not tested.
tests = r'''
final class VM {
    struct Attachment { let cacheURL: URL }
    var sessionId:String?
    var inputText = "draft"
    var attachments: [Attachment] = []
    func addFileAttachment(from url: URL) {
        let cached = url.appendingPathExtension("cached")
        try! FileManager.default.copyItem(at:url, to:cached)
        attachments.append(Attachment(cacheURL:cached))
    }
}
extension AppLogger { func error(_ message:String) {} }
struct ShareFeedbackToast { static func show(_ message:String) {} }
@MainActor final class Chat {
    struct PendingProviderImport { let json:String; let fileURL:URL }
    static func providerExportJSON(at url:URL) -> String? { nil }
    var pendingProviderImport:PendingProviderImport?
    let shareCoordinator = ShareCoordinator.shared
    let minisLogger = AppLogger(category:"test")
    var sessionId:String? = "target", draftId:String?, remoteDeviceId:String?
    let vm = VM()
    var inputFocused = false, hasInjectedShareContent = false
    func canRunDelayedComposerFocus(_ source:String) -> Bool { false }
''' + injection.replace('                inputFocused = true','                self.inputFocused = true') + r'''
}
@main struct Tests {
    @MainActor static func main() throws {
        let c = ShareCoordinator.shared
        func text(_ s:String) -> PendingShare { .init(items: [.init(kind: .inlineText, value:s)], timestamp:Date()) }
        let a = text("A"), b = text("B")
        let disk = SharedContainerStore.self
        #if os(Linux)
        if let id = getenv("SHARE_TEST_WRITER") {
            let tag = String(cString:id)
            for n in 0..<8 { precondition(disk.savePendingShare(text("\(tag)-\(n)"))) }
            return
        }
        if let stage = getenv("SHARE_RESTART") {
            let dir = disk.sharedFileDirectory!
            let attachment = dir.appendingPathComponent("resume.pdf")
            let draft = "__new__exact-route"
            let batch = a.items + [PendingShare.Item(kind:.attachment, value:"resume.pdf")]
            switch String(cString:stage) {
            case "stage":
                try FileManager.default.createDirectory(at:dir, withIntermediateDirectories:true)
                try Data([5]).write(to:attachment)
                precondition(disk.savePendingShare(.init(items:batch,timestamp:Date())))
                precondition(c.stagePendingShares(for:draft) == draft)
                precondition(c.stagePendingShares(for:"wrong") == nil)
                precondition(c.beginBufferConsumption(sessionId:nil,draftId:draft)?.share.items == batch)
                precondition(c.stagePendingShares(for:"wrong") == nil)
                // Simulate termination with no finish or cleanup.
                _exit(0)
            case "fail":
                precondition(c.stagePendingShares(for:"wrong") == draft)
                precondition(c.consumeBuffer() == nil)
                precondition(c.beginBufferConsumption(sessionId:"wrong",draftId:nil) == nil)
                let claim = c.beginBufferConsumption(sessionId:nil,draftId:draft)!
                precondition(!c.finishBufferConsumption(claim,succeeded:false))
                precondition(disk.attachmentURL(named:"resume.pdf") != nil)
                precondition(disk.savePendingShare(b))
            case "ack":
                precondition(c.stagePendingShares(for:"target") == "target")
                precondition(c.pendingCount(sessionId:nil,draftId:draft) == 1)
                let old = disk.inbox()!.deliveries[0]
                let chat = Chat()
                chat.remoteDeviceId = "remote"
                chat.injectPendingShareIfNeeded()
                precondition(chat.vm.inputText == "draft")
                chat.remoteDeviceId = nil
                chat.sessionId = nil
                chat.draftId = draft
                chat.vm.sessionId = "promoted"
                chat.injectPendingShareIfNeeded()
                precondition(chat.vm.inputText == "draft\nA" && chat.vm.attachments.count == 1)
                precondition(disk.attachmentURL(named:"resume.pdf") == nil)
                precondition(!disk.acknowledge(old))
                precondition(disk.inbox()!.deliveries.map(\.target) == ["target"])
            case "recover":
                precondition(c.stagePendingShares(for:"wrong") == "target")
                precondition(c.pendingCount(sessionId:nil,draftId:draft) == 0)
                let chat = Chat()
                chat.injectPendingShareIfNeeded()
                precondition(chat.vm.inputText == "draft\nB" && disk.inbox()!.isEmpty)
            default: fatalError("unknown restart phase")
            }
            return
        }
        let parallel = disk.inbox(routingTo:"parallel")!.deliveries[0]
        precondition(Set(parallel.share.items.map(\.value)).count == 32 && parallel.share.items.count == 32)
        precondition(disk.acknowledge(parallel))
        print("PASS: 4 writers × 8 independent app-group saves")
        #endif
        precondition(disk.savePendingShare(a) && disk.savePendingShare(b))
        precondition(disk.inbox()?.pending?.items == a.items + b.items)
        precondition(disk.inbox()?.deliveries.isEmpty == true)
        let merged = disk.inbox(routingTo:"target")!.deliveries[0]
        precondition(merged.share.items == a.items + b.items)
        precondition(disk.acknowledge(merged) && disk.inbox()!.isEmpty)
        c.storeBuffer(a) { "S" }
        precondition(c.beginBufferConsumption(sessionId:"other", draftId:nil) == nil)
        let claim = c.beginBufferConsumption(sessionId:"S", draftId:nil)!
        c.storeBuffer(b)
        precondition(c.consumeBuffer() == nil)
        c.finishBufferConsumption(claim, succeeded:true)
        precondition(c.consumeBuffer()?.items == b.items)
        c.storeBuffer(a) { "draft" }
        let failed = c.beginBufferConsumption(sessionId:"promoted", draftId:"draft")!
        c.finishBufferConsumption(failed, succeeded:false)
        let version = c.bufferVersion
        c.retryBufferedShareIfNeeded()
        precondition(c.bufferVersion == version + 1)
        c.storeBuffer(b) { "other" }
        let retry = c.beginBufferConsumption(sessionId:nil, draftId:"draft")!
        c.finishBufferConsumption(failed, succeeded:true)
        precondition(c.consumeBuffer() == nil && retry.share.items == a.items)
        c.finishBufferConsumption(retry, succeeded:true)
        let other = c.beginBufferConsumption(sessionId:"other", draftId:nil)!
        precondition(other.share.items == b.items)
        c.finishBufferConsumption(other, succeeded:true)
        precondition(c.pendingShareBuffer == nil)
        print("PASS: disk, routing, claim, stale completion, foreground retry")
        let fm = FileManager.default
        let dir = disk.sharedFileDirectory!
        try fm.createDirectory(at:dir, withIntermediateDirectories:true)
        let one = dir.appendingPathComponent("one")
        let two = dir.appendingPathComponent("two")
        try Data([1]).write(to:one)
        let unrelated = dir.appendingPathComponent("keep")
        try Data([3]).write(to:unrelated)
        try fm.createSymbolicLink(at:dir.appendingPathComponent("link"),withDestinationURL:unrelated)
        precondition(disk.attachmentURL(named:"link") == nil && disk.attachmentURL(named:"../keep") == nil)
        let chat = Chat()
        chat.vm.attachments = [.init(cacheURL:unrelated)]
        let batch = a.items + [PendingShare.Item(kind:.attachment,value:"one"), .init(kind:.attachment,value:"two")]
        c.storeBuffer(.init(items:batch,timestamp:Date())) { "target" }
        chat.injectPendingShareIfNeeded()
        precondition(chat.vm.inputText == "draft" && chat.vm.attachments.count == 1)
        precondition(disk.attachmentURL(named:"one.cached") == nil && disk.attachmentURL(named:"one") != nil)
        precondition(c.pendingShareBuffer?.share.items == batch)
        try Data([2]).write(to:two)
        c.retryBufferedShareIfNeeded()
        chat.injectPendingShareIfNeeded()
        chat.injectPendingShareIfNeeded()
        precondition(chat.vm.inputText == "draft\nA" && chat.vm.attachments.count == 3)
        precondition(disk.attachmentURL(named:"one") == nil && disk.attachmentURL(named:"two") == nil)
        precondition(disk.attachmentURL(named:"keep") != nil && c.pendingShareBuffer == nil)
        print("PASS: missing second file rolls back text/cache, single retry, isolated cleanup")
        #if os(Linux)
        let temp = dir.appendingPathComponent("temporary.pdf")
        try Data([7]).write(to:temp)
        let vm = ShareViewModel()
        await vm.processExtensionItems([.init(attachments:[.init(type:"plain",url:temp),.init(type:"data",url:temp)])])
        precondition(vm.itemCount == 2 && vm.save())
        let delivery = disk.inbox(routingTo:"file")!.deliveries[0]
        let record = delivery.share
        precondition(record.items.first?.value == "hello")
        let file = disk.attachmentURL(named:record.items.last!.value)!
        let bytes = try Data(contentsOf:file)
        precondition(bytes == Data([7]) && file.pathExtension == "pdf" && !fm.fileExists(atPath:temp.path))
        precondition(disk.acknowledge(delivery) && !fm.fileExists(atPath:file.path))
        let files = try fm.contentsOfDirectory(atPath:dir.path).sorted()
        try Data([8]).write(to:temp)
        let late = ShareViewModel()
        await late.processExtensionItems([.init(attachments:[.init(type:"data",url:temp,onLoad:{ late.finalizeItems() })])])
        let after = try fm.contentsOfDirectory(atPath:dir.path).sorted()
        precondition(!late.save() && after == files)
        print("PASS: provider URL lifetime, UTF8, late callback cleanup")
        #endif
    }
}
'''
extension = read('ShareExtension/ShareViewModel.swift').replace('import UIKit','').replace('import UniformTypeIdentifiers','')
# A temporary provider URL disappears the instant the completion returns.
provider = r'''
#if os(Linux)
extension URL {
    func startAccessingSecurityScopedResource() -> Bool { false }
    func stopAccessingSecurityScopedResource() {}
}
#endif
struct UIImage {
    init?(data:Data) { return nil }
    func jpegData(compressionQuality:Double) -> Data? { nil }
}
struct UTType {
    let identifier:String
    init?(_ id:String) { identifier=id }
    static let data = Self("data")!, url = Self("url")!, fileURL = Self("fileURL")!
    static let plainText = Self("plain")!, image = Self("image")!, movie = Self("movie")!, item = Self("item")!
    func conforms(to t:Self) -> Bool { t.identifier == identifier || t.identifier == "item" }
}
struct NSExtensionItem { let attachments:[NSItemProvider]? }
@MainActor struct NSItemProvider {
    var suggestedName:String? = "saved"
    let type:String
    let url:URL
    var onLoad:(() -> Void)?
    var registeredTypeIdentifiers:[String] { [type] }
    func hasItemConformingToTypeIdentifier(_ id:String) -> Bool { id == type || id == "item" }
    func loadItem(forTypeIdentifier id:String) async throws -> Any { Data("hello".utf8) }
    func loadFileRepresentation(forTypeIdentifier id:String, _ completion:(URL?, Error?) -> Void) {
        onLoad?()
        completion(url,nil)
        try! FileManager.default.removeItem(at:url)
    }
}
'''
if linux:
    tests = tests.replace('static func main() throws', 'static func main() async throws')
    tests += provider + extension
with tempfile.TemporaryDirectory(dir=root/'work' if linux else None, prefix='share-direct-') as path:
    tmp = Path(path)
    dest = '/work/'+tmp.name if linux else path
    store = store.replace('CommandLine.arguments[1]', '"'+dest+'"')
    (tmp/'Tests.swift').write_text('\n'.join([read('Shared/PendingShare.swift'),store,coord,tests]))
    cmd = ['minis-swift-linux'] if linux else ['swiftc']
    subprocess.run(cmd+['-parse-as-library',dest+'/Tests.swift','-o',dest+'/tests'],check=True)
    run=['chroot',str(root),'/usr/bin/env','-i','HOME='+dest,'TMPDIR='+dest,'LD_LIBRARY_PATH=/usr/lib/swift/linux:/usr/lib/swift/host:/usr/lib'] if linux else []
    import os, sys
    if sys.platform.startswith('linux'):
        writers = [subprocess.Popen(run+[f'SHARE_TEST_WRITER={n}', dest+'/tests'] if linux else [dest+'/tests'],
                                    env=dict(os.environ, SHARE_TEST_WRITER=str(n))) for n in range(4)]
        assert [w.wait() for w in writers] == [0]*4
    subprocess.run(run+[dest+'/tests'],check=True)
    # The two existing tests read shipping sources via #filePath. Only adapt
    # Apple's xcrun launcher, not their assertions, in the temporary tree.
    if linux:
        import shutil
        for phase in ['stage','fail','ack','recover']:
            subprocess.run(run+['SHARE_RESTART='+phase,dest+'/tests'],check=True)
        print('PASS: restart before finish, failure restart, exact draft ACK, no replay or cross-chat injection')
        for rel in ['Shared/ShareCoordinator.swift','Shared/SharedContainerStore.swift','Shared/PendingShare.swift','Shared/DeepLinkRouter.swift',
                    'Shared/ShareFeedbackToast.swift','MinisApp.swift','Agent/Chat/ChatLifecycleSupport.swift',
                    'ShareExtension/Info.plist','ShareExtension/ShareViewModel.swift','ShareExtension/ShareViewController.swift',
                    'Views/Chat/AIChatView','Views/ContentView']:
            target = tmp/rel
            target.parent.mkdir(parents=True, exist_ok=True)
            if (ios/rel).is_dir(): shutil.copytree(ios/rel,target)
            else: shutil.copyfile(ios/rel,target)
        (tmp/'MinisTests/Standalone').mkdir(parents=True)
        for name in ['PendingShareRecoveryTests','ShareOneLinkTests']:
            rel = 'MinisTests/Standalone/'+name+'.swift'
            source = read(rel)
            if name == 'ShareOneLinkTests':
                # Foundation.Process in this chroot fails with EBADF. Run the
                # exact embedded harness from Python, passing its output back.
                harness = source.split('let harness = #"""',1)[1].split('"""#',1)[0]
                (tmp/'main.swift').write_text(harness)
                cc = subprocess.run(cmd+['-swift-version','5',dest+'/Shared/PendingShare.swift',dest+'/main.swift','-o',dest+'/links'],check=True)
                out = subprocess.check_output(run+[dest+'/links'])
                (tmp/'out').write_bytes(out)
                source = source[:source.index('let (cc, ccOut)')] + f'let (cc, ccOut) = ({cc.returncode}, "")\n' + source[source.index('print("0. The shipping'):]
                source = source.replace('let (_, out) = run(bin, [])',f'let out = source("out")')
            (tmp/rel).write_text(source)
            subprocess.run(cmd+[dest+'/'+rel,'-o',dest+'/'+name],check=True)
            result = subprocess.run(run+[dest+'/'+name],capture_output=True,text=True)
            print(name,result.stdout.count('✅'),result.returncode)
            if result.returncode:
                print(result.stdout[-1600:],result.stderr[:400])
                result.check_returncode()
