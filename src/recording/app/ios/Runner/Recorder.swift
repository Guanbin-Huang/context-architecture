// iOS counterpart of RecorderService.kt + Slicer: the microphone stays open under the `audio` background mode,
// the stream is cut into Ogg Opus pieces (a piece cut short by a kill still decodes) and uploaded in order.
// iOS has no START_STICKY: after a kill, the next launch uploads what was left and the owner restarts by hand.
// With the BLE recorder as the source (Ble.swift) the microphone stays off: the link makes the pieces, and it comes back
// by itself at launch, also when iOS relaunches the app in the background for the recorder.
import AVFoundation
import CoreBluetooth
import CoreLocation
import MapKit
import CryptoKit
import Flutter
import MetricKit
import UIKit

enum Recorder {
  static var slicer: Slicer?
  static var link: BleLink?  // the BLE recorder, when it is the source instead of the microphone
  static var bean: BeanLink?  // or a Feishu recorder bean (Bean.swift)
  static var nearby: Nearby?  // the add-recorder page's scan, while it is open
  static var probe: CBCentralManager?  // whether Bluetooth is on, for that page
  static var uploader: Uploader?
  static var interruptedAt: Int64?
  static var foregroundApp = true {
    didSet { if oldValue != foregroundApp { beanSlice = sliceS() } }
  }
  // The bean uses the same slice length for every frame until the
  // foreground state or the server's slice settings change.
  @Shared private static var beanSlice = 1
  static let defaults = UserDefaults(suiteName: "recorder")!
  static let dir: URL = {
    let d = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0].appendingPathComponent("chunks")
    try? FileManager.default.createDirectory(at: d, withIntermediateDirectories: true)
    return d
  }()

  static func register(_ messenger: FlutterBinaryMessenger) {
    FlutterMethodChannel(name: "live_record/recorder", binaryMessenger: messenger).setMethodCallHandler { call, result in
      let a = call.arguments as? [String: Any] ?? [:]
      switch call.method {
      case "start": result(start(a).map { FlutterError(code: "start", message: $0, details: nil) })
      case "stop": stop(); result(nil)
      case "foreground":
        let on = a["on"] as? Bool ?? true
        if on != foregroundApp { DeviceLog.app(DeviceLog.mine(), on ? "foreground" : "background", on ? "App 回到前台" : "App 进了后台") }
        foregroundApp = on
        slicer?.foreground = foregroundApp
        if foregroundApp { RecordingPlace.shared.tick() }
        if foregroundApp { slicer?.resume() }  // a recording the system stopped and did not give back (from the background iOS may refuse)
        result(nil)
      case "slices": slices(a); result(nil)
      case "status": result(status())
      case "progress":  // the device page's 0.05 s poll from the tap to the fast transfer's end: status() lists the upload queue
        let b = bean, step = b?.wifiStep
        result(["wifi": step != nil && step?["step"] as? String != "done", "wifiStep": step ?? NSNull(), "wifiNote": b?.wifiNote ?? NSNull(),
                "syncDone": b?.syncDoneKb ?? 0, "syncTotal": b?.syncTotalKb ?? 0, "sync": b?.ledger ?? NSNull()] as [String: Any])
      case "open":  // a link out of the server's pages, the privacy policy: Safari
        if let s = a["url"] as? String, let u = URL(string: s) { UIApplication.shared.open(u) }
        result(nil)
      case "version": result(DeviceLog.version)  // 我的 › 关于
      case "error":  // an error the Flutter side did not catch: its type and first frames, no message
        DeviceLog.app(DeviceLog.mine(), "app_error", "界面出错：\(a["type"] as? String ?? "?") \(a["stack"] as? String ?? "")", level: "error")
        result(nil)
      case "deviceName": result(UIDevice.current.name)  // "iPhone" since iOS 16 without the user-assigned-device-name entitlement
      case "upload": if Uploader.pending(dir) > 0 { upload() }; result(nil)
      case "account":  // settings saved (a new server or token, a scan to sign in again): the queue goes there now, a refused
        // one tries again (Uploader.haltedAt); with a recorder as the source no start would bring them
        for k in ["server", "token"] { defaults.set(a[k] as? String ?? "", forKey: k) }
        RecordingPlace.shared.accountChanged()
        RecordingObserver.shared.poll()
        if let u = uploader { u.server = a["server"] as? String ?? ""; u.token = a["token"] as? String ?? ""; u.haltedAt = 0 }
        result(nil)
      case "recorder":  // the bound BLE recorder, what it last said, and how a firmware update goes
        result(["name": defaults.string(forKey: "bleName") ?? NSNull(), "model": defaults.string(forKey: "bleModel") ?? NSNull(),
                "fw": defaults.string(forKey: "bleFw") ?? NSNull(), "dfu": Dfu.state ?? NSNull(), "kicked": defaults.bool(forKey: "bleKicked")] as [String: Any])
      case "permissions":  // what adding a recorder asks for: on iOS only Bluetooth (no notification, no battery setting)
        let ok = CBManager.authorization == .allowedAlways
        if ok && probe == nil { probe = CBCentralManager(delegate: nil, queue: nil, options: [CBCentralManagerOptionShowPowerAlertKey: false]) }
        result(["bluetooth": ok, "notifications": true, "battery": true, "bluetoothOn": probe.map { $0.state != .poweredOff } ?? true])
      case "askPermission":
        if a["which"] as? String == "bluetooth" {
          if CBManager.authorization == .notDetermined { probe = CBCentralManager(delegate: nil, queue: nil) }  // iOS asks now
          else if let u = URL(string: UIApplication.openSettingsURLString) { UIApplication.shared.open(u) }  // refused once: only Settings
        }
        result(nil)
      case "scan":  // the add-recorder page opens (true; again every 30 s: one scan goes on, keeping the names it has) or closes
        if a["on"] as? Bool != true { nearby?.stop(); nearby = nil }
        else if nearby == nil && CBManager.authorization == .allowedAlways { nearby = Nearby() }
        result(nil)
      case "nearby": result(nearby?.list() ?? [])
      case "bind":  // the recorder the person chose (address: its identifier): the link pairs with it next
        if let old = defaults.string(forKey: "bleName"), old != a["name"] as? String {
          defaults.removeObject(forKey: "hold:\(Ble.tag(old))")  // its backlog no longer comes from here (Dart: releaseHold)
        }
        RecordingPlace.shared.stop()
        defaults.set(a["name"] as? String, forKey: "bleName")
        defaults.set(a["address"] as? String, forKey: "bleId")
        defaults.set(true, forKey: "bindPending")
        defaults.set(a["force"] as? Bool ?? false, forKey: "bindForce")  // the recorder then forgets its other phones
        for k in ["bleKicked", "bleModel", "bleFw"] { defaults.removeObject(forKey: k) }
        result(nil)
      case "usbDisk":  // the connected board's card to the computer's USB, or back
        guard let l = link else { return result(FlutterError(code: "notStarted", message: nil, details: nil)) }
        l.usbDisk(a["on"] as? Bool ?? false)
        result(nil)
      case "formatCard":  // the connected board's card with no file system formatted: its answer (Ble.formatCard)
        guard let l = link else { return result(FlutterError(code: "notConnected", message: nil, details: nil)) }
        let code = (a["code"] as? NSNumber)?.int64Value ?? -1
        Thread.detachNewThread {
          let err = l.formatCard(code)
          DispatchQueue.main.async { result(err ?? FlutterError(code: "notConnected", message: nil, details: nil)) }
        }
      case "unbind":  // the recorder forgets every phone (when connected); this iPhone's keys stay (no API: Settings)
        RecordingPlace.shared.stop()
        Thread.detachNewThread {
          let name = defaults.string(forKey: "bleName")
          // first: the link must not reconnect when the recorder drops it
          for k in ["bleName", "bleId", "bleModel", "bleFw", "bindPending", "bindForce", "bleKicked"] { defaults.removeObject(forKey: k) }
          if let name {  // its backlog no longer comes from here, nor a fast transfer it was in
            for k in ["hold", "wifiAt"] { defaults.removeObject(forKey: "\(k):\(Ble.tag(name))") }
          }
          let forgot = link?.forgetAll() ?? false  // a bean is told nothing: only this phone forgets it
          if let name {
            DeviceLog.app(Ble.tag(name), "unbind", forgot ? "解除绑定：录音设备忘掉了所有手机"
              : Bean.isBean(name) ? "解除绑定：这台手机不再连这颗录音豆（豆子那边什么也不改）" : "解除绑定：录音设备没连上，只有这台手机忘掉了它")
          }
          DispatchQueue.main.async { result(forgot) }
        }
      case "listen":  // the recorder's sound played on this phone as it comes (Listen.swift), or not; off when the app leaves the front
        let on = a["on"] as? Bool ?? false
        guard let l = link else { return result(on ? FlutterError(code: "notStarted", message: nil, details: nil) : nil) }
        do { try l.listen(on); result(nil) } catch { result(FlutterError(code: "listen", message: error.localizedDescription, details: nil)) }
      case "beanWifi":  // the bean's Wi-Fi fast transfer, by hand (#431): its session takes it before the next transfer
        guard let b = bean else { return result(FlutterError(code: "notStarted", message: nil, details: nil)) }
        b.wifiWanted = true  // while the bean records BeanSync logs bean_wifi_skip and goes on over BLE
        b.wifiStep = ["step": "asked"]  // until BeanSync's loop takes it: a BLE transfer under way stops first
        let vpn = BeanWifi.vpn()  // Shadowrocket's tunnel can take the socket (11-08): say so at the tap
        let recording = b.hw["recording"] as? Bool == true
        DeviceLog.app(b.name, "bean_wifi_ask", "要 Wi-Fi 快传（手动）" + (vpn ? "；开着 VPN" : "") + (recording ? "；豆子在录音" : ""),
                      fields: ["vpn": vpn, "recording": recording])
        result(recording ? "recording" : vpn ? "vpn" : "ok")
      case "pause":  // the connected recorder keeps nothing for s seconds (0: records again)
        do {
          guard let l = link else { throw CocoaError(.featureUnsupported) }
          try l.pause(a["s"] as? Int ?? 0)
          result(nil)
        } catch { result(FlutterError(code: "notConnected", message: nil, details: nil)) }
      case "dfu":  // a package from the server for `model`: only onto a recorder that said it is that model (DfuRun.swift)
        let zip = (a["zip"] as? FlutterStandardTypedData)?.data ?? Data(), id = defaults.string(forKey: "bleId")
        if let no = Dfu.refusal(want: a["model"] as? String, model: defaults.string(forKey: "bleModel"), id: id,
                                linked: slicer != nil || link != nil || bean != nil, sha256: Dfu.sha256(zip), expected: a["sha256"] as? String,
                                version: a["version"] as? String, running: defaults.string(forKey: "bleFw")) {
          return result(FlutterError(code: no["code"] as! String, message: nil, details: no))
        }
        Dfu.log = DfuLog(device: Ble.tag(defaults.string(forKey: "bleName") ?? id!), from: defaults.string(forKey: "bleFw"),
                         to: a["version"] as? String ?? "?", bytes: zip.count, sha256: a["sha256"] as? String ?? "", battery: a["battery"] as? Int)
        do { try Dfu.start(UUID(uuidString: id!)!, zip); result(nil) }  // refusal() checked the identifier
        catch {
          Dfu.log?.fail(nil, "固件包打不开：\(error)")
          result(FlutterError(code: "zip", message: "\(error)", details: nil))
        }
      case "debug": result(debug(a))  // the debug interface (app/lib/debug_server.dart, SU-710)
      default: result(FlutterMethodNotImplemented)
      }
    }
  }

  /// The debug interface's native side: on (or off: what it asked dropped, its knobs back), the log of each call
  /// (debug_call), the events since a number (DeviceLog.tap), the bean's session (BeanDebug.snapshot), an ask of it, the
  /// fast transfer stopped, the knobs.
  static func debug(_ a: [String: Any]) -> Any? {
    switch a["action"] as? String {
    case "on":
      let on = a["on"] as? Bool == true
      DeviceLog.tap = on; BeanDebug.on = on
      if !on { BeanDebug.reset() }
      return nil
    case "log":
      let what = "\(a["method"] as? String ?? "") \(a["path"] as? String ?? "")"
      DeviceLog.app(bean?.name ?? DeviceLog.mine(), "debug_call", "调试接口：\(a["caller"] as? String ?? "?") \(what) → \(a["status"] ?? "?")",
                    fields: ["caller": a["caller"] ?? NSNull(), "method": a["method"] ?? NSNull(), "path": a["path"] ?? NSNull(),
                             "params": a["params"] ?? NSNull(), "status": a["status"] ?? NSNull(), "result": a["result"] ?? NSNull()])
      return nil
    case "events":
      let t = DeviceLog.tapped(after: a["after"] as? Int ?? 0)
      return ["next": t.next, "events": t.events]
    case "state":
      return ["bean": BeanDebug.snapshot, "flags": BeanDebug.flags, "queued": BeanDebug.queued, "phone": BeanWifi.context()]
    case "ask":
      guard bean != nil else { return ["error": "notStarted"] }
      BeanDebug.ask(a["ask"] as? [String: Any] ?? [:])
      return ["queued": BeanDebug.queued]
    case "stopWifi":
      let step = bean?.wifiStep?["step"] as? String
      return ["stopping": BeanDebug.halt(step: step), "step": step.map { $0 as Any } ?? NSNull()]
    case "flags": return BeanDebug.set(a["flags"] as? [String: Any] ?? [:])
    case "frames": return BeanDebug.framesKept
    case "wire": return BeanDebug.wireKept
    default: return ["error": "unknown"]
    }
  }

  static func status() -> [String: Any] {
    let q = Uploader.files(dir)
    let bytes = q.reduce(0) { $0 + ((try? $1.resourceValues(forKeys: [.fileSizeKey]).fileSize) ?? 0) }
    let l = link, b = bean
    return ["running": slicer != nil || l != nil || b != nil, "uploading": uploader != nil && !q.isEmpty, "files": slicer?.files ?? l?.files ?? b?.files ?? NSNull(),
            "slice": slicer?.sliceS() ?? (l != nil || b != nil ? sliceS() : nil) ?? NSNull(), "error": slicer?.error ?? NSNull(), "sent": uploader?.sent ?? NSNull(),
            "pending": q.count, "pendingBytes": bytes, "oldest": q.first.flatMap { Store.piece($0)?.start } ?? NSNull(),
            "note": uploader?.note ?? NSNull(), "interruptedAt": interruptedAt ?? NSNull(),
            "source": (slicer != nil ? "mic" : l != nil || b != nil ? "ble" : nil) ?? NSNull(), "link": l?.state ?? b?.state ?? NSNull(),
            "connected": l?.state["code"] as? String == "connected" || b?.connected == true, "tag": l?.tag ?? b?.name ?? NSNull(),
            "hw": l?.hw ?? b?.hw ?? NSNull(), "usbNote": l?.usbNote ?? NSNull(), "wifiNote": b?.wifiNote ?? NSNull(), "wifiStep": b?.wifiStep ?? NSNull(), "lastSync": l?.syncNote ?? NSNull(),
            "syncDone": l?.syncDoneKb ?? b?.syncDoneKb ?? NSNull(), "syncTotal": l?.syncTotalKb ?? b?.syncTotalKb ?? NSNull(), "syncLive": l?.syncLiveKb ?? NSNull(), "sync": l?.ledger ?? b?.ledger ?? NSNull(), "pausedUntil": l?.pausedUntil ?? NSNull(),
            "dfu": Dfu.state ?? NSNull(), "dfuBusy": Dfu.busy, "listen": l?.listening?.lines ?? NSNull()]
  }

  /// A firmware update ended (DfuRun.swift): the BLE link back at once, set up as the last start left it. The home
  /// page's ticker would start it, but iOS does not run it in the background, and nothing else wakes the app with the
  /// link down: after an update in the background, 18 min without LIVE until iOS relaunched the app. Started
  /// here, the link's connect request waits for the recorder's reboot and wakes the app for it.
  static func relink() {
    guard slicer == nil, link == nil, bean == nil, defaults.string(forKey: "source") == "ble" else { return }
    _ = start(Dictionary(uniqueKeysWithValues: ["server", "token", "device", "source", "archive", "foreground", "background"]
      .compactMap { k in defaults.object(forKey: k).map { (k, $0) } }))
  }

  /// New lengths from the server (the "slices" call, or Uploader from an upload's answer): the running slicer cuts its
  /// next piece with them, the link reads them. On the main thread.
  static func slices(_ a: [String: Any]) {
    slicer?.setSlices(fg: a["foreground"] as? Int ?? 1, bg: a["background"] as? Int ?? 20)
    for k in ["foreground", "background"] { defaults.set(a[k] as? Int ?? 20, forKey: k) }
    beanSlice = sliceS()
  }

  /// The piece length the BLE link cuts the live file into (the microphone's Slicer has its own).
  static func sliceS() -> Int { max(1, defaults.integer(forKey: foregroundApp ? "foreground" : "background")) }

  private static func start(_ a: [String: Any]) -> String? {
    if slicer != nil || link != nil || bean != nil { return nil }
    for k in ["server", "token", "device", "source"] { defaults.set(a[k] as? String ?? "", forKey: k) }
    RecordingPlace.shared.accountChanged()
    defaults.set(a["archive"] as? Bool ?? true, forKey: "archive")
    defaults.set(a["foreground"] as? Int ?? 1, forKey: "foreground")
    defaults.set(a["background"] as? Int ?? 20, forKey: "background")
    if defaults.string(forKey: "source") == "ble" {
      startLink()
    } else {
      let s = Slicer(dir: dir, fgS: a["foreground"] as? Int ?? 1, bgS: a["background"] as? Int ?? 20)
      s.foreground = foregroundApp
      do { try s.start() } catch { return "\(error)" }
      slicer = s
      Awake.hold("mic", true)  // the page is meant to be watched
    }
    interruptedAt = nil
    defaults.set(true, forKey: "active")
    defaults.removeObject(forKey: "endAt")  // a new recording carries on: no end for the last stop
    defaults.removeObject(forKey: "endDevice")
    upload()
    return nil
  }

  private static func startLink() {
    let fm = FileManager.default
    let support = fm.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
    if Bean.isBean(defaults.string(forKey: "bleName")) {  // one recorder at a time: a bean has its own link
      beanSlice = sliceS()
      bean = BeanLink(chunks: dir, state: support.appendingPathComponent("bean"), sliceS: { beanSlice }, report: { name, hw in uploader?.report(name, hw) })
      bean!.start()
      return
    }
    let docs = fm.urls(for: .documentDirectory, in: .userDomainMask)[0]  // undated audio: in the Files app, as on Android
    link = BleLink(chunks: dir, undated: docs.appendingPathComponent("undated"), mirrors: support.appendingPathComponent("recorder"),
                   sliceS: sliceS, report: { name, hw in uploader?.report(name, hw) })
    link!.start()
  }

  private static func stop() {
    RecordingPlace.shared.stop()
    defaults.set(false, forKey: "active")
    if defaults.object(forKey: "endAt") == nil {  // set already: the recording stopped earlier, at a gap (gap(from:))
      defaults.set(now(), forKey: "endAt")  // sent after the last piece, also by a later launch if this one is killed first
    }
    Awake.hold("mic", false)
    Awake.hold("bean", false)  // a fast transfer stopped with it never reaches done
    slicer?.stop(); slicer = nil
    if let l = link { defaults.set(l.tag, forKey: "endDevice"); l.stop(); link = nil }  // the end goes under the recorder's name
    if let b = bean { defaults.set(b.name, forKey: "endDevice"); b.stop(); bean = nil }
    // iOS gives about 30 s after the app leaves the screen; what is not sent by then goes on the next launch
    var task = UIBackgroundTaskIdentifier.invalid
    let release = {
      DispatchQueue.main.async {
        if task != .invalid { UIApplication.shared.endBackgroundTask(task); task = .invalid }
      }
    }
    task = UIApplication.shared.beginBackgroundTask(withName: "stop", expirationHandler: release)  // not ended on expiry = killed
    endAfterQueue(release)
  }

  /// Once every piece is up (however long that takes, across suspensions), the saved end, unless recording started
  /// or resumed meanwhile (which removes it).
  private static func endAfterQueue(_ done: @escaping () -> Void = {}) {
    Thread.detachNewThread {
      while autoreleasepool(invoking: { Uploader.pending(dir) > 0 && defaults.object(forKey: "endAt") != nil }) {  // see Uploader.main
        Thread.sleep(forTimeInterval: 0.5)
      }
      if let at = defaults.object(forKey: "endAt") as? Int64 {  // the server may close the conversation now
        uploader?.end(at, device: defaults.string(forKey: "endDevice"))
        defaults.removeObject(forKey: "endAt")
        defaults.removeObject(forKey: "endDevice")
      }
      done()
    }
  }

  /// The system stopped the recording at `at` and it could not resume: the server gets `at` as the recording's end
  /// once the pieces before it are up, so its conversation closes instead of waiting for audio that is not coming.
  static func gap(from at: Int64) {
    guard defaults.object(forKey: "endAt") == nil else { return }
    defaults.set(at, forKey: "endAt")
    endAfterQueue()
  }

  static func resumed(after at: Int64) {
    interruptedAt = at
    defaults.removeObject(forKey: "endAt")
  }

  /// At launch (AppDelegate, before any UI: iOS may be relaunching the app in the background for the BLE recorder): a
  /// piece being written when the process died still decodes up to its last page; send what is left over. The BLE link
  /// comes back by itself: the recorder records anyway, and the link is always on (Android's sticky service).
  static func launch() {
    // app/ios/e2e/run.sh: settings in the launch environment (only devicectl or a debugger sets one); null removes a key
    if let j = ProcessInfo.processInfo.environment["LR_E2E"], let d = try? JSONSerialization.jsonObject(with: Data(j.utf8)) as? [String: Any] {
      for (k, v) in d {
        let u = k.hasPrefix("flutter.") ? UserDefaults.standard : defaults  // flutter.*: the Dart side's shared_preferences
        if v is NSNull { u.removeObject(forKey: k) } else { u.set(v, forKey: k) }
      }
    }
    // app/ios/e2e/uitest.sh kill: the process ends itself after LR_E2E_KILL seconds, as when iOS ends it (not the person
    // swiping it away), to see iOS relaunch it in the background for the recorder (state restoration)
    if let s = ProcessInfo.processInfo.environment["LR_E2E_KILL"].flatMap(Double.init) {
      DispatchQueue.main.asyncAfter(deadline: .now() + s) { kill(getpid(), SIGKILL) }
    }
    RecordingPlace.shared.accountChanged()
    DeviceLog.start(dir: dir.deletingLastPathComponent(), prefs: defaults)
    foregroundApp = UIApplication.shared.applicationState != .background
    // what the app says of itself: this launch (in the background: iOS brought it back for the
    // recorder, state restoration: BleLink's restore event says what it kept), how its processes ended and crashed
    // (MetricKit, a day later), what it may do
    DeviceLog.app(DeviceLog.mine(), "launch", foregroundApp ? "App 启动" : "App 启动（在后台被系统拉起）")
    MXMetricManager.shared.add(Metrics.shared)
    permissions(UIApplication.shared.backgroundRefreshStatus)
    let fm = FileManager.default
    var last: Int64 = 0
    for f in (try? fm.contentsOfDirectory(at: dir, includingPropertiesForKeys: [.contentModificationDateKey])) ?? [] {
      let m = (try? f.resourceValues(forKeys: [.contentModificationDateKey]).contentModificationDate).map { Int64($0.timeIntervalSince1970 * 1000) } ?? 0
      last = max(last, m)
      if f.lastPathComponent.contains(".part.") {  // no sample count: <start>_g<dB>.ogg (or <start>.aac from the app before)
        try? fm.moveItem(at: f, to: dir.appendingPathComponent(f.lastPathComponent.replacingOccurrences(of: ".part.", with: ".")))
      }
    }
    if defaults.bool(forKey: "active") && defaults.string(forKey: "source") == "ble" {
      startLink()
      upload()
      return
    }
    guard defaults.bool(forKey: "active") || Uploader.pending(dir) > 0 || defaults.object(forKey: "endAt") != nil else { return }
    let killed = defaults.bool(forKey: "active")
    defaults.set(false, forKey: "active")
    upload()
    if killed {
      uploader?.note = ["code": "killed", "count": Uploader.pending(dir)]
      DeviceLog.app(DeviceLog.mine(), "killed", "上次用手机麦克风录音时被系统终止，没有自动恢复", level: "warn")
      if last > 0 { defaults.set(last, forKey: "endAt") }  // close the conversation the kill left open
    }
    endAfterQueue()  // unless a new recording takes over first
  }

  /// One uploader for the queue directory; a new start only refreshes its settings, so no piece goes twice.
  private static func upload() {
    let archive = defaults.bool(forKey: "archive")
      ? FileManager.default.urls(for: .documentDirectory, in: .userDomainMask)[0].appendingPathComponent("recordings") : nil
    let u = uploader ?? Uploader(dir: dir)
    u.server = defaults.string(forKey: "server") ?? ""
    u.token = defaults.string(forKey: "token") ?? ""
    u.device = defaults.string(forKey: "device") ?? "phone"
    u.archive = archive
    u.haltedAt = 0  // a start tries a refused queue again, with the server and token it brings
    if uploader == nil { uploader = u; u.start() }
  }

  static func now() -> Int64 { Int64(Date().timeIntervalSince1970 * 1000) }

  /// Where the server's finalization waits for a recorder's backlog (BleLink.holdAhead), nil: it does not.
  static func hold(_ tag: String) -> Int64? { (defaults.object(forKey: "hold:\(tag)") as? NSNumber)?.int64Value }
  /// Where a bean's latest live transfer began (BeanIo.liveFrom), nil: none yet.
  static func liveFrom(_ tag: String) -> Int64? { (defaults.object(forKey: "live:\(tag)") as? NSNumber)?.int64Value }

  /// The phone, for the status sent with its recorder's: this build, the system, the model identifier
  /// (iPhone18,1; never the name the person gave the phone), its battery and whether it saves power or runs hot (iOS
  /// slows or ends apps then), and this app's memory. Off the main thread (UIDevice is read on it).
  static func phone() -> [String: Any] {
    var u = utsname()
    uname(&u)
    let machine = withUnsafeBytes(of: &u.machine) { String(decoding: $0.prefix { $0 != 0 }, as: UTF8.self) }
    let (level, battery) = DispatchQueue.main.sync {
      UIDevice.current.isBatteryMonitoringEnabled = true
      permissions(UIApplication.shared.backgroundRefreshStatus)  // with each status: a change while the app runs
      return (UIDevice.current.batteryLevel, UIDevice.current.batteryState)
    }
    let p = ProcessInfo.processInfo, v = p.operatingSystemVersion
    return ["app": DeviceLog.version, "os": "iOS \(v.majorVersion).\(v.minorVersion).\(v.patchVersion)", "phone": machine,
            "phone_battery": level >= 0 ? Int((level * 100).rounded()) : NSNull(),
            "phone_charging": battery == .unknown ? NSNull() : battery != .unplugged, "app_mb": footprintMB()].merging(heat()) { $1 }
  }

  /// Whether the phone saves power or runs hot: ProcessInfo's, any thread, not the main one's.
  static func heat() -> [String: Any] {
    let p = ProcessInfo.processInfo
    return ["low_power": p.isLowPowerModeEnabled, "thermal": ["nominal", "fair", "serious", "critical"][min(p.thermalState.rawValue, 3)]]
  }

  /// What the app may do, logged when it changes and the first time: Bluetooth, without which nothing connects;
  /// background app refresh (also off in Low Power Mode). On the main thread.
  static func permissions(_ refresh: UIBackgroundRefreshStatus) {
    let ble = CBManager.authorization
    let line = [ble == .allowedAlways ? "蓝牙权限 有" : ble == .notDetermined ? "蓝牙权限 还没问" : "蓝牙权限 无",
                refresh == .available ? "后台刷新 开" : "后台刷新 关"].joined(separator: " · ")
    guard line != defaults.string(forKey: "perms") else { return }
    defaults.set(line, forKey: "perms")
    DeviceLog.app(DeviceLog.mine(), "permissions", "权限：\(line)", level: ble == .allowedAlways ? nil : "warn")
  }

  /// This process's memory as iOS counts it against the app's limit (phys_footprint), in MB.
  static func footprintMB() -> Int {
    var info = task_vm_info_data_t()
    var n = mach_msg_type_number_t(MemoryLayout<task_vm_info_data_t>.size / MemoryLayout<natural_t>.size)
    let kr = withUnsafeMutablePointer(to: &info) {
      $0.withMemoryRebound(to: integer_t.self, capacity: Int(n)) { task_info(mach_task_self_, task_flavor_t(TASK_VM_INFO), $0, &n) }
    }
    return kr == KERN_SUCCESS ? Int(info.phys_footprint >> 20) : -1
  }

  static func clock(_ ms: Int64) -> String {
    let f = DateFormatter()
    f.dateFormat = "HH:mm:ss"
    return f.string(from: Date(timeIntervalSince1970: Double(ms) / 1000))
  }
}

