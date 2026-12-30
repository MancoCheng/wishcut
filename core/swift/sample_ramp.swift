import Foundation
import AVFoundation
import CoreImage

// Sample exact speed-ramped frames from an optical-flow interpolated video stream!
// Usage: sample_ramp <in_highfps.mp4> <schedule.txt> <out.mp4> <W> <H> <in_fps> <out_fps>

guard CommandLine.arguments.count >= 8 else {
    fputs("Usage: sample_ramp <in.mp4> <schedule.txt> <out.mp4> <W> <H> <in_fps> <out_fps>\n", stderr)
    exit(1)
}

let inPath = CommandLine.arguments[1]
let schedulePath = CommandLine.arguments[2]
let outPath = CommandLine.arguments[3]
let W = Int(CommandLine.arguments[4])!
let H = Int(CommandLine.arguments[5])!
let inFPS = Double(CommandLine.arguments[6])!
let outFPS = Double(CommandLine.arguments[7])!

let targetTimes: [Double] = try! String(contentsOfFile: schedulePath, encoding: .utf8)
    .split(separator: "\n")
    .map { Double($0.split(separator: " ")[0])! }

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

if FileManager.default.fileExists(atPath: outPath) {
    try? FileManager.default.removeItem(atPath: outPath)
}

let writer = try! AVAssetWriter(outputURL: URL(fileURLWithPath: outPath), fileType: .mp4)
let videoSettings: [String: Any] = [
    AVVideoCodecKey: AVVideoCodecType.h264,
    AVVideoWidthKey: W,
    AVVideoHeightKey: H,
    AVVideoCompressionPropertiesKey: [
        AVVideoAverageBitRateKey: 24_000_000,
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

var outIdx = 0
var firstPts: Double? = nil
var prevSbuf: CMSampleBuffer? = nil
var prevPB: CVPixelBuffer? = nil
var prevT: Double = 0.0
let totalOut = targetTimes.count

// Sample by true frame presentation timestamps (works for 24/30/60/120/180fps and VFR!)
while outIdx < totalOut, let sbuf = readerOut.copyNextSampleBuffer() {
    guard let pb = CMSampleBufferGetImageBuffer(sbuf) else { continue }
    let rawPts = CMTimeGetSeconds(CMSampleBufferGetPresentationTimeStamp(sbuf))
    if firstPts == nil { firstPts = rawPts }
    let curT = max(0.0, rawPts - (firstPts ?? 0.0))

    if prevPB == nil {
        while outIdx < totalOut && targetTimes[outIdx] <= curT {
            while !writerIn.isReadyForMoreMediaData { Thread.sleep(forTimeInterval: 0.002) }
            pbAdaptor.append(pb, withPresentationTime: CMTime(value: CMTimeValue(outIdx), timescale: CMTimeScale(outFPS)))
            outIdx += 1
        }
    } else {
        while outIdx < totalOut && targetTimes[outIdx] <= curT {
            let t = targetTimes[outIdx]
            let chosen = (t - prevT) <= (curT - t) ? prevPB! : pb
            while !writerIn.isReadyForMoreMediaData { Thread.sleep(forTimeInterval: 0.002) }
            pbAdaptor.append(chosen, withPresentationTime: CMTime(value: CMTimeValue(outIdx), timescale: CMTimeScale(outFPS)))
            outIdx += 1
        }
    }
    prevSbuf = sbuf
    prevPB = pb
    prevT = curT
}
// Pad any trailing frame if source ended slightly early
if let lp = prevPB {
    while outIdx < totalOut {
        while !writerIn.isReadyForMoreMediaData { Thread.sleep(forTimeInterval: 0.002) }
        pbAdaptor.append(lp, withPresentationTime: CMTime(value: CMTimeValue(outIdx), timescale: CMTimeScale(outFPS)))
        outIdx += 1
    }
}
_ = prevSbuf

writerIn.markAsFinished()
let sem = DispatchSemaphore(value: 0)
writer.finishWriting { sem.signal() }
sem.wait()
print("sample_ramp ok: \(outIdx) frames -> \(outPath)")
