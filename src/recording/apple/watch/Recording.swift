import SwiftUI
import AVFoundation
import WatchKit

// Keep one microphone stream open across file boundaries. Split by actual samples.
final class AudioSink {
    private var file: AVAudioFile?
    private let startMS: Int64
    private var written: Int64 = 0
    private let rate: Double
    private let format: AVAudioFormat
    private let tick: Int64
    private var chunkFrames: Int64 = 0
    private let immediate: () -> Bool
    private let folder: URL
    private let ready: (URL) -> Void
    init(rate: Double, start: Date, folder: URL, immediate: @escaping () -> Bool, ready: @escaping (URL) -> Void) {
        self.rate = rate
        self.startMS = Int64(start.timeIntervalSince1970 * 1000)
        self.folder = folder
        self.ready = ready
        tick = Int64(rate * 2)
        self.immediate = immediate
        format = AVAudioFormat(standardFormatWithSampleRate: rate, channels: 1)!
    }
    func append(_ buffer: AVAudioPCMBuffer) throws {
        guard let source=buffer.floatChannelData?[0], buffer.format.sampleRate == rate else { throw CocoaError(.fileReadCorruptFile) }
        var offset = 0
        while offset < Int(buffer.frameLength) {
            if file == nil {
                let date = startMS + Int64(Double(written) * 1000 / rate)
                let path = folder.appendingPathComponent("\(date).part.m4a")
                guard !FileManager.default.fileExists(atPath:path.path) else { throw CocoaError(.fileWriteFileExists) }
                file = try AVAudioFile(forWriting:path, settings:[
                    AVFormatIDKey:kAudioFormatMPEG4AAC, AVSampleRateKey:rate, AVNumberOfChannelsKey:1, AVEncoderBitRateKey:32000
                ])
            }
            guard let out=file else { throw CocoaError(.fileWriteUnknown) }
            let n = min(Int(tick - (written % tick)),Int(buffer.frameLength)-offset)
            guard n>0, let mono=AVAudioPCMBuffer(pcmFormat:format,frameCapacity:AVAudioFrameCount(n)) else { throw CocoaError(.fileWriteUnknown) }
            mono.frameLength=AVAudioFrameCount(n)
            mono.floatChannelData![0].update(from:source.advanced(by:offset),count:n)
            try out.write(from:mono)
            offset+=n
            written+=Int64(n)
            chunkFrames+=Int64(n)
            // Seal a file every four seconds even if reachability is stale. Never wait for stop.
            if written % tick == 0 && (immediate() || chunkFrames >= 2 * tick) { try finish() }
        }
    }
    func finish() throws {
        guard let f=file else{return}
        let temp=f.url
        f.close()
        file=nil
        let dest=folder.appendingPathComponent(temp.lastPathComponent.replacingOccurrences(of:".part.m4a",with:".m4a"))
        try FileManager.default.moveItem(at:temp,to:dest)
        chunkFrames = 0
        ready(dest)
    }
}

@MainActor final class Recording: NSObject, ObservableObject {
    @Published var since: Date?
    @Published var busy=false
    @Published var lastReceipt:Date?
    @Published var status="轻点或互点两下"
    private var engine:AVAudioEngine?
    private var sink:AudioSink?
    private let io=DispatchQueue(label:"Jarvis.audio",qos:.userInitiated)
    override init(){
        super.init()
        WatchQueue.shared.notify = { [weak self] _, message in self?.status=message }
        WatchQueue.shared.receipt = { [weak self] stamp in
            guard let self, let since=self.since, stamp>=since.timeIntervalSince1970-0.001 else{return}
            self.lastReceipt=Date()
        }
        WatchQueue.shared.start()
        NotificationCenter.default.addObserver(self,selector:#selector(changed),name:.AVAudioEngineConfigurationChange,object:nil)
        NotificationCenter.default.addObserver(self,selector:#selector(interruption),name:AVAudioSession.interruptionNotification,object:nil)
    }
    @objc nonisolated private func changed(_ note:Notification){
        guard let changed=note.object as? AVAudioEngine else{return}
        DispatchQueue.main.async { [weak self] in
            if self?.engine === changed && !changed.isRunning {self?.stop("音频切换，请重新开始")}
        }
    }
    @objc nonisolated private func interruption(_ note:Notification){
        if (note.userInfo?[AVAudioSessionInterruptionTypeKey] as? UInt) == AVAudioSession.InterruptionType.began.rawValue {
            DispatchQueue.main.async { [weak self] in self?.stop("录音中断，请重新开始") }
        }
    }
    func toggle() {
        guard !busy else { return }
        if engine != nil { stop(nil);return }
        busy=true
        Task { [self] in
            defer {busy=false}
            guard await AVAudioApplication.requestRecordPermission() else {status="请允许麦克风权限";return}
            let session=AVAudioSession.sharedInstance()
            do {
                try session.setCategory(.record, mode:.default)
                try session.setActive(true)
                let input=AVAudioEngine()
                let format=input.inputNode.outputFormat(forBus:0)
                guard format.sampleRate>0 && format.channelCount>0 else {throw CocoaError(.fileReadUnknown)}
                let start=Date()
                let writer=AudioSink(rate:format.sampleRate,start:start,folder:WatchQueue.directory,immediate:{WatchQueue.shared.canSendNow}){ WatchQueue.shared.enqueue($0) }
                let work=io
                input.inputNode.installTap(onBus:0,bufferSize:AVAudioFrameCount(format.sampleRate*0.16),format:format){ [weak self] buf,_ in
                    do { try work.sync {try writer.append(buf)} }
                    catch { DispatchQueue.main.async { self?.stop("保存失败，请检查空间") } }
                }
                input.prepare()
                try input.start()
                engine=input;sink=writer;lastReceipt=nil;since=start
                WKInterfaceDevice.current().play(.start)
            } catch {
                try? session.setActive(false)
                status="麦克风不可用，请重试"
            }
        }
    }
    private func stop(_ reason:String?){
        guard let current=engine else{return}
        current.stop()
        current.inputNode.removeTap(onBus:0)
        engine=nil;since=nil
        do { try io.sync { try sink?.finish() }; status=reason ?? "已保存，等待同步" }
        catch { status="写入未完成，已保留文件" }
        sink=nil
        try? AVAudioSession.sharedInstance().setActive(false)
        WKInterfaceDevice.current().play(.stop)
    }
}