/// The input node's stream, resampled to 16 kHz mono and encoded as Ogg Opus pieces (OggOpus.swift) whose length
/// follows the app state, each named by the wall time of its first sample and its sample count. A run is one
/// encoder over continuous audio; an interruption (a call), a route change (AirPods) or a media services reset ends
/// it, and the next run re-anchors the wall time. Everything that starts or stops the engine runs on the main
/// thread; the run and the files belong to `q`.
final class Slicer {
  var foreground = true
  private(set) var files = 0
  private(set) var error: Any?  // a code the app words (recorder_status.dart), or the system's own message
  private let dir: URL
  private var fgS: Int, bgS: Int  // set on q
  private var engine = AVAudioEngine()  // new after a media services reset
  private let out = AVAudioFormat(commonFormat: .pcmFormatFloat32, sampleRate: OpusPieces.rate, channels: 1, interleaved: false)!
  private let q = DispatchQueue(label: "slicer")  // owns run, anchorMs, fileSlice
  private var run: OpusPieces?
  private var anchorMs: Int64 = 0, fileSlice = 0
  private var gapFrom: Int64?  // main: the system stopped the recording at this time and it has not resumed yet
  private var observers: [NSObjectProtocol] = []
  // What the server's timeline says of this recording, as device-log events of the phone's audio name:
  // why it heard nothing (mic_lost, its reason, then mic_back), and when the phone played media aloud (media_on/off)
  private let device = Recorder.defaults.string(forKey: "device") ?? "phone"  // the pieces' device (Recorder.upload)
  private var lost: String?  // main: the reason of the mic_lost sent, until its mic_back
  private var aloud = false  // q: media_on sent, until its media_off
  private var mediaTimer: DispatchSourceTimer?  // q

