import Foundation
import Vision
import CoreImage
import AppKit
import CoreImage.CIFilterBuiltins

// Usage:
//   cutout_vision <input.png> <out_fg_rgba.png> <out_mask.png> [erode_px] [shadow_alpha] [ground_shadow_alpha]
// Uses Apple Silicon native VNGenerateForegroundInstanceMaskRequest (macOS 14+),
// applies gentle edge erosion (eliminates 1-2px background halo on fingers/hair),
// adds subtle foreground subject pop + soft body 3D drop shadow + auto-detected foot grounding shadow!

guard CommandLine.arguments.count >= 4 else {
    fputs("Usage: cutout_vision <in.png> <out_fg.png> <out_mask.png> [erode=0.9] [body_shadow=0.36] [foot_shadow=0.48]\n", stderr)
    exit(1)
}

let inPath = CommandLine.arguments[1]
let outFgPath = CommandLine.arguments[2]
let outMaskPath = CommandLine.arguments[3]
let erodePx = CommandLine.arguments.count > 4 ? (Double(CommandLine.arguments[4]) ?? 0.9) : 0.9
let bodyShadowAlpha = CommandLine.arguments.count > 5 ? (Double(CommandLine.arguments[5]) ?? 0.36) : 0.36
let footShadowAlpha = CommandLine.arguments.count > 6 ? (Double(CommandLine.arguments[6]) ?? 0.48) : 0.48

guard let orig = CIImage(contentsOf: URL(fileURLWithPath: inPath)) else {
    fputs("Failed to open image: \(inPath)\n", stderr)
    exit(1)
}

let ext = orig.extent
let handler = VNImageRequestHandler(ciImage: orig, options: [:])
let ctx = CIContext(options: [.useSoftwareRenderer: false])

func savePNG(_ img: CIImage, to path: String) {
    guard let cg = ctx.createCGImage(img, from: ext) else {
        fputs("CGImage render failed\n", stderr)
        exit(1)
    }
    let rep = NSBitmapImageRep(cgImage: cg)
    guard let data = rep.representation(using: .png, properties: [:]) else {
        fputs("PNG encode failed\n", stderr)
        exit(1)
    }
    try! data.write(to: URL(fileURLWithPath: path))
}

guard #available(macOS 14.0, *) else {
    fputs("macOS 14+ required for VNGenerateForegroundInstanceMaskRequest\n", stderr)
    exit(2)
}

let req = VNGenerateForegroundInstanceMaskRequest()
try! handler.perform([req])
guard let result = req.results?.first else {
    fputs("No foreground subject detected\n", stderr)
    exit(3)
}

let maskPB = try! result.generateScaledMaskForImage(forInstances: result.allInstances, from: handler)
var rawMask = CIImage(cvPixelBuffer: maskPB)
let sx = ext.width / rawMask.extent.width
let sy = ext.height / rawMask.extent.height
if abs(sx - 1.0) > 0.001 || abs(sy - 1.0) > 0.001 {
    rawMask = rawMask.transformed(by: CGAffineTransform(scaleX: sx, y: sy))
}
rawMask = rawMask.cropped(to: ext)

// Edge erosion (kills 1-2px background halo on fingertips/hair) + soft anti-alias feather
let eroded: CIImage
if erodePx > 0.05 {
    eroded = rawMask.clampedToExtent()
        .applyingFilter("CIMorphologyMinimum", parameters: [kCIInputRadiusKey: erodePx])
        .cropped(to: ext)
} else {
    eroded = rawMask
}
let cleanMask = eroded.clampedToExtent()
    .applyingFilter("CIGaussianBlur", parameters: [kCIInputRadiusKey: 0.45])
    .cropped(to: ext)

savePNG(cleanMask, to: outMaskPath)

