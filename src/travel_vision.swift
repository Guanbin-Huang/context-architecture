import Foundation
import Vision
guard CommandLine.arguments.count == 2 else {exit(64)}
let req=VNRecognizeTextRequest()
req.recognitionLevel = .accurate
req.recognitionLanguages=["zh-Hans","en-US"]
req.usesLanguageCorrection=false
try VNImageRequestHandler(url:URL(fileURLWithPath: CommandLine.arguments[1]),options:[:]).perform([req])
for v in req.results ?? [] {
    if let c = v.topCandidates(1).first {
        print(String(format:"%.3f %.3f ",1-v.boundingBox.midY,v.boundingBox.midX)+c.string)
    }
}
