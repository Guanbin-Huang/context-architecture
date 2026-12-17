import Foundation
import ImageIO
import UniformTypeIdentifiers

enum Screenshot {
    static func jpeg(at url: URL) -> Data? {
        let options = [kCGImageSourceShouldCache: false] as CFDictionary
        guard let source = CGImageSourceCreateWithURL(url as CFURL, options) else { return nil }
        for limit in [4500, 3200, 2400] {
            let encoded = autoreleasepool { () -> Data? in
                let thumbnailOptions: [CFString: Any] = [
                    kCGImageSourceCreateThumbnailFromImageAlways: true,
                    kCGImageSourceCreateThumbnailWithTransform: true,
                    kCGImageSourceThumbnailMaxPixelSize: limit
                ]
                guard let image = CGImageSourceCreateThumbnailAtIndex(source, 0, thumbnailOptions as CFDictionary)
                else { return nil }
                for quality in [0.89, 0.72] {
                    let output = NSMutableData()
                    guard let destination = CGImageDestinationCreateWithData(
                        output, UTType.jpeg.identifier as CFString, 1, nil
                    ) else { return nil }
                    // Encode only the transformed pixels. Do not pass the source properties through.
                    CGImageDestinationAddImage(destination, image, [
                        kCGImageDestinationLossyCompressionQuality: quality
                    ] as CFDictionary)
                    if CGImageDestinationFinalize(destination), output.length <= 8_000_000 {
                        return stripMetadata(output as Data)
                    }
                }
                return nil
            }
            if let encoded { return encoded }
        }
        return nil
    }

    // ImageIO adds its own EXIF dimensions even when encoding only the pixels.
    // Remove APP1 and APP13, preserving color profiles and compressed image data.
    private static func stripMetadata(_ jpeg: Data) -> Data? {
        var data = jpeg
        var offset = 2 // past SOI
        while offset + 4 <= data.count, data[offset] == 0xff {
            let marker = data[offset + 1]
            if marker == 0xda { return data } // start of scan
            let length = Int(data[offset + 2]) * 256 + Int(data[offset + 3])
            let end = offset + 2 + length
            guard length >= 2, end <= data.count else { return nil }
            if marker == 0xe1 || marker == 0xed {
                data.removeSubrange(offset..<end)
            } else {
                offset = end
            }
        }
        return nil
    }
}
