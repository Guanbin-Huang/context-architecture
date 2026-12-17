import Foundation
import WatchConnectivity

final class WatchQueue: NSObject, WCSessionDelegate {
    static let shared = WatchQueue()
    static let directory = FileManager.default.urls(for: .documentDirectory, in: .userDomainMask)[0]
    var receipt: ((Double)->Void)?
    var notify: ((Int, String) -> Void)?
    private let work = DispatchQueue(label: "Jarvis.watch.files")
    private let session = WCSession.default

    private var held=0
    private var retryDelay=[String:Int]()
    private var inFlight = Set<String>()
    private var pending = Set<String>()
    private var bad = Set<String>()
    private var seen = false
    private var nextCheck=Date.distantPast
    var canSendNow: Bool {
        session.activationState == .activated && session.isReachable
    }
    private func receivedOnPhone(_ id:String){
        guard let stamp=Double(id.prefix(13)) else{return}
        DispatchQueue.main.async {self.receipt?(stamp/1000)}
    }
    func sessionReachabilityDidChange(_ session: WCSession) {
        if canSendNow { submit() }
    }
    private func publish(){
        let count=pending.count, failures=bad.count+held
        let label = failures>0 ? "已保留 \(failures) 段异常录音" : count==0 ? (seen ? "Mini 已收到" : "轻点或互点两下") : "待同步 \(count) 段"
        DispatchQueue.main.async { self.notify?(count,label) }
    }
    func enqueue(_ file:URL) {
        work.async {
            if Date()>=self.nextCheck {
                self.nextCheck=Date().addingTimeInterval(900)
                self.submit()
            }
            self.seen=true
            let id=file.lastPathComponent
            self.pending.insert(id)
            self.publish()
            guard self.session.activationState == .activated else {return}
            guard self.canSendNow, self.inFlight.count < 3,
                  let attributes=try? file.resourceValues(forKeys:[.fileSizeKey]),
                  let length=attributes.fileSize, length>0, length<=128*1024,
                  let bytes=try? Data(contentsOf:file), bytes.count==length,
                  let packed=try? (bytes as NSData).compressed(using:.lz4),packed.length<=48*1024 else {
                self.background(file);return
            }
            var message=Data(id.utf8)
            message.append(packed as Data)
            self.inFlight.insert(id)
            let done: (Bool)->Void = { ok in
                self.work.async {
                    guard self.inFlight.remove(id) != nil, self.pending.contains(id) else {return}
                    if ok {
                        self.receivedOnPhone(id)
                        UserDefaults.standard.set(Date().timeIntervalSince1970,forKey:"forwarded."+id)
                    } else { self.background(file) }
                }
            }
            self.session.sendMessageData(message,replyHandler:{ done($0 == Data([1])) },errorHandler:{ _ in done(false) })
            self.work.asyncAfter(deadline:.now()+6){ done(false) }
        }
    }
    private func background(_ file:URL) {
        let id=file.lastPathComponent
        guard session.activationState == .activated, pending.contains(id), !bad.contains(id),
              !session.outstandingFileTransfers.contains(where:{$0.file.metadata?["id"] as? String == id}) else{return}
        #if !targetEnvironment(simulator)
        session.transferFile(file, metadata:["id":id])
        #endif
    }
    func start() {
        do { held=try Recover.partials(in:Self.directory) }
        catch { held=1 }
        session.delegate = self
        session.activate()
        submit()
    }
    func submit() {
        work.async {
            do {
                let files = try FileManager.default.contentsOfDirectory(at: Self.directory, includingPropertiesForKeys: nil)
                    .filter { $0.pathExtension == "m4a" && !$0.lastPathComponent.hasSuffix(".part.m4a") }.sorted { $0.lastPathComponent < $1.lastPathComponent }
                self.seen = !files.isEmpty
                let defaults=UserDefaults.standard
                let ids=files.map(\.lastPathComponent)
                self.pending=Set(ids.filter{!defaults.bool(forKey:"sent."+$0)})
                self.bad=Set(self.pending.filter{defaults.bool(forKey:"failed."+$0)})
                let now=Date().timeIntervalSince1970
                for file in files {
                    let id=file.lastPathComponent
                    if self.pending.contains(id), !self.inFlight.contains(id),
                       now-defaults.double(forKey:"forwarded."+id)>900 {self.background(file)}
                }
                self.publish()
            } catch {
                DispatchQueue.main.async { self.notify?(0,"无法读取录音列表") }
            }
        }
    }
    func session(_ session: WCSession, activationDidCompleteWith activationState: WCSessionActivationState, error: Error?) {
        if activationState == .activated { submit() }
    }
    func session(_ session: WCSession, didFinish fileTransfer: WCSessionFileTransfer, error: Error?) {
        guard let id=fileTransfer.file.metadata?["id"] as? String else {return}
        work.async {
            guard self.pending.contains(id) else {return}
            if error==nil {
                self.retryDelay.removeValue(forKey:id)
                UserDefaults.standard.set(Date().timeIntervalSince1970,forKey:"forwarded."+id)
                return
            }
            let delay=self.retryDelay[id] ?? 5
            self.retryDelay[id]=min(delay*2,300)
            self.work.asyncAfter(deadline:.now()+Double(delay)) {
                guard self.retryDelay[id] != nil, !self.inFlight.contains(id) else {return}
                self.background(Self.directory.appendingPathComponent(id))
            }
        }
    }
    func session(_ session: WCSession, didReceiveUserInfo userInfo: [String : Any]) {
        if let name=userInfo["failed"] as? String, name==(name as NSString).lastPathComponent {
            UserDefaults.standard.set(true,forKey:"failed."+name)
            work.async {self.bad.insert(name);self.publish()};return
        }
        guard let id = userInfo["received"] as? String, id == (id as NSString).lastPathComponent,
              FileManager.default.fileExists(atPath: Self.directory.appendingPathComponent(id).path) else { return }
        receivedOnPhone(id)
        UserDefaults.standard.set(true, forKey:"sent."+id)
        work.async {self.pending.remove(id);self.retryDelay.removeValue(forKey:id);self.bad.remove(id);self.publish()}
    }
}
