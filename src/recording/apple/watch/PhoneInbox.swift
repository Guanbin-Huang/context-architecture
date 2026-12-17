import Foundation
import UIKit
import WatchConnectivity

// The pairing conveys files, never the Mini credential. The phone is the only uploader.
final class PhoneInbox: NSObject, WCSessionDelegate, URLSessionDataDelegate, @unchecked Sendable {
    static let shared = PhoneInbox()
    static let backgroundID="org.example.jarvis.watch-inbox"
    private let dir = FileManager.default.urls(for:.applicationSupportDirectory,in:.userDomainMask)[0].appendingPathComponent("WatchInbox",isDirectory:true)
    private let work=DispatchQueue(label:"Jarvis.phone.inbox")
    private var data=[ObjectIdentifier:Data]()
    private var fastID:String?
    private var backgroundIDInProgress:String?
    private var deferred=Set<String>()
    private var foreground=false
    private let callbacks:OperationQueue = {
        let q=OperationQueue()
        q.maxConcurrentOperationCount=1
        return q
    }()
    private lazy var fast:URLSession = {
        let config=URLSessionConfiguration.ephemeral
        config.timeoutIntervalForRequest=8
        config.timeoutIntervalForResource=15
        return URLSession(configuration:config,delegate:self,delegateQueue:callbacks)
    }()
    private var processing=false
    private var retry:DispatchWorkItem?
    private var backoff:Double=10
    private lazy var network:URLSession = {
        let config=URLSessionConfiguration.background(withIdentifier:Self.backgroundID)
        config.isDiscretionary=false
        config.sessionSendsLaunchEvents=true
        config.httpMaximumConnectionsPerHost=1
        config.allowsCellularAccess=true
        return URLSession(configuration:config,delegate:self,delegateQueue:callbacks)
    }()
    var didFinish:(()->Void)?
    func start(){
        guard WCSession.isSupported() else{return}
        WCSession.default.delegate=self
        WCSession.default.activate()
        NotificationCenter.default.addObserver(self,selector:#selector(active),name:UIApplication.didBecomeActiveNotification,object:nil)
        NotificationCenter.default.addObserver(self,selector:#selector(background),name:UIApplication.willResignActiveNotification,object:nil)
        if UIApplication.shared.applicationState == .active {active()}
        pump()
    }
    func sessionDidBecomeInactive(_ session:WCSession){}
    func sessionDidDeactivate(_ session:WCSession){session.activate()}
    func session(_ session:WCSession,activationDidCompleteWith activationState:WCSessionActivationState,error:Error?){
        if activationState == .activated {pump()}
    }
    // The phone acknowledges the watch only after durable handoff. Mini's receipt is separate.
    private func accept(_ name:String, save:(URL)throws->Void) -> Bool {
        guard name.utf8.count == 17, name.hasSuffix(".m4a"),
              name.utf8.prefix(13).allSatisfy({ (48...57).contains($0) }) else {return false}
        let fm=FileManager.default
        do {
            try fm.createDirectory(at:dir,withIntermediateDirectories:true)
            for box in ["Delivered","NeedsReview"] {
                if fm.fileExists(atPath:dir.appendingPathComponent(box).appendingPathComponent(name).path) {
                    if WCSession.default.activationState == .activated {
                        WCSession.default.transferUserInfo([box=="Delivered" ? "received":"failed":name])
                    }
                    return true
                }
            }
            let target=dir.appendingPathComponent(name)
            if !fm.fileExists(atPath:target.path) { try save(target) }
            pump()
            return true
        }catch{ NSLog("Jarvis Watch: queue write failed %d",(error as NSError).code);return false }
    }
    func session(_ session:WCSession,didReceiveMessageData messageData:Data,replyHandler:@escaping (Data)->Void){
        guard messageData.count>17, messageData.count<=17+48*1024,
              let name=String(data:messageData.prefix(17),encoding:.utf8) else {replyHandler(Data([0]));return}
        work.async {
            guard let raw=try? (Data(messageData.dropFirst(17)) as NSData).decompressed(using:.lz4),
                  raw.length>0,raw.length<=128*1024 else { replyHandler(Data([0]));return }
            let ok=self.accept(name){ try (raw as Data).write(to:$0, options:.atomic) }
            replyHandler(Data([ok ? 1 : 0]))
        }
    }
    func session(_ session:WCSession,didReceive file:WCSessionFile){
        guard let name=file.metadata?["id"] as? String else{return}
        // WCSession discards its temporary file when this delegate returns.
        work.sync {
            _ = self.accept(name) {try FileManager.default.moveItem(at:file.fileURL,to:$0)}
        }
    }
    private func login()->(URL,String)?{
        let d = Recorder.defaults
        guard let server=d.string(forKey:"server"), let host=URL(string:server),host.scheme=="https",host.host != nil,
              let token=d.string(forKey:"token"),!token.isEmpty else{return nil}
        return (host,token)
    }
    @objc private func active(){ work.async { self.foreground=true; self.pump() } }
    @objc private func background(){ work.async { self.foreground=false } }
    @objc func pump(){
        work.async {
            guard !self.processing else{return}
            self.processing=true
            self.network.getAllTasks{ tasks in
                self.work.async {
                    self.processing=false
                    if let id=tasks.first?.taskDescription,FileManager.default.fileExists(atPath:self.dir.appendingPathComponent(id).path) { self.backgroundIDInProgress=id }
                    self.nextFile()
                }
            }
        }
    }
    private func nextFile(){
        guard let (server,token)=login(),let files=try? FileManager.default.contentsOfDirectory(at:dir,includingPropertiesForKeys:nil) else{return}
        var waiting=files.filter{$0.pathExtension=="m4a" && $0.lastPathComponent != fastID && $0.lastPathComponent != backgroundIDInProgress}.sorted{$0.lastPathComponent<$1.lastPathComponent}
        guard !waiting.isEmpty else{return}
        // Reserve the newest audio for the foreground. One independent background task drains older files.
        if foreground,fastID==nil,let idx=waiting.lastIndex(where:{!deferred.contains($0.lastPathComponent)}) {
            let file=waiting.remove(at:idx)
            if let job=jobFor(file,server,token,fast) {
                fastID=file.lastPathComponent
                job.resume()
            }
        }
        if backgroundIDInProgress==nil,retry==nil,let file=waiting.first,
           let job=jobFor(file,server,token,network) {
            backgroundIDInProgress=file.lastPathComponent
            job.resume()
        }
    }
    private func jobFor(_ file:URL,_ server:URL,_ token:String,_ client:URLSession)->URLSessionUploadTask? {
        let stamp=file.deletingPathExtension().lastPathComponent
        var target=URLComponents(url:server.appendingPathComponent("api/chunks"),resolvingAgainstBaseURL:false)!
        target.queryItems=[URLQueryItem(name:"device",value:"AppleWatch"),URLQueryItem(name:"start",value:stamp)]
        guard let url=target.url else{return nil}
        var req=URLRequest(url:url)
        req.httpMethod="POST"
        req.setValue("Bearer "+token,forHTTPHeaderField:"Authorization")
        req.setValue("audio/mp4",forHTTPHeaderField:"Content-Type")
        let job=client.uploadTask(with:req,fromFile:file)
        job.taskDescription=file.lastPathComponent
        return job
    }
    func urlSession(_ session:URLSession,dataTask:URLSessionDataTask,didReceive chunk:Data){
        data[ObjectIdentifier(dataTask),default:Data()].append(chunk)
    }
    func urlSession(_ session:URLSession,task:URLSessionTask,didCompleteWithError error:Error?){
        let payload=data.removeValue(forKey:ObjectIdentifier(task)) ?? Data()
        let reply=try? JSONSerialization.jsonObject(with:payload) as? [String:Any]
        let bad=UploadAnswer.of((task.response as? HTTPURLResponse)?.statusCode ?? 0,payload) == .badAudio
        let success=error==nil && (task.response as? HTTPURLResponse)?.statusCode==200 && ((reply?["seconds"] as? Double) ?? 0)>0
        work.async {
            let wasFast=session.configuration.identifier == nil
            if wasFast { self.fastID=nil } else { self.backgroundIDInProgress=nil }
            if (success||bad),let id=task.taskDescription,WCSession.default.activationState == .activated {
                do {
                    let archive=self.dir.appendingPathComponent(bad ? "NeedsReview":"Delivered",isDirectory:true)
                    try FileManager.default.createDirectory(at:archive,withIntermediateDirectories:true)
                    let saved=archive.appendingPathComponent(id)
                    let src=self.dir.appendingPathComponent(id)
                    if !FileManager.default.fileExists(atPath:saved.path){
                        try FileManager.default.moveItem(at:src,to:saved)
                    }else if FileManager.default.fileExists(atPath:src.path){
                        try FileManager.default.moveItem(at:src,to:archive.appendingPathComponent(UUID().uuidString+"-"+id))
                    }
                    WCSession.default.transferUserInfo([bad ? "failed":"received":id])
                    self.deferred.remove(id)
                    if !wasFast {self.backoff=10}
                    self.pump()
                    return
                }catch{ NSLog("Jarvis Watch: keep for retry %d",(error as NSError).code) }
            }
            if let id=task.taskDescription { self.deferred.insert(id) }
            if wasFast {
                // Preserve the file, retry with the background service even if the phone locks.
                self.pump()
                return
            }
            let item=DispatchWorkItem{self.retry=nil;self.pump()}
            self.retry=item
            self.work.asyncAfter(deadline:.now()+self.backoff,execute:item)
            self.backoff=min(self.backoff*2,600)
        }
    }
    func urlSessionDidFinishEvents(forBackgroundURLSession session:URLSession) {
        work.async { DispatchQueue.main.async {let finish=self.didFinish;self.didFinish=nil;finish?()} }
    }
}