  init(dir: URL, fgS: Int, bgS: Int) { self.dir = dir; self.fgS = fgS; self.bgS = bgS }

  func sliceS() -> Int { foreground ? fgS : bgS }

  func setSlices(fg: Int, bg: Int) { q.async { self.fgS = fg; self.bgS = bg } }

  func start() throws {
    try activate()
    try restart()
    watchMedia()
    let nc = NotificationCenter.default, session = AVAudioSession.sharedInstance()
    observers = [
      nc.addObserver(forName: AVAudioSession.interruptionNotification, object: session, queue: .main) { [weak self] n in
        guard let self, let raw = n.userInfo?[AVAudioSessionInterruptionTypeKey] as? UInt else { return }
        // ended: resume whether or not it says shouldResume. It may never come; then the app coming to the front resumes
        if AVAudioSession.InterruptionType(rawValue: raw) == .began {
          self.pause()
          // a call, or another app (or Siri) took the microphone: iOS says neither which nor whose. CallKit's
          // CXCallObserver would tell a call, but the App Store in China refuses apps that link CallKit
          self.lose("interrupted")
        } else { self.resume() }
      },
      // the output moved (headphones in or out): whether media is aloud may have changed with it
      nc.addObserver(forName: AVAudioSession.routeChangeNotification, object: session, queue: nil) { [weak self] _ in
        self?.q.async { self?.checkMedia() }
      },
      nc.addObserver(forName: AVAudioSession.mediaServicesWereResetNotification, object: session, queue: .main) { [weak self] _ in
        guard let self else { return }
        self.pause()
        self.engine = AVAudioEngine()  // every audio object of before is dead; the session is set up again in resume
        self.resume()
      },
      nc.addObserver(forName: .AVAudioEngineConfigurationChange, object: nil, queue: .main) { [weak self] n in
        guard let self, n.object as AnyObject === self.engine, self.gapFrom == nil else { return }
        do { try self.restart() } catch { self.pause(); self.failed("routeFailed", error) }
      },
    ]
  }

