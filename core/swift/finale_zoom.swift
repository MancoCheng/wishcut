import Foundation
import AVFoundation
import CoreImage

// Optional GPU sub-pixel slow finale push-in for ANY resolution W x H!
// Usage: finale_zoom <in.mp4> <out.mp4> <W> <H> <FPS> <zoom_start_sec> <zoom_end_sec> <max_zoom>

guard CommandLine.arguments.count >= 9 else {
    fputs("Usage: finale_zoom <in> <out> <W> <H> <FPS> <z_start> <z_end> <max_zoom>\n", stderr)
    exit(1)
}

let inPath = CommandLine.arguments[1]
let outPath = CommandLine.arguments[2]
let W = Int(CommandLine.arguments[3])!
let H = Int(CommandLine.arguments[4])!
let FPS = Double(CommandLine.arguments[5])!
let zoomStart = Double(CommandLine.arguments[6])!
let zoomEnd = Double(CommandLine.arguments[7])!
let maxZoom = Double(CommandLine.arguments[8])!

let asset = AVURLAsset(url: URL(fileURLWithPath: inPath))
let track = asset.tracks(withMediaType: .video).first!
let reader = try! AVAssetReader(asset: asset)
let readerOut = AVAssetReaderTrackOutput(
    track: track,
    outputSettings: [kCVPixelBufferPixelFormatTypeKey as String: kCVPixelFormatType_32BGRA]
)
readerOut.alwaysCopiesSampleData = false
reader.add(readerOut)
reader.startReading()

let ciCtx = CIContext(options: [.useSoftwareRenderer: false, .highQualityDownsample: true])
if FileManager.default.fileExists(atPath: outPath) {
    try? FileManager.default.removeItem(atPath: outPath)
}

let writer = try! AVAssetWriter(outputURL: URL(fileURLWithPath: outPath), fileType: .mp4)
let videoSettings: [String: Any] = [
    AVVideoCodecKey: AVVideoCodecType.h264,
    AVVideoWidthKey: W,
    AVVideoHeightKey: H,
    AVVideoCompressionPropertiesKey: [
        AVVideoAverageBitRateKey: 22_000_000,
        AVVideoProfileLevelKey: AVVideoProfileLevelH264HighAutoLevel,
    ]
]
let writerIn = AVAssetWriterInput(mediaType: .video, outputSettings: videoSettings)
writerIn.expectsMediaDataInRealTime = false
let pbAdaptor = AVAssetWriterInputPixelBufferAdaptor(
    assetWriterInput: writerIn,
    sourcePixelBufferAttributes: [
        kCVPixelBufferPixelFormatTypeKey as String: kCVPixelFormatType_32BGRA,
        kCVPixelBufferWidthKey as String: W,
        kCVPixelBufferHeightKey as String: H
    ]
)
writer.add(writerIn)
writer.startWriting()
writer.startSession(atSourceTime: .zero)

var frameIdx = 0
let bounds = CGRect(x: 0, y: 0, width: W, height: H)

while let sbuf = readerOut.copyNextSampleBuffer() {
    guard let pb = CMSampleBufferGetImageBuffer(sbuf) else { continue }
    let t = Double(frameIdx) / FPS
    while !writerIn.isReadyForMoreMediaData { Thread.sleep(forTimeInterval: 0.002) }
    let pts = CMTime(value: CMTimeValue(frameIdx), timescale: CMTimeScale(FPS))
    if t <= zoomStart || maxZoom <= 1.001 {
        pbAdaptor.append(pb, withPresentationTime: pts)
    } else {
        let u = min(1.0, (t - zoomStart) / max(0.01, zoomEnd - zoomStart))
        let ease = 1.0 - (1.0 - u) * (1.0 - u)
        let z = 1.0 + (maxZoom - 1.0) * ease
        let img = CIImage(cvPixelBuffer: pb)
        let cx = Double(W) / 2.0
        let cy = Double(H) / 2.0
        let tx = CGAffineTransform(translationX: -cx, y: -cy)
            .concatenating(CGAffineTransform(scaleX: z, y: z))
            .concatenating(CGAffineTransform(translationX: cx, y: cy))
        let zoomed = img.transformed(by: tx).cropped(to: bounds)

        var outPB: CVPixelBuffer? = nil
        CVPixelBufferPoolCreatePixelBuffer(nil, pbAdaptor.pixelBufferPool!, &outPB)
        guard let dstPB = outPB else { fatalError("Pool empty") }
        ciCtx.render(zoomed, to: dstPB, bounds: bounds, colorSpace: CGColorSpaceCreateDeviceRGB())
        pbAdaptor.append(dstPB, withPresentationTime: pts)
    }
    frameIdx += 1
}

writerIn.markAsFinished()
let sem = DispatchSemaphore(value: 0)
writer.finishWriting { sem.signal() }
sem.wait()
print("finale_zoom ok: \(frameIdx) frames")
