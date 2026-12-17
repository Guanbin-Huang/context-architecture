import EventKit
import Security
import UIKit

// Mini decides which actions need reminders. This adapter writes only the private Jarvis list.
final class AppleBridge: NSObject, URLSessionTaskDelegate, @unchecked Sendable {
  static let shared = AppleBridge()
  private let base = "https://jarvis.example.invalid"
  private let store = EKEventStore()
  private let prefs = Recorder.defaults
  private var running = false, asking = false
  private var next: TimeInterval = 0
  private var activeToken = ""
  private lazy var network = URLSession(configuration: .ephemeral,delegate:self,delegateQueue:.main)
  private var token: String {
    guard let s = prefs.string(forKey:"server"),s == base || s == base + "/" else {return ""}
    return prefs.string(forKey:"token") ?? ""
  }
  func configure() {
    NotificationCenter.default.addObserver(self,selector:#selector(wake),name:UIApplication.didBecomeActiveNotification,object:nil)
    Timer.scheduledTimer(timeInterval:10,target:self,selector:#selector(run),userInfo:nil,repeats:true)
    updateLogin()
  }
  func updateLogin() {
    activeToken = token
    let key:[String:Any] = [kSecClass as String:kSecClassGenericPassword,
        kSecAttrService as String:"jarvis.share",kSecAttrAccount as String:"main",
        kSecUseDataProtectionKeychain as String:true]
    if activeToken.isEmpty {
      SecItemDelete(key as CFDictionary)
    } else {
      let change:[String:Any] = [kSecValueData as String:Data(activeToken.utf8),
                           kSecAttrAccessible as String:kSecAttrAccessibleWhenUnlockedThisDeviceOnly]
      if SecItemUpdate(key as CFDictionary,change as CFDictionary) == errSecItemNotFound {
        SecItemAdd(key.merging(change){_,b in b} as CFDictionary,nil)
      }
    }
    wake()
  }
  @objc private func wake() { next=0; run() }
  private func calendar() throws -> EKCalendar? {
    let available = store.calendars(for:.reminder)
    func iCloud(_ s:EKSource) -> Bool { s.sourceType == .calDAV && s.title.lowercased().contains("icloud") }
    if let old=prefs.string(forKey:"jarvis.list"), let found=available.first(where:{$0.calendarIdentifier==old && $0.allowsContentModifications && iCloud($0.source)}) {return found}
    guard UIApplication.shared.applicationState == .active else {return nil}
    if prefs.string(forKey:"jarvis.list") != nil {return nil}
    guard let source=store.sources.first(where:iCloud) else {return nil}
    let list=EKCalendar(for:.reminder,eventStore:store)
    list.source=source
    list.title="贾维斯"
    list.cgColor=UIColor.systemTeal.cgColor
    try store.saveCalendar(list,commit:true)
    prefs.set(list.calendarIdentifier,forKey:"jarvis.list")
    return list
  }
  @objc func run() {
    guard !running, !activeToken.isEmpty,activeToken==token,Date().timeIntervalSince1970>=next else {return}
    guard #available(iOS 17.0,*) else {return}
    let status=EKEventStore.authorizationStatus(for:.reminder)
    if status == .notDetermined {
      if !asking && UIApplication.shared.applicationState == .active {
        asking=true
        store.requestFullAccessToReminders { [weak self] _,_ in
          DispatchQueue.main.async {self?.asking=false;self?.wake()}
        }
      }
      return
    }
    guard status == .fullAccess else {return}
    next=Date().timeIntervalSince1970+8
    guard let list=try? calendar() else {return}
    running=true
    let login=activeToken
    store.fetchReminders(matching:store.predicateForReminders(in:[list])) { [weak self] found in
      DispatchQueue.main.async {
        guard let self else {return}
        guard let found, login==self.token else {self.running=false;return}
        self.send(list,found,login)
      }
    }
  }
  private struct Item:Decodable {let id:String;let title:String;let time:TimeInterval;let done:Bool}
  private struct Response:Decodable {let items:[Item]}
  private func send(_ list:EKCalendar,_ found:[EKReminder],_ login:String) {
    let prefix="jarvis-reminder:"
    var byID:[String:EKReminder]=[:]
    for r in found where r.notes?.hasPrefix(prefix)==true {
      guard let key=r.notes?.dropFirst(prefix.count).prefix(24),key.count==24,key.allSatisfy({$0.isHexDigit}) else {continue}
      byID[String(key)]=r
    }
    let recent=byID.sorted{($0.value.creationDate ?? .distantPast)>($1.value.creationDate ?? .distantPast)}.prefix(450)
    let report:[String:Any]=["delivered":recent.map{$0.key},"completed":recent.filter{$0.value.isCompleted}.map{$0.key},"delivery":"iphone","ready":true,"cloud":true]
    var req=URLRequest(url:URL(string:base+"/api/jarvis-reminders/sync")!,cachePolicy:.reloadIgnoringLocalCacheData,timeoutInterval:10)
    req.httpMethod="POST"
    req.setValue("Bearer "+login,forHTTPHeaderField:"Authorization")
    req.setValue("application/json",forHTTPHeaderField:"Content-Type")
    req.setValue("1",forHTTPHeaderField:"X-Jarvis")
    req.httpBody=try? JSONSerialization.data(withJSONObject:report)
    let existing=byID
    network.dataTask(with:req) { [weak self] data,resp,_ in
      guard let self else {return}
      defer {self.running=false}
      guard login==self.token,(resp as? HTTPURLResponse)?.statusCode==200,let data,
            let out=try? JSONDecoder().decode(Response.self,from:data) else {return}
      for item in out.items {
        do {
          if let r=existing[item.id] {
            if item.done && !r.isCompleted {r.isCompleted=true;try self.store.save(r,commit:true)}
          } else if !item.done && item.time>Date().timeIntervalSince1970 {
            let r=EKReminder(eventStore:self.store)
            r.calendar=list
            r.title=item.title
            r.notes=prefix+item.id
            let date=Date(timeIntervalSince1970:item.time)
            var calendar=Calendar(identifier:.gregorian)
            calendar.timeZone=TimeZone(identifier:"Asia/Shanghai")!
            r.dueDateComponents=calendar.dateComponents([.year,.month,.day,.hour,.minute,.second,.timeZone],from:date)
            r.addAlarm(EKAlarm(absoluteDate:date))
            try self.store.save(r,commit:true)
          }
        } catch { self.prefs.set((error as NSError).code,forKey:"jarvis.lastWriteError");break }
      }
    }.resume()
  }
  func urlSession(_ session: URLSession,task:URLSessionTask,willPerformHTTPRedirection response:HTTPURLResponse,
                  newRequest request:URLRequest,completionHandler:@escaping (URLRequest?)->Void){completionHandler(nil)}
}