  func stop() {
    observers.forEach(NotificationCenter.default.removeObserver)
    q.sync {
      mediaTimer?.cancel()
      mediaTimer = nil
      if aloud { aloud = false; DeviceLog.app(device, "media_off", "停止录音，不再看手机外放") }
    }
    if lost != nil { lost = nil; DeviceLog.app(device, "mic_back", "停止录音") }
    engine.inputNode.removeTap(onBus: 0)
    engine.stop()
    q.sync { finishRun() }
    try? AVAudioSession.sharedInstance().setActive(false, options: .notifyOthersOnDeactivation)
  }

  /// Mixable, so playing a video or a podcast neither silences it nor interrupts the recording (.record did both);
  /// recording is passive and leaves the output where the user has it: .allowBluetoothA2DP keeps AirPods available as
  /// an output (playAndRecord hides them otherwise; A2DP is output only). No .allowBluetooth: the input would move to
  /// the AirPods' call microphone. No .defaultToSpeaker: it would force the sound off headphones. .measurement: no
  /// voice processing.
  private func activate() throws {
    let session = AVAudioSession.sharedInstance()
    try session.setCategory(.playAndRecord, mode: .measurement, options: [.mixWithOthers, .allowBluetoothA2DP])
    if #available(iOS 14.5, *) { try session.setPrefersNoInterruptionsFromSystemAlerts(true) }  // a call as a banner: only answering it interrupts
    try session.setActive(true)
  }

  /// The system took the microphone: the piece being written ends here and the gap starts.
  private func pause() {
    if gapFrom == nil { gapFrom = Recorder.now() }
    error = ["code": "interrupted", "at": gapFrom!]
    q.sync { finishRun() }
  }

  /// Records again after a pause (interruption over, media services back, the app back in front). iOS may refuse
  /// to start recording from the background: then the gap stays open, the page says since when and the server
  /// gets its start as the end of the recording, and the next try is when the app comes to the front.
  func resume() {
    guard let from = gapFrom else { return }
    do {
      try activate()
      try restart()
      gapFrom = nil
      error = nil
      Recorder.resumed(after: from)
      if lost != nil { lost = nil; DeviceLog.app(device, "mic_back", "手机麦克风接着录了") }
    } catch { failed("resumeFailed", error) }
  }

  private func failed(_ code: String, _ e: Error) {
    error = ["code": code, "at": gapFrom ?? Recorder.now(), "detail": e.localizedDescription]
    lose(code == "routeFailed" ? "route" : "system")  // resumeFailed after an interruption: its reason stays
    Recorder.gap(from: gapFrom ?? Recorder.now())
  }

  /// The microphone heard nothing from now: why (interrupted, route, system), once until it records again.
  private func lose(_ reason: String) {
    if lost != nil { return }
    lost = reason
    let why = ["interrupted": "通话中，或麦克风被其他 App 或 Siri 占用", "route": "麦克风切换后没能接着录"][reason] ?? "系统暂停了录音"
    DeviceLog.app(device, "mic_lost", "手机麦克风没在录：\(why)", level: "warn", fields: ["reason": reason])
  }

  /// Every 2 s while recording: another app plays music or video (not mixable: secondaryAudioShouldBeSilencedHint, so
  /// not navigation prompts or a silent keep-alive) and not into headphones or another room's speaker (the microphone
  /// hears it). A Bluetooth speaker, CarPlay, AirPlay and HDMI count as headphones: no telling where they play, and
  /// leaving media unmarked costs less than marking people as media. Not while interrupted (a call is on the receiver).
  private func watchMedia() {
    let t = DispatchSource.makeTimerSource(queue: q)
    t.schedule(deadline: .now() + 2, repeating: 2, leeway: .seconds(1))
    t.setEventHandler { [weak self] in self?.checkMedia() }
    t.resume()
    q.sync { mediaTimer = t }
  }

  private static let quiet: Set<AVAudioSession.Port> = [.headphones, .bluetoothA2DP, .bluetoothHFP, .bluetoothLE, .usbAudio, .carAudio, .airPlay, .HDMI]

  private func checkMedia() {  // on q
    let s = AVAudioSession.sharedInstance()
    if run == nil { return }  // interrupted, or between runs: keep what was said
    let now = s.secondaryAudioShouldBeSilencedHint && !s.currentRoute.outputs.contains { Slicer.quiet.contains($0.portType) }
    if now == aloud || mediaTimer == nil { return }
    aloud = now
    DeviceLog.app(device, now ? "media_on" : "media_off", now ? "手机在外放音乐或视频" : "手机停止外放")
  }

  /// (Re)attach the tap with the input's current format and start a new run at the current wall time. Each tap
  /// has its own resampler and run, so a buffer of the old tap still on its way cannot reach the new ones.
  private func restart() throws {
    let input = engine.inputNode
    input.removeTap(onBus: 0)
    engine.stop()
    let format = input.outputFormat(forBus: 0)
    guard let resampler = AVAudioConverter(from: format, to: out) else { throw NSError(domain: "Slicer", code: 1, userInfo: [NSLocalizedDescriptionKey: "no input (\(format))"]) }
    let run = try q.sync { () throws -> OpusPieces in
      finishRun()
      anchorMs = Recorder.now()
      let r = try OpusPieces(open: { [unowned self] first in
        fileSlice = sliceS()
        return dir.appendingPathComponent(String(format: "%lld_g%g.part.ogg", anchorMs + first * 1000 / Int64(OpusPieces.rate), Capture.gainDb))
      }, full: { [unowned self] n in  // the slice length is up, or the state changed to a shorter slice that is already over
        let sr = Int64(OpusPieces.rate), state = sliceS()
        return n >= Int64(fileSlice) * sr || (state < fileSlice && n >= Int64(state) * sr)
      }, closed: { [unowned self] url, _, n in  // <start>_g<dB>.part.ogg becomes <start>_g<dB>_<n>.ogg (Store.piece)
        try? FileManager.default.moveItem(at: url, to: url.deletingLastPathComponent().appendingPathComponent(url.lastPathComponent.replacingOccurrences(of: ".part.ogg", with: "_\(n).ogg")))
        files += 1
      })
      self.run = r
      return r
    }
    input.installTap(onBus: 0, bufferSize: 4096, format: format) { [weak self] buf, _ in self?.convert(buf, resampler, run) }
    logCapture()
    engine.prepare()
    try engine.start()
  }

  /// How this run captures, in the device log when a value changed (also across runs and launches: DeviceLog.appChanged):
  /// the app's gain, the session mode and the system's own input gain (whether iOS lets it be set: level calibration,
  /// 11-19 E5). Records only.
  private func logCapture() {
    let s = AVAudioSession.sharedInstance()
    let f: [String: Any] = ["capture_gain_db": Capture.gainDb, "session_mode": s.mode.rawValue, "input_gain": s.inputGain,
                            "input_gain_settable": s.isInputGainSettable]
    DeviceLog.appChanged(device, "capture", String(format: "采集：App 增益 %+g dB · %@ · 系统输入增益 %.2f（%@）", Capture.gainDb,
                                                   s.mode.rawValue, s.inputGain, s.isInputGainSettable ? "可调" : "不可调"), fields: f)
  }

  private func convert(_ buf: AVAudioPCMBuffer, _ resampler: AVAudioConverter, _ run: OpusPieces) {
    guard let o = AVAudioPCMBuffer(pcmFormat: out, frameCapacity: AVAudioFrameCount(Double(buf.frameLength) * out.sampleRate / buf.format.sampleRate) + 16)
    else { return }
    var fed = false, err: NSError?
    resampler.convert(to: o, error: &err) { _, status in
      if fed { status.pointee = .noDataNow; return nil }
      fed = true; status.pointee = .haveData; return buf
    }
    if let err { error = "\(err)"; return }
    guard o.frameLength > 0 else { return }
    Capture.louder(UnsafeMutableBufferPointer(start: o.floatChannelData![0], count: Int(o.frameLength)))
    q.async { do { try run.write(o) } catch { self.error = "\(error)" } }
  }

