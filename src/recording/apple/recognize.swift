import Foundation
import ImageIO
import Vision
let input=FileHandle.standardInput.readDataToEndOfFile()
guard let source=CGImageSourceCreateWithData(input as CFData,nil),
      let metadata=CGImageSourceCopyPropertiesAtIndex(source,0,nil) as? [CFString:Any],
      let w=metadata[kCGImagePropertyPixelWidth] as? Int,let h=metadata[kCGImagePropertyPixelHeight] as? Int,
      (1...5200).contains(w),(1...5200).contains(h),w*h<=22000000 else { exit(1) }
let request=VNRecognizeTextRequest()
request.recognitionLevel = .accurate
request.recognitionLanguages = ["zh-Hans", "en-US"]
request.usesLanguageCorrection=true
try VNImageRequestHandler(data:input).perform([request])
for item in request.results ?? [] {if let line=item.topCandidates(1).first {print(line.string)}}