// Detect bottom-most foreground pixels (feet/shoes) only if subject doesn't touch bottom frame edge!
let maskCG = ctx.createCGImage(cleanMask, from: ext)!
let mw = maskCG.width
let mh = maskCG.height
var buf = [UInt8](repeating: 0, count: mw * mh)
let bctx = CGContext(
    data: &buf, width: mw, height: mh,
    bitsPerComponent: 8, bytesPerRow: mw,
    space: CGColorSpaceCreateDeviceGray(), bitmapInfo: 0
)!
bctx.draw(maskCG, in: CGRect(x: 0, y: 0, width: mw, height: mh))

var maxY = 0
var footXs: [Int] = []
for y in stride(from: mh - 1, through: 0, by: -1) {
    let row = y * mw
    for x in 0..<mw {
        if buf[row + x] > 128 {
            if maxY == 0 { maxY = y }
            if maxY - y <= 40 { footXs.append(x) }
        }
    }
    if maxY > 0 && maxY - y > 45 { break }
}

// Foreground subtle brightness/vibrancy lift
let colorCtrl = CIFilter.colorControls()
colorCtrl.inputImage = orig
colorCtrl.brightness = 0.025
colorCtrl.contrast = 1.05
colorCtrl.saturation = 1.08
let lifted = colorCtrl.outputImage!.cropped(to: ext)

let clearBg = CIImage(color: CIColor(red: 0, green: 0, blue: 0, alpha: 0)).cropped(to: ext)
let fgMasked = CIFilter.blendWithMask()
fgMasked.inputImage = lifted
fgMasked.backgroundImage = clearBg
fgMasked.maskImage = cleanMask
let cleanFG = fgMasked.outputImage!.cropped(to: ext)

// Soft body 3D drop shadow
var shadowLayer = clearBg
if bodyShadowAlpha > 0.01 {
    let sMask = cleanMask.clampedToExtent()
        .applyingFilter("CIGaussianBlur", parameters: [kCIInputRadiusKey: 16.0])
        .cropped(to: ext)
    let sCol = CIImage(color: CIColor(red: 0, green: 0, blue: 0, alpha: CGFloat(bodyShadowAlpha))).cropped(to: ext)
    let sb = CIFilter.blendWithMask()
    sb.inputImage = sCol
    sb.backgroundImage = clearBg
    sb.maskImage = sMask
    shadowLayer = sb.outputImage!.cropped(to: ext)
}

// Add soft grounding contact shadow ONLY when full body/shoes float above bottom edge (maxY < 94% of height)
if footShadowAlpha > 0.01 && maxY > 0 && Double(maxY) < Double(mh) * 0.94 && !footXs.isEmpty {
    let fcx = Double(footXs.reduce(0, +)) / Double(footXs.count)
    let fciY = Double(mh) - Double(maxY)
    let spanX = max(80.0, Double((footXs.max() ?? 0) - (footXs.min() ?? 0)) * 0.95)
    let rad = CIFilter.radialGradient()
    rad.center = .zero
    rad.radius0 = Float(spanX * 0.14)
    rad.radius1 = Float(spanX * 1.05)
    rad.color0 = CIColor(red: 0, green: 0, blue: 0, alpha: CGFloat(footShadowAlpha))
    rad.color1 = CIColor(red: 0, green: 0, blue: 0, alpha: 0.0)
    let fShadow = rad.outputImage!
        .transformed(by: CGAffineTransform(scaleX: 1.0, y: 0.34))
        .transformed(by: CGAffineTransform(translationX: CGFloat(fcx), y: CGFloat(fciY + 6.0)))
        .cropped(to: ext)
    shadowLayer = shadowLayer.composited(over: fShadow).cropped(to: ext)
}

let finalFG = cleanFG.composited(over: shadowLayer).cropped(to: ext)
savePNG(finalFG, to: outFgPath)
print("{\"status\":\"ok\",\"instances\":\(result.allInstances.count),\"width\":\(Int(ext.width)),\"height\":\(Int(ext.height)),\"foot_y_ratio\":\(Double(maxY)/Double(mh))}")