  private func finishRun() {  // on q
    do { try run?.finish() } catch { self.error = "\(error)" }
    run = nil
  }
}

/// Uploads the .ogg files (.aac from the app before) in start order; a file is archived or deleted once the server has it,
/// so the directory is the offline queue. What an answer means is UploadAnswer (Store.swift): a 5xx or no answer is tried
/// again, forever; a piece the server says it cannot decode leaves the queue; any other 4xx stops the uploads with the
/// queue kept (haltedAt). The BLE recorder's back-to-back pieces waiting together go
/// as one request, as on Android (each is a whole Ogg stream, so their bytes in a row decode as one): with 1 s pieces
/// one request per piece cannot keep up when a request takes over a second.
final class Uploader: Thread {
  var server = "", token = "", device = "phone", archive: URL?
  private(set) var sent = 0
  var note: [String: Any]?  // a code the app words (recorder_status.dart)
  private let dir: URL
  @Shared private var fails = 0      // in a row, and since when (unix ms)
  private var failedAt: Int64 = 0
  @Shared private var okAt: Int64 = 0  // the last upload the server took (unix ms; 0: none since the launch)
  /// When an answer no retry fixes came (UploadAnswer .auth, .refused; unix ms, 0: none): nothing goes up, the queue
  /// stays, until settings saved in the app or a start clear it (Recorder "account", Recorder.upload, with the server and
  /// token they bring), or UploadAnswer.haltMs on, when it tries once more.
  @Shared var haltedAt: Int64 = 0

  init(dir: URL) { self.dir = dir }

  /// The latest upload's answer said the live page is open (slice.watched): until a minute after it, for BeanSync
  /// (BeanLink.watched()); monotonic ms that go on while the phone sleeps (systemUptime does not).
  @Shared static var watchedUntil: Int64 = 0
  static func monoMs() -> Int64 { Int64(clock_gettime_nsec_np(CLOCK_MONOTONIC) / 1_000_000) }

  /// The first pieces of the queue of one BLE recorder that follow each other (a stop or a kill leaves a gap), at most
  /// 30: one request, one stretch from its first piece's start. Following means later: with what is said now first,
  /// the backlog after it is older and goes on its own. The microphone's go one at a time, each with its n.
  private func batch(_ q: [URL]) -> [URL] {
    guard let d = Store.piece(q[0])?.device else { return [q[0]] }
    var out = [q[0]]
    for f in q.dropFirst() {
      guard out.count < 30, let p = Store.piece(f), p.device == d, (1...1500).contains(p.start - Store.piece(out.last!)!.start) else { break }
      out.append(f)
    }
    return out
  }

  static func files(_ dir: URL) -> [URL] {
    ((try? FileManager.default.contentsOfDirectory(at: dir, includingPropertiesForKeys: nil)) ?? [])
      .compactMap { f in Store.piece(f).map { (f, $0.start) } }
      .sorted { $0.1 < $1.1 }.map { $0.0 }
  }

  static func pending(_ dir: URL) -> Int { files(dir).count }

  /// A pool per pass: this thread never ends, and what Foundation autoreleases on it (the directory listed every second,
  /// each batch read) would otherwise stay for good.
  override func main() { while true { autoreleasepool(invoking: pass) } }

  private func pass() {
    if UploadAnswer.waits(haltedAt: haltedAt, now: Recorder.now(), beanWifi: UploadPath.device != nil) { Thread.sleep(forTimeInterval: 2); return }
    // a recorder's pieces from its hold (a bean's: its live transfer) on go first: what is said now, ahead of a
    // backlog read off its card or left by an outage (11-20: after a Wi-Fi fast transfer the live page waited 4 min)
    let all = Uploader.files(dir), ahead = { (f: URL) in
      Store.piece(f).map { p in p.device.flatMap { Recorder.hold($0) ?? Recorder.liveFrom($0) }.map { p.start >= $0 } ?? false } ?? false
    }
    let q = all.filter(ahead) + all.filter { !ahead($0) }
    ends(q)
    guard let f = q.first, let p = Store.piece(f) else { Thread.sleep(forTimeInterval: 1); return }
    let b = batch(q)
    // the hold with every upload while there is one: the server lets go when an upload comes without it
    let hold = p.device.flatMap(Recorder.hold).map { "&hold=\($0)" } ?? ""
    do {
      var got: Data?
      let code = try post("\(server)/api/chunks?device=\(enc(p.device ?? device))&start=\(p.start)" + (p.n.map { "&n=\($0)" } ?? "") + hold
                          + (p.gainDb.map { String(format: "&capture_gain_db=%g", $0) } ?? ""),
                          try b.reduce(Data()) { $0 + (try Data(contentsOf: $1)) }, f.pathExtension == "ogg" ? "audio/ogg" : "audio/aac",
                          reply: { got = $0 })
      let answer = UploadAnswer.of(code, got)
      if answer == .ok, let got { Uploader.slices(got) }
      switch answer {
      case .ok:
        b.forEach(keep); sent += b.count; note = nil
        okAt = Recorder.now()
        if fails > 0 {
          let s = (okAt - failedAt) / 1000
          DeviceLog.app(p.device ?? device, "upload_ok", "上传恢复（之前连续失败 \(fails) 次，\(s < 120 ? "\(s) 秒" : "\(s / 60) 分钟")）",
                        fields: ["fails": fails, "ms": okAt - failedAt])
        }
        fails = 0
      case .badAudio:  // the server keeps the bytes (recordings/rejected/); this phone says it lost them
        let bytes = b.reduce(0) { $0 + ((try? $1.resourceValues(forKeys: [.fileSizeKey]).fileSize) ?? 0) }
        DeviceLog.app(p.device ?? device, "upload_rejected", "服务端无法解码 \(b.count) 块（起于 \(Recorder.clock(p.start))，\(bytes / 1024) KB），已丢弃",
                      level: "error", fields: ["start": p.start, "pieces": b.count, "bytes": bytes])
        // a bean's file with these in it stays on the bean (BeanSync.confirmed): said before they leave the queue
        if let d = p.device {
          let k = "refused:\(d)", u = Recorder.defaults
          u.set(Array(Set((u.stringArray(forKey: k) ?? []) + b.compactMap { Store.piece($0).map { "\($0.start)" } })), forKey: k)
        }
        b.forEach { try? FileManager.default.removeItem(at: $0) }; note = ["code": "rejected"]
      case .auth, .refused:  // not the server's "not audio": a proxy's, a token's; the pieces stay
        haltedAt = Recorder.now()
        let n = Uploader.pending(dir)
        DeviceLog.app(p.device ?? device, "upload_refused", "上传被拒绝（HTTP \(code)），暂停上传，\(n) 块留在手机上；保存设置后马上再试，否则 30 分钟后再试",
                      level: "error", fields: ["code": code, "pieces": n])
        note = ["code": answer == .auth ? "uploadUnauthorized" : "uploadRefused", "detail": "HTTP \(code)"]
      case .retry: throw URLError(.badServerResponse, userInfo: [NSLocalizedDescriptionKey: "HTTP \(code)"])
      }
    } catch {
      fails += 1
      if fails == 1 {
        failedAt = Recorder.now()
        DeviceLog.app(p.device ?? device, "upload_fail", "上传失败：\(DeviceLog.why(error, server: server))", level: "error")
      }
      note = ["code": "uploadFailed", "detail": error.localizedDescription]
      Thread.sleep(forTimeInterval: 5 * Double(min(fails, 6)))
    }
  }

  /// The piece lengths in the server's answer to an upload (`slice`, shorter while the live page is open; iOS cuts only
  /// by foreground and background): from here because Dart, which asks /api/client-config, does not run in the
  /// background.
  private static func slices(_ reply: Data) {
    let d = Recorder.defaults
    guard let s = (try? JSONSerialization.jsonObject(with: reply) as? [String: Any])?["slice"] as? [String: Any] else { return }
    watchedUntil = Store.watchedUntil(s, now: monoMs())
    guard let fg = s["foreground"] as? Int, let bg = s["background"] as? Int, min(fg, bg) >= 1,
          fg != d.integer(forKey: "foreground") || bg != d.integer(forKey: "background") else { return }  // on a change only: an answer a second
    NSLog("live-record slices from the server: fg=%d bg=%d", fg, bg)
    DispatchQueue.main.async { Recorder.slices(s) }
  }

  /// True: the server took it.
  @discardableResult func end(_ atMs: Int64, device ble: String? = nil) -> Bool {
    do {
      let code = try post("\(server)/api/chunks/end?device=\(enc(ble ?? device))&t=\(atMs)", Data(), nil)
      if code != 200 { note = ["code": "endFailed", "detail": "HTTP \(code)"] }
      return code == 200
    } catch { note = ["code": "endFailed", "detail": error.localizedDescription]; return false }
  }

  /// GET /api/coverage (BeanSync.cover()): the device's first bind and the spans [from, to) of it the server has; nil
  /// unless the server answered it (offline, an older server's 404).
  func coverage(_ device: String, _ since: Int64, _ until: Int64) -> (bind: Int64, spans: [(Int64, Int64)])? {
    guard let u = URL(string: "\(server)/api/coverage?device=\(enc(device))&since=\(since)&until=\(until)") else { return nil }
    var r = URLRequest(url: u, timeoutInterval: 10)
    r.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization")
    var code = 0, got: Data?
    let done = DispatchSemaphore(value: 0)
    Uploader.session.dataTask(with: r) { data, resp, _ in code = (resp as? HTTPURLResponse)?.statusCode ?? 0; got = data; done.signal() }.resume()
    done.wait()
    guard code == 200, let o = got.flatMap({ try? JSONSerialization.jsonObject(with: $0) as? [String: Any] }),
          let bind = (o["first_bind"] as? NSNumber)?.int64Value, let spans = o["spans"] as? [[NSNumber]] else { return nil }
    return (bind, spans.compactMap { $0.count == 2 ? ($0[0].int64Value, $0[1].int64Value) : nil })
  }

