import Flutter
import UIKit

@main
@objc class AppDelegate: FlutterAppDelegate, FlutterImplicitEngineDelegate {
  override func application(
    _ application: UIApplication,
    didFinishLaunchingWithOptions launchOptions: [UIApplication.LaunchOptionsKey: Any]?
  ) -> Bool {
    Recorder.launch()
    RecordingObserver.shared.start()  // here, not with the Flutter engine: a background relaunch for the BLE recorder has no UI
    return super.application(application, didFinishLaunchingWithOptions: launchOptions)
  }

  func didInitializeImplicitFlutterEngine(_ engineBridge: FlutterImplicitEngineBridge) {
    GeneratedPluginRegistrant.register(with: engineBridge.pluginRegistry)
    Recorder.register(engineBridge.pluginRegistry.registrar(forPlugin: "Recorder")!.messenger())
  }
}

// Before handover, only observe the signed-in Mini's report. Never initiate a Bluetooth connection.
final class RecordingObserver: NSObject, URLSessionTaskDelegate, @unchecked Sendable {
  static let shared = RecordingObserver()
  private let origin = "https://jarvis.example.invalid"
  private lazy var client = URLSession(configuration: .ephemeral, delegate: self, delegateQueue: .main)
  private var waiting = false
  func start() {
    NotificationCenter.default.addObserver(self, selector: #selector(poll), name: UIApplication.didBecomeActiveNotification, object: nil)
    Timer.scheduledTimer(timeInterval: 30, target: self, selector: #selector(poll), userInfo: nil, repeats: true)
  }
  private var account: String? {
    let d = Recorder.defaults
    guard Recorder.bean == nil, Recorder.link == nil, !d.bool(forKey: "active"),
          d.string(forKey: "bleName") == nil, let s = d.string(forKey:"server"), s == origin || s == origin + "/",
          let token = d.string(forKey:"token"), !token.isEmpty else { return nil }
    return token
  }
  @objc func poll() {
    guard !waiting, let token = account else { return }
    var req = URLRequest(url: URL(string: origin + "/api/recording-place/status")!, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: 10)
    req.setValue("Bearer " + token, forHTTPHeaderField:"Authorization")
    waiting = true
    client.dataTask(with:req) { [weak self] data, response, _ in
      guard let self else { return }
      self.waiting = false
      guard self.account == token, (response as? HTTPURLResponse)?.statusCode == 200,
            let data, let r = try? JSONSerialization.jsonObject(with:data) as? [String:Any],
            r["device"] as? String == RecordingPlace.device, let at = r["observed_at_ms"] as? Int64 else { return }
      RecordingPlace.shared.serverStatus(recording:r["recording"] as? Bool == true, observedAtMs:at, session:r["session"] as? String ?? "")
    }.resume()
  }
  func urlSession(_ session: URLSession, task: URLSessionTask, willPerformHTTPRedirection response: HTTPURLResponse,
                  newRequest request: URLRequest, completionHandler: @escaping (URLRequest?) -> Void) {
    completionHandler(nil)
  }
}
