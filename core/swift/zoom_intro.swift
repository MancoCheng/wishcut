import Foundation
import AVFoundation
import CoreImage
import AppKit

// GPU sub-pixel zoom prepass for ANY aspect ratio (9:16, 16:9, 3:4) & ANY upright/rotated source video!
// Usage:
//   zoom_intro <in.mp4> <inv_ease_table.txt> <out.mp4> <freeze.png> <W> <H> <FPS>
//              <src_start> <src_end> <zoom_start> <zoom_end> <cx_start> <cy_start> <cx_end> <cy_end>
// Coordinates cx, cy are normalized [0..1] top-left center of crop window!

guard CommandLine.arguments.count >= 16 else {
    fputs("Usage: zoom_intro <in> <ease_tbl> <out> <freeze> <W> <H> <FPS> <src_s> <src_e> <z_s> <z_e> <cx_s> <cy_s> <cx_e> <cy_e>\n", stderr)
    exit(1)
}

let inPath = CommandLine.arguments[1]
let invTablePath = CommandLine.arguments[2]
let outPath = CommandLine.arguments[3]
let freezePath = CommandLine.arguments[4]
let W = Int(CommandLine.arguments[5])!
let H = Int(CommandLine.arguments[6])!
let FPS = Double(CommandLine.arguments[7])!
let srcStart = Double(CommandLine.arguments[8])!
let srcEnd = Double(CommandLine.arguments[9])!
let zoomStart = Double(CommandLine.arguments[10])!
let zoomEnd = Double(CommandLine.arguments[11])!
let cxStart = Double(CommandLine.arguments[12])!
let cyStart = Double(CommandLine.arguments[13])!
let cxEnd = Double(CommandLine.arguments[14])!
let cyEnd = Double(CommandLine.arguments[15])!

let span = max(0.05, srcEnd - srcStart)
let easeLines = try! String(contentsOfFile: invTablePath, encoding: .utf8).split(separator: "\n")
let eases: [Double] = easeLines.map { Double($0.split(separator: " ")[1])! }
let nTbl = Double(max(1, eases.count - 1))

func lookupEase(_ relT: Double) -> Double {
    let u = max(0.0, min(1.0, relT / span))
    let idx = u * nTbl
    let i0 = min(eases.count - 2, Int(idx))
    let frac = idx - Double(i0)
    return eases[i0] * (1.0 - frac) + eases[i0 + 1] * frac
}

let asset = AVURLAsset(url: URL(fileURLWithPath: inPath))
let track = asset.tracks(withMediaType: .video).first!
let reader = try! AVAssetReader(asset: asset)
let readerOut = AVAssetReaderTrackOutput(
    track: track,
    outputSettings: [kCVPixelBufferPixelFormatTypeKey as String: kCVPixelFormatType_32BGRA]
)
readerOut.alwaysCopiesSampleData = false
reader.timeRange = CMTimeRange(
    start: CMTime(seconds: srcStart, preferredTimescale: 60000),
    duration: CMTime(seconds: span + 0.15, preferredTimescale: 60000)
)
reader.add(readerOut)
reader.startReading()

let prefTransform = track.preferredTransform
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
        AVVideoAverageBitRateKey: 26_000_000,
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

func orientedCI(_ pb: CVPixelBuffer) -> CIImage {
    var img = CIImage(cvPixelBuffer: pb)
    let angle = atan2(prefTransform.b, prefTransform.a)
    if abs(angle - .pi / 2) < 0.1 {
        img = img.oriented(.right)
    } else if abs(angle + .pi / 2) < 0.1 {
        img = img.oriented(.left)
    } else if abs(abs(angle) - .pi) < 0.1 {
        img = img.oriented(.down)
    }
    let ext = img.extent
    if ext.origin.x != 0 || ext.origin.y != 0 {
        img = img.transformed(by: CGAffineTransform(translationX: -ext.origin.x, y: -ext.origin.y))
    }
    return img
}