  /// A bean's recording end (`end:<device>`, BeanLink: the bean stopped and all of it is up): told once none of its
  /// pieces is left, again until the server takes it, as on Android (10-25: a bean's end never reached the server).
  private func ends(_ q: [URL]) {
    let d = Recorder.defaults
    for k in d.dictionaryRepresentation().keys where k.hasPrefix("end:") {
      let device = String(k.dropFirst(4)), at = (d.object(forKey: k) as? NSNumber)?.int64Value ?? 0
      let left = q.compactMap { Store.piece($0) }.filter { $0.device == device }.map(\.start)
      if left.contains(where: { $0 >= at }) { d.removeObject(forKey: k); continue }  // recording again: no end
      if !left.isEmpty || Recorder.now() < endDue[k] ?? 0 { continue }
      if end(at, device: device) { endDue[k] = nil; if (d.object(forKey: k) as? NSNumber)?.int64Value == at { d.removeObject(forKey: k) } }
      else { endDue[k] = Recorder.now() + 5000 }  // the pieces meanwhile go on
    }
  }
  private var endDue: [String: Int64] = [:]  // an end that failed: not tried again before (this thread only)

  /// What the phone last read from its BLE recorder, for the server's progress page, with the phone's own state and this
  /// recorder's upload queue; best effort, off this thread.
  func report(_ device: String, _ hw: [String: Any]) {
    Thread.detachNewThread { [self] in
      let body = hw.merging(Recorder.phone()) { a, _ in a }.merging(queued(device)) { a, _ in a }
      _ = try? post("\(server)/api/device-status?device=\(enc(device))", (try? JSONSerialization.data(withJSONObject: body)) ?? Data(), "application/json")
    }
  }

  /// `device`'s pieces waiting (how many, KB, the oldest's age in s) and how uploads go: failures in a row, s since the
  /// last one the server took (nil: none since the launch).
  func queued(_ device: String) -> [String: Any] {
    let q = Uploader.files(dir).filter { Store.piece($0)?.device == device }, now = Recorder.now()
    let bytes = q.reduce(0) { $0 + ((try? $1.resourceValues(forKeys: [.fileSizeKey]).fileSize) ?? 0) }
    return ["queue_n": q.count, "queue_kb": bytes / 1024, "queue_age_s": q.first.flatMap { Store.piece($0).map { (now - $0.start) / 1000 } } ?? NSNull(),
            "upload_fails": fails, "upload_ok_s": okAt > 0 ? (now - okAt) / 1000 : NSNull()]
  }

  private func keep(_ f: URL) {
    let fm = FileManager.default
    guard let archive else { try? fm.removeItem(at: f); return }
    let fmt = DateFormatter()
    fmt.locale = Locale(identifier: "en_US_POSIX"); fmt.dateFormat = "yyyy-MM-dd"
    let day = archive.appendingPathComponent(fmt.string(from: Date(timeIntervalSince1970: Double(Store.piece(f)!.start) / 1000)))
    do {
      try fm.createDirectory(at: day, withIntermediateDirectories: true)
      try? fm.removeItem(at: day.appendingPathComponent(f.lastPathComponent))
      try fm.moveItem(at: f, to: day.appendingPathComponent(f.lastPathComponent))
    } catch { note = ["code": "archiveFailed", "detail": error.localizedDescription]; try? fm.removeItem(at: f) }
  }

  /// No URL cache: the shared session's kept ~25 KB for every new URL, and each upload's has its piece's start in it
  /// (memory grew with the audio sent, 10-28).
  private static let session: URLSession = {
    let c = URLSessionConfiguration.default
    c.urlCache = nil
    return URLSession(configuration: c)
  }()

  /// `reply` gets the body of a 2xx answer.
  private func post(_ url: String, _ body: Data, _ type: String?, reply: (Data) -> Void = { _ in }) throws -> Int {
    guard let u = URL(string: url) else { throw URLError(.badURL) }
    var r = URLRequest(url: u, timeoutInterval: 60)
    r.httpMethod = "POST"
    r.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization")
    if let type { r.setValue(type, forHTTPHeaderField: "Content-Type") }
    // the request finishes even if iOS would suspend the app meanwhile (the BLE link keeps it awake only while the
    // recorder sends): up to the ~30 s iOS gives
    var task = UIBackgroundTaskIdentifier.invalid
    let release = { DispatchQueue.main.async { if task != .invalid { UIApplication.shared.endBackgroundTask(task); task = .invalid } } }
    task = UIApplication.shared.beginBackgroundTask(withName: "upload", expirationHandler: release)  // not ended on expiry = killed
    defer { release() }
    var code = 0, err: Error?, got: Data?
    let done = DispatchSemaphore(value: 0)
    Uploader.session.uploadTask(with: r, from: body) { data, resp, e in
      code = (resp as? HTTPURLResponse)?.statusCode ?? 0; got = data; err = e; done.signal()
    }.resume()
    done.wait()
    if let err { throw err }
    if let got { reply(got) }  // whatever the code: the upload reads a 400's detail (UploadAnswer)
    return code
  }

  private func enc(_ s: String) -> String { s.addingPercentEncoding(withAllowedCharacters: .alphanumerics) ?? s }
}

/// What iOS reports of the app afterwards (MetricKit): every day how its processes ended in front and in
/// the background (the memory limit, memory pressure, the watchdog, a crash...), and on the next launch each crash (its
/// kind, the reason iOS gave, the first frames as binary+offset), hang, CPU or disk-write overrun. No data.
final class Metrics: NSObject, MXMetricManagerSubscriber {
  static let shared = Metrics()

  func didReceive(_ payloads: [MXMetricPayload]) {
    for p in payloads {
      guard let x = p.applicationExitMetrics else { continue }
      let f = x.foregroundExitData, b = x.backgroundExitData
      let fg = ["正常": f.cumulativeNormalAppExitCount, "内存超限": f.cumulativeMemoryResourceLimitExitCount, "看门狗": f.cumulativeAppWatchdogExitCount,
                "非法访问": f.cumulativeBadAccessExitCount, "非法指令": f.cumulativeIllegalInstructionExitCount, "异常": f.cumulativeAbnormalExitCount]
      let bg = ["正常": b.cumulativeNormalAppExitCount, "内存超限": b.cumulativeMemoryResourceLimitExitCount, "内存紧张": b.cumulativeMemoryPressureExitCount,
                "CPU 超限": b.cumulativeCPUResourceLimitExitCount, "看门狗": b.cumulativeAppWatchdogExitCount, "非法访问": b.cumulativeBadAccessExitCount,
                "非法指令": b.cumulativeIllegalInstructionExitCount, "异常": b.cumulativeAbnormalExitCount,
                "挂起时占着文件": b.cumulativeSuspendedWithLockedFileExitCount, "后台任务超时": b.cumulativeBackgroundTaskAssertionTimeoutExitCount]
      let said = { (c: [String: Int]) in c.filter { $0.value > 0 }.sorted { $0.key < $1.key }.map { "\($0.key) \($0.value)" }.joined(separator: "、") }
      guard !(fg.values.allSatisfy { $0 == 0 } && bg.values.allSatisfy { $0 == 0 }) else { continue }
      let bad = (fg.merging(bg) { $0 + $1 }).contains { $0.key != "正常" && $0.value > 0 }
      DeviceLog.app(DeviceLog.mine(), "exits", "App 进程结束（过去一天）：前台 \(said(fg).isEmpty ? "无" : said(fg))；后台 \(said(bg).isEmpty ? "无" : said(bg))",
                    level: bad ? "warn" : nil, fields: ["fg": fg.filter { $0.value > 0 }, "bg": bg.filter { $0.value > 0 }, "build": p.metaData?.applicationBuildVersion ?? NSNull()],
                    at: Metrics.ms(p.timeStampEnd))
    }
  }

  func didReceive(_ payloads: [MXDiagnosticPayload]) {
    for p in payloads {
      let at = Metrics.ms(p.timeStampEnd)
      for c in p.crashDiagnostics ?? [] {
        let frames = DeviceLog.frames(c.callStackTree.jsonRepresentation())
        DeviceLog.app(DeviceLog.mine(), "crash", "崩溃：exception \(c.exceptionType?.intValue ?? -1) code \(c.exceptionCode?.intValue ?? -1) signal \(c.signal?.intValue ?? -1)" +
                      (c.terminationReason.map { "，\($0.prefix(120))" } ?? "") + "；\(frames.joined(separator: " < "))", level: "error",
                      fields: ["build": c.metaData.applicationBuildVersion, "frames": frames], at: at)
      }
      let hangs = p.hangDiagnostics ?? [], cpu = p.cpuExceptionDiagnostics ?? [], disk = p.diskWriteExceptionDiagnostics ?? []
      guard !hangs.isEmpty || !cpu.isEmpty || !disk.isEmpty else { continue }
      let longest = hangs.map { $0.hangDuration.converted(to: .seconds).value }.max() ?? 0
      let wrote = disk.map { $0.totalWritesCaused.converted(to: .megabytes).value }.reduce(0, +)
      DeviceLog.app(DeviceLog.mine(), "diagnostics", [hangs.isEmpty ? nil : "卡顿 \(hangs.count) 次（最长 \(String(format: "%.1f", longest)) 秒）",
                                                      cpu.isEmpty ? nil : "CPU 超限 \(cpu.count) 次",
                                                      disk.isEmpty ? nil : "写盘超限 \(disk.count) 次（\(Int(wrote)) MB）"].compactMap { $0 }.joined(separator: "，"),
                    level: "warn", fields: ["hangs": hangs.count, "cpu": cpu.count, "disk": disk.count], at: at)
    }
  }

  static func ms(_ d: Date) -> Int64 { Int64(d.timeIntervalSince1970 * 1000) }
}

// MARK: - Optional recording locations
// The existing Bluetooth loop provides the clock. No location stream or extra audio session.
final class RecordingPlace: NSObject, CLLocationManagerDelegate {
  static let shared = RecordingPlace()
  static let device = "D3200-XXXX"
  fileprivate static let origin = "https://jarvis.example.invalid"
  private static let accountKey = "place.owner.v1"
  private let prefs = Recorder.defaults
  private let outbox = PlaceOutbox()
  private var owner: String?
  private var manager: CLLocationManager?
  private var background: AnyObject?
  private var remote: (at: Int64, session: String)?
  private var awaiting: (session: String, since: Int64)?
  private var retryAt: Int64 = 0
  private var activeSince: Int64 = 0
  private var session: String?
  private var asked = false

