import Foundation
import AVFoundation
enum Recover {
    static func partials(in folder:URL) throws -> Int {
        var held=0
        for file in try FileManager.default.contentsOfDirectory(at:folder,includingPropertiesForKeys:nil) where file.lastPathComponent.hasSuffix(".part.m4a") {
            let final=folder.appendingPathComponent(file.lastPathComponent.replacingOccurrences(of:".part.m4a",with:".m4a"))
            do {
                let audio=try AVAudioFile(forReading:file)
                guard audio.length>0,let test=AVAudioPCMBuffer(pcmFormat:audio.processingFormat,frameCapacity:1024) else {held+=1;continue}
                try audio.read(into:test,frameCount:1024)
                guard test.frameLength>0 else {held+=1;continue}
                try FileManager.default.moveItem(at:file,to:final)
            }catch{held+=1}
        }
        return held
    }
}
