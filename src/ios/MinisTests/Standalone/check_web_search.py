"""Offline typed Swift coverage of the production response parser & source checks."""
from pathlib import Path
import subprocess, tempfile, sys
root=Path('/opt/minis-swift-linux/6.0.3-focal/rootfs')
ios=Path(__file__).resolve().parents[2]
source=(ios/'Providers/OpenAI/OpenAIProvider.swift').read_text()
policy=(ios/'Agent/Chat/AgentToolSwitch.swift').read_text()
production=source[source.index('    struct DirectWebSearchCitation'):source.index('    /// One official OpenAI Responses web_search')]
production+=source[source.index('    static func parseSearchResponse('):source.index('    // MARK: - Token',source.index('    static func parseSearchResponse('))]
checks=policy[policy.index('enum DirectSearchPolicy {'):policy.index('enum DirectSearchSettings {')]
swift='import Foundation\nenum LLMError: Error {case providerError(message:String)}\n'+checks+'\nenum Parser {\n'+production+'}\n'+r'''
func fixture(_ urls:[String], completed:Bool=true, status:String="completed", role:String="assistant") throws -> Parser.DirectWebSearchResult {
    let call = ["type":"web_search_call", "status":completed ? "completed" : "failed"]
    let annotations = urls.map{["type":"url_citation","url":$0,"title":"  "]}
    let body:[String:Any] = ["type":"output_text","text":"Hello", "annotations":annotations]
    let output:[[String:Any]] = [call,["type":"message","role":role,"content":[body]]]
    return try Parser.parseSearchResponse(JSONSerialization.data(withJSONObject:["status":status,"output":output]))
}
func deny(_ operation:() throws -> Parser.DirectWebSearchResult) {
    do { _ = try operation(); fatalError("Accepted bad fixture") } catch { }
}
let good="https://example.org/post"
let value=try fixture([good,good,"http://ignored.test"])
precondition(value.text=="Hello" && value.citations.count==1 && value.citations[0].title=="example.org")
for bad in ["https://", "http://insecure.org", "minis://shared/file", "javascript:void(0)","https://example.org/)bad", "https://user@example.org", "https://example.org/\nlink"] { deny { try fixture([bad]) } }
deny { try fixture([]) }
deny { try fixture([good],completed:false) }
deny { try fixture([good],status:"failed") }
deny { try fixture([good],role:"user") }
precondition(!DirectSearchPolicy.supports(model:" ",base:nil,appendV1:true))
precondition(!DirectSearchPolicy.supports(model:"model",base:"https://relay.invalid",appendV1:true))
precondition(!DirectSearchPolicy.supports(model:"model",base:nil,appendV1:false))
precondition(DirectSearchPolicy.supports(model:"model",base:nil,appendV1:true))
print("PASS 16 offline web search checks")
'''
linux='--minis-linux' in sys.argv
with tempfile.TemporaryDirectory(dir=root/'work' if linux else None,prefix='search-') as tmp:
    real=Path(tmp)
    (real/'main.swift').write_text(swift)
    path='/work/'+real.name if linux else tmp
    subprocess.run(['minis-swift-linux' if linux else 'swiftc',path+'/main.swift','-o',path+'/test'],check=True)
    cmd=['chroot',str(root),'/usr/bin/env','-i','HOME=/tmp','TMPDIR=/tmp','LD_LIBRARY_PATH=/usr/lib/swift/linux:/usr/lib/swift/host:/usr/lib'] if linux else []
    subprocess.run(cmd+[path+'/test'],check=True)