  private func stage(_ name: String, code: Int = 0) {
    let now = Recorder.now()
    let last = (prefs.object(forKey: "place.tick") as? NSNumber)?.int64Value ?? 0
    guard prefs.string(forKey: "place.state") != name || now - last >= 60_000 else { return }
    prefs.set(name, forKey: "place.state")
    prefs.set(now, forKey: "place.tick")
    prefs.set(code, forKey: "place.code")
    prefs.set(manager?.authorizationStatus.rawValue ?? -1, forKey: "place.auth")
  }

  private func pauseSampling() {
    if awaiting != nil { manager?.stopUpdatingLocation() }
    session = nil
    awaiting = nil
    retryAt = 0
  }

  private override init() {
    super.init()
    NotificationCenter.default.addObserver(self, selector: #selector(tick),
      name: UIApplication.didBecomeActiveNotification, object: nil)
  }

  // Never send points to a replacement server, or resume the old queue under another sign-in.
  func accountChanged() {
    let server = prefs.string(forKey: "server") ?? ""
    let token = prefs.string(forKey: "token") ?? ""
    let id = Data(SHA256.hash(data: Data((Self.origin + "\0" + token).utf8))).base64EncodedString()
    let valid = (server == Self.origin || server == Self.origin + "/") && !token.isEmpty
      && (prefs.string(forKey: Self.accountKey) ?? id) == id
    let next = valid ? id : nil
    guard next != owner else { return }
    stop()
    owner = next
    outbox.configure(token: valid ? token : nil, owner: next)
  }

  // For the handover only. The caller verifies this device and its recording flag.
  // Expire the observation itself, even if a status response is replayed or polling stops.
  func serverStatus(recording: Bool, observedAtMs: Int64, session: String) {
    guard Recorder.bean == nil else { remote = nil; return }
    let age = Recorder.now() - observedAtMs
    guard owner != nil, recording, (0..<90_000).contains(age) else { stop(); return }
    remote = (observedAtMs, session)
    tick()
    DispatchQueue.main.asyncAfter(deadline: .now() + .milliseconds(Int(90_000 - age))) { [weak self] in
      guard let self, self.remote?.at == observedAtMs else { return }
      self.tick()
    }
  }

  private func current(_ now: Int64) -> String? {
    guard owner != nil else { return nil }
    if let bean = Recorder.bean {
      guard bean.name == Self.device, prefs.bool(forKey: "active"),
            prefs.string(forKey: "bleName") == Self.device, let file = bean.recordingFile else { return nil }
      return String(file)
    }
    guard let r = remote, (0..<90_000).contains(now - r.at) else { return nil }
    return r.session
  }

  func stop() {
    remote = nil
    manager?.stopUpdatingLocation()
    manager?.delegate = nil
    manager = nil
    if #available(iOS 17.0, *) { (background as? CLBackgroundActivitySession)?.invalidate() }
    background = nil
    asked = false
    pauseSampling()
  }

  @objc func tick() {
    let now = Recorder.now()
    guard let owner else { stop(); return }
    let file = current(now)
    let monitoring = Recorder.bean?.name == Self.device && prefs.bool(forKey: "active")
      && prefs.string(forKey: "bleName") == Self.device
    guard file != nil || monitoring else { stop(); return }
    // While bound, keep the foreground-created activity through BLE reconnects.
    // Never request or retain a fix during a pause or when the recording flag is absent.
    if file == nil { pauseSampling() }
    if file != session {
      manager?.stopUpdatingLocation()
      awaiting = nil
      session = file
      activeSince = now
      retryAt = 0
    }
    let front = UIApplication.shared.applicationState == .active
    if manager == nil {
      guard front else { stage("needsForeground"); return }
      let m = CLLocationManager()
      manager = m
      m.desiredAccuracy = kCLLocationAccuracyHundredMeters
      m.delegate = self
    }
    guard let m = manager else { return }
    switch m.authorizationStatus {
    case .notDetermined:
      stage("needsPermission")
      if front && file != nil && !asked {
        asked = true
        m.requestWhenInUseAuthorization()
      }
      return
    case .authorizedAlways, .authorizedWhenInUse: asked = false
    default:
      stage("denied")
      if background != nil || awaiting != nil { stop() }
      return
    }
    if prefs.string(forKey: Self.accountKey) == nil { prefs.set(owner, forKey: Self.accountKey) }
    if #available(iOS 17.0, *), front && background == nil {
      background = CLBackgroundActivitySession()
      m.allowsBackgroundLocationUpdates = true
    }
    guard let file else { stage("paused"); return }
    guard front || background != nil else { stage("needsForeground"); return }
    if let request = awaiting, now - request.since > 45_000 {
      m.stopUpdatingLocation()
      awaiting = nil
    }
    let last = (prefs.object(forKey: "place.at") as? NSNumber)?.int64Value ?? 0
    let previous = prefs.string(forKey: "place.session") ?? ""
    let newRecording = !file.isEmpty && !previous.isEmpty && file != previous
    guard awaiting == nil else { return }
    guard newRecording || now - last >= 1_800_000 else { stage("scheduled"); return }
    guard now >= retryAt else { return }
    awaiting = (file, now)
    retryAt = now + 60_000
    stage("locating")
    m.startUpdatingLocation()
    DispatchQueue.main.asyncAfter(deadline: .now() + 45) { [weak self] in
      guard let self, self.awaiting?.since == now else { return }
      self.manager?.stopUpdatingLocation()
      self.awaiting = nil
      self.stage("timeout")
    }
  }

  func locationManagerDidChangeAuthorization(_ manager: CLLocationManager) {
    if manager === self.manager { tick() }
  }

  func locationManager(_ manager: CLLocationManager, didFailWithError error: Error) {
    guard manager === self.manager, awaiting != nil else { return }
    let code = (error as NSError).code
    if code == CLError.locationUnknown.rawValue { return }
    manager.stopUpdatingLocation()
    awaiting = nil
    stage("locationError", code: code)
  }

  func locationManager(_ manager: CLLocationManager, didUpdateLocations locations: [CLLocation]) {
    guard manager === self.manager, let request = awaiting else { return }
    let now = Recorder.now()
    guard current(now) == request.session, let owner, let fix = locations.last,
          manager.authorizationStatus == .authorizedWhenInUse || manager.authorizationStatus == .authorizedAlways,
          CLLocationCoordinate2DIsValid(fix.coordinate), fix.horizontalAccuracy.isFinite, fix.horizontalAccuracy >= 0 else { return }
    let at = Int64(fix.timestamp.timeIntervalSince1970 * 1000)
    guard at >= activeSince, at >= request.since - 5_000, (0...30_000).contains(now - at),
          now - request.since <= 45_000 else { return }
    manager.stopUpdatingLocation()
    awaiting = nil
    stage("measured")
    let point = PlacePoint(device: Self.device, at_ms: at, lat: fix.coordinate.latitude, lon: fix.coordinate.longitude,
                           accuracy_m: fix.horizontalAccuracy, session: request.session)
    prefs.set(at, forKey: "place.at")
    prefs.set(request.session, forKey: "place.session")
    retryAt = at + 1_800_000
    outbox.add(point, owner: owner)
  }
}

private struct PlacePoint: Codable {
  let device: String
  let at_ms: Int64
  let lat: Double
  let lon: Double
  let accuracy_m: Double
  let session: String
}

// Queue and credentials are touched only on this serial queue, never by audio or Bluetooth.
private final class PlaceOutbox: NSObject, URLSessionTaskDelegate, @unchecked Sendable {
  private let queue = DispatchQueue(label: "recording.place", qos: .utility)
  private var token: String?
  private var owner: String?
  private var pending = [PlacePoint]()
  private var task: URLSessionDataTask?
  private var nextTry: Int64 = 0
  private lazy var file: URL = {
    var folder = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
      .appendingPathComponent("recording-place", isDirectory: true)
    return folder.appendingPathComponent("pending.json")
  }()
  private lazy var client: URLSession = {
    let config = URLSessionConfiguration.ephemeral
    config.httpShouldSetCookies = false
    config.urlCredentialStorage = nil
    config.urlCache = nil
    config.timeoutIntervalForRequest = 15
    config.timeoutIntervalForResource = 30
    return URLSession(configuration: config, delegate: self, delegateQueue: nil)
  }()

  func urlSession(_ session: URLSession, task: URLSessionTask, willPerformHTTPRedirection response: HTTPURLResponse,
                  newRequest request: URLRequest, completionHandler: @escaping (URLRequest?) -> Void) {
    completionHandler(nil)
  }

  private struct Batch: Codable {
    let owner: String
    let points: [PlacePoint]
  }

  func configure(token: String?, owner: String?) {
    queue.async { [self] in
      task?.cancel()
      task = nil
      self.token = token
      self.owner = owner
      pending = []
      let session = client
      DispatchQueue.main.async { ApplePlaceNames.shared.configure(token, session) }
      nextTry = 0
      guard let owner else { return }
      if let data = try? Data(contentsOf: file), let batch = try? JSONDecoder().decode(Batch.self, from: data),
         batch.owner == owner {
        pending = Array(batch.points.suffix(96))
      }
      send()
    }
  }

  func add(_ point: PlacePoint, owner: String) {
    queue.async { [self] in
      guard self.owner == owner else { return }
      pending.append(point)
      if pending.count > 96 { pending.removeFirst() }
      save()
      send()
    }
  }

  private func save() {
    guard let owner else { return }
    do {
      var folder = file.deletingLastPathComponent()
      try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
      var values = URLResourceValues()
      values.isExcludedFromBackup = true
      try folder.setResourceValues(values)
      let json = try JSONEncoder().encode(Batch(owner: owner, points: pending))
      try json.write(to: file, options: [.atomic, .completeFileProtectionUntilFirstUserAuthentication])
    } catch {
      // Keep the bounded in-memory queue. A later change retries storage, without logging private payloads.
    }
  }