let targetAR = Double(W) / Double(H)
var frameIdx = 0
var savedFreeze = false
var lastCI: CIImage? = nil
var basePts: Double? = nil
var lastOutSec: Double = -1.0
let bounds = CGRect(x: 0, y: 0, width: W, height: H)

while let sbuf = readerOut.copyNextSampleBuffer() {
    guard let pb = CMSampleBufferGetImageBuffer(sbuf) else { continue }
    let ptsSec = CMTimeGetSeconds(CMSampleBufferGetPresentationTimeStamp(sbuf))
    if basePts == nil { basePts = ptsSec }
    let relT = max(0.0, ptsSec - (basePts ?? srcStart))
    if relT > span + 0.08 && savedFreeze { break }
    let img = orientedCI(pb)
    let fullW = Double(img.extent.width)
    let fullH = Double(img.extent.height)
    let srcAR = fullW / fullH

    // Base cover rectangle matching target aspect ratio inside source frame
    let baseW: Double
    let baseH: Double
    if srcAR > targetAR {
        baseH = fullH
        baseW = fullH * targetAR
    } else {
        baseW = fullW
        baseH = fullW / targetAR
    }

    let ease = lookupEase(relT)
    let z = max(1.0, zoomStart + (zoomEnd - zoomStart) * ease)
    let cw = baseW / z
    let ch = baseH / z
    let cxNorm = cxStart + (cxEnd - cxStart) * ease
    let cyNorm = cyStart + (cyEnd - cyStart) * ease

    let cx = max(0.0, min(fullW - cw, cxNorm * fullW - cw / 2.0))
    let cyTop = max(0.0, min(fullH - ch, cyNorm * fullH - ch / 2.0))
    let cyBottom = fullH - cyTop - ch

    let cropRect = CGRect(x: cx, y: cyBottom, width: cw, height: ch)
    let cropped = img.cropped(to: cropRect)
        .transformed(by: CGAffineTransform(translationX: -cx, y: -cyBottom))
    let scaled = cropped.transformed(by: CGAffineTransform(scaleX: CGFloat(W) / CGFloat(cw), y: CGFloat(H) / CGFloat(ch)))
        .cropped(to: bounds)

    while !writerIn.isReadyForMoreMediaData {
        Thread.sleep(forTimeInterval: 0.002)
    }
    var outPB: CVPixelBuffer? = nil
    CVPixelBufferPoolCreatePixelBuffer(nil, pbAdaptor.pixelBufferPool!, &outPB)
    guard let dstPB = outPB else { fatalError("Pool empty") }
    ciCtx.render(scaled, to: dstPB, bounds: bounds, colorSpace: CGColorSpaceCreateDeviceRGB())

    // Preserve true relative source timestamps so 24/30/60/120fps and VFR sources keep exact duration!
    var outSec = relT
    if outSec <= lastOutSec {
        outSec = lastOutSec + 1.0 / 600.0
    }
    lastOutSec = outSec
    let outPTS = CMTime(seconds: outSec, preferredTimescale: 60000)
    pbAdaptor.append(dstPB, withPresentationTime: outPTS)

    lastCI = scaled
    if !savedFreeze && relT >= span - 0.004 {
        if let cg = ciCtx.createCGImage(scaled, from: bounds) {
            let rep = NSBitmapImageRep(cgImage: cg)
            try! rep.representation(using: .png, properties: [:])!.write(to: URL(fileURLWithPath: freezePath))
        }
        savedFreeze = true
    }
    frameIdx += 1
}

if !savedFreeze, let fci = lastCI, let cg = ciCtx.createCGImage(fci, from: bounds) {
    let rep = NSBitmapImageRep(cgImage: cg)
    try! rep.representation(using: .png, properties: [:])!.write(to: URL(fileURLWithPath: freezePath))
}

writerIn.markAsFinished()
let sem = DispatchSemaphore(value: 0)
writer.finishWriting { sem.signal() }
sem.wait()
print("zoom_intro ok: \(frameIdx) frames -> \(outPath)")