  private func send() {
    guard task == nil, let token, let owner, let point = pending.first, Recorder.now() >= nextTry else { return }
    var request = URLRequest(url: URL(string: "https://jarvis.example.invalid/api/recording-place/point")!)
    request.httpMethod = "POST"
    request.setValue("Bearer " + token, forHTTPHeaderField: "Authorization")
    request.setValue("1", forHTTPHeaderField: "X-Jarvis")
    request.setValue("application/json", forHTTPHeaderField: "Content-Type")
    guard let data = try? JSONEncoder().encode(point) else { return }
    request.httpBody = data
    task = client.dataTask(with: request) { [weak self] _, response, error in
      guard let self else { return }
      let code = (response as? HTTPURLResponse)?.statusCode ?? 0
      self.queue.async {
        guard self.owner == owner else { return }
        self.task = nil
        Recorder.defaults.set(code, forKey: "place.post")
        if error == nil && ((200..<300).contains(code) || code == 400 || code == 422) {
          if self.pending.first?.at_ms == point.at_ms { self.pending.removeFirst() }
          self.save()
          if code == 200 { DispatchQueue.main.async { ApplePlaceNames.shared.refresh() } }
          self.send()
        } else {
          self.nextTry = Recorder.now() + 300_000
          self.queue.asyncAfter(deadline: .now() + 301) { self.send() }
        }
      }
    }
    task?.priority = URLSessionTask.lowPriority
    task?.resume()
  }
}

// The Mini selects only unnamed GPS samples. MapKit receives only a new
// CLLocation from the coordinates, never the recorder's session or timestamp.
@MainActor private final class ApplePlaceNames {
  static let shared = ApplePlaceNames()
  private struct Fix: Decodable { let at_ms: Int64; let lat, lon: Double }
  private struct Query: Decodable { let point: Fix? }
  private struct Candidate: Encodable { let title: String; let road: String; let meters: Int }
  private struct Label: Encodable { let at_ms: Int64; let place: String; let area: String; let nearby: [Candidate] }
  private var worker: Task<Void, Never>?
  private var token: String?
  private var client: URLSession?
  private var next = Date.distantPast
  private var retry: Timer?
  private var before: Int64?
  private var changed = false

  func configure(_ token: String?, _ client: URLSession) {
    worker?.cancel()
    retry?.invalidate()
    worker = nil
    before = nil
    self.token = token
    self.client = client
    if token != nil { refresh() }
  }

  private func mark(_ state: String, _ code: Int = 0) {
    Recorder.defaults.set(state, forKey: "place.mapState")
    Recorder.defaults.set(code, forKey: "place.mapCode")
  }

  private func request(_ path: String, _ token: String, body: Data? = nil) async throws -> Data {
    var req = URLRequest(url: URL(string: RecordingPlace.origin + "/api/recording-place/" + path)!)
    req.setValue("Bearer " + token, forHTTPHeaderField: "Authorization")
    req.setValue("1", forHTTPHeaderField: "X-Jarvis")
    if let body {
      req.httpMethod = "POST"
      req.setValue("application/json", forHTTPHeaderField: "Content-Type")
      req.httpBody = body
    }
    let (data, response) = try await client!.data(for: req)
    guard let http = response as? HTTPURLResponse, http.statusCode == 200 else {
      throw NSError(domain: "places", code: (response as? HTTPURLResponse)?.statusCode ?? 0)
    }
    return data
  }

  private func reverse(_ point: Fix) async throws -> Label {
    let coordinate = CLLocation(latitude: point.lat, longitude: point.lon)
    let locale = Locale(identifier: "zh_CN")
    var addresses = [String]()
    var district = ""
    var city = ""
    func add(_ address: String?) {
      guard let address else { return }
      let s = address.components(separatedBy: .whitespacesAndNewlines).filter { !$0.isEmpty }.joined(separator: " ")
        .replacingOccurrences(of: "^(中国大陆|中华人民共和国|中国)\\s*", with: "", options: .regularExpression)
        .replacingOccurrences(of: "[0-9０-９]+(室|单元).*$", with: "", options: .regularExpression)
        .trimmingCharacters(in: .whitespacesAndNewlines)
      if !s.isEmpty && s.rangeOfCharacter(from: .letters) != nil && !addresses.contains(s) { addresses.append(s) }
    }
    func quality(_ name: String) -> Int {
      if ["省","市","区","县","街道","乡","镇"].contains(where: name.hasSuffix) &&
        !["小区","社区","花园北区","花园南区","园区"].contains(where: name.hasSuffix) { return 0 }
      if name.range(of: "[0-9０-９]+(号|弄|栋|幢)", options: .regularExpression) != nil { return 4 }
      if name.range(of: "大厦|广场|小区|花园|公寓|园区|中心|酒店|学校|医院|大楼|大院|公园|车站|社区|村|苑|郡|新城|嘉园|庄园|小镇|校区|别墅", options: .regularExpression) != nil { return 3 }
      let tail = name.components(separatedBy: "街道").last ?? ""
      if tail.range(of: ".+(路|巷|街|弄|道)|[0-9]+ [A-Za-z]{3,}", options: .regularExpression) != nil { return 2 }
      return 0
    }
    func parts(_ hit: CLPlacemark) {
      if let value = hit.locality, !value.isEmpty { city = value }
      if let value = hit.subLocality, !value.isEmpty { district = value }
      var fields = [String]()
      for case let s? in [hit.locality, hit.subLocality, hit.thoroughfare, hit.subThoroughfare]
        where !s.isEmpty && !fields.joined().contains(s) { fields.append(s) }
      add(fields.joined())
      add(hit.name)
    }
    if #available(iOS 26.0, *) {
      guard let lookup = MKReverseGeocodingRequest(location: coordinate) else { throw URLError(.badURL) }
      lookup.preferredLocale = locale
      let timeout = Task {
        try await Task.sleep(nanoseconds: 25_000_000_000)
        lookup.cancel()
      }
      defer { timeout.cancel() }
      if let hit = try await lookup.mapItems.first {
        add(hit.addressRepresentations?.fullAddress(includingRegion: false, singleLine: true))
        add(hit.address?.fullAddress)
        parts(hit.placemark)
        add(hit.address?.shortAddress)
        add(hit.name)
      }
    }
    // A reverse lookup can return an administrative subdivision in its first field.
    // Rank the complete set before accepting a result or looking for a nearby landmark.
    func best() -> String? { addresses.max { quality($0) < quality($1) } }
    if quality(best() ?? "") < 3 || district.isEmpty {
      try Task.checkCancellation()
      do {
        if let hit = try await CLGeocoder().reverseGeocodeLocation(coordinate, preferredLocale: locale).first { parts(hit) }
      } catch {
        if addresses.isEmpty { throw error }
      }
    }
    try Task.checkCancellation()
    let area = MKLocalPointsOfInterestRequest(center: coordinate.coordinate, radius: 100)
    let search = MKLocalSearch(request: area)
    var nearby = [Candidate]()
    do {
      let result = try await search.start()
      for item in result.mapItems {
        guard let name = item.name, !name.isEmpty else { continue }
        let location: CLLocation?
        if #available(iOS 26.0, *) { location = item.location } else { location = item.placemark.location }
        guard let location else { continue }
        let meters = location.distance(from: coordinate)
        guard meters <= 100 else { continue }
        if district.isEmpty { district = item.placemark.subLocality ?? "" }
        let road = item.placemark.thoroughfare ?? ""
        let itemTitle = String(name.prefix(60))
        nearby.append(Candidate(title: itemTitle, road: String(road.prefix(60)), meters: Int(meters.rounded())))
      }
    } catch {
      try Task.checkCancellation()
      if addresses.isEmpty { throw error }
    }
    var seen = Set<String>()
    nearby = Array(nearby.sorted { $0.meters < $1.meters }.filter { seen.insert($0.title).inserted }.prefix(8))
    let place: String
    if let precise = best(), quality(precise) >= 2 {
      place = precise
    } else if let nearest = nearby.first {
      let areaName = addresses.first(where: { $0.hasSuffix("街道") }) ?? ""
      let prefix = areaName.isEmpty ? "" : areaName + " · "
      place = String((prefix + nearest.title).prefix(96)) + "附近"
    } else if let areaName = addresses.first(where: { $0.hasSuffix("街道") }) ?? best() {
      place = areaName
    } else {
      throw URLError(.cannotParseResponse)
    }
    var region = city
    if !region.contains(district) { region += district }
    if let street = addresses.first(where: { $0.hasSuffix("街道") }) {
      if street.contains(region) { region = street }
      else if !region.contains(street) { region += street }
    }
    return Label(at_ms: point.at_ms, place: String(place.prefix(100)), area: String(region.prefix(80)), nearby: nearby)
  }

  func refresh() {
    guard let token else { return }
    if worker != nil { changed = true; return }
    retry?.invalidate()
    if next.timeIntervalSinceNow > 0 {
      retry = Timer.scheduledTimer(withTimeInterval: max(1,next.timeIntervalSinceNow), repeats: false) { _ in
        Task { @MainActor in ApplePlaceNames.shared.refresh() }
      }
      return
    }
    changed = false
    worker = Task {
      var again = true
      var stage = "fetch"
      do {
        let path = "unnamed?street=true&precise=true" + (before.map { "&before=\($0)" } ?? "")
        let data = try await request(path, token)
        try Task.checkCancellation()
        if let fix = try JSONDecoder().decode(Query.self, from: data).point {
          before = fix.at_ms
          stage = "apple"
          mark(stage)
          next = Date().addingTimeInterval(65)
          let result = try await reverse(fix)
          try Task.checkCancellation()
          stage = "save"
          let payload = try JSONEncoder().encode(result)
          _ = try await request("apple?street=true&precise=true", token, body: payload)
          try Task.checkCancellation()
          mark("saved")
        } else {
          again = false
          before = nil
          mark("current")
        }
      } catch {
        if Task.isCancelled { return }
        mark(stage + "Error", (error as NSError).code)
        next = Date().addingTimeInterval((error as NSError).code == URLError.cannotParseResponse.rawValue ? 1800 : 120)
      }
      if Task.isCancelled { return }
      worker = nil
      if again || changed { refresh() }
    }
  }
}
