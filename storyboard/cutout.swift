// cutout IN OUT.png : lifts the main subject (a product) off its background with Apple Vision (macOS 14 or later) and
// writes it as a see-through PNG cropped to it. Built by ugc.py the first time a product photo is added (swiftc).
// cutout --face A.png B.png ... : prints "x0 y0 x1 y1", the box (0-1, from the top left) around the faces found in all
// the pictures together, or "none".
// cutout --masks IN OUTPREFIX : a full-size mask for each thing that stands out (see below).
import Foundation
import Vision
import CoreImage
import CoreImage.CIFilterBuiltins
import ImageIO
import UniformTypeIdentifiers

let a = CommandLine.arguments
if a.count >= 3 && a[1] == "--face" {
  var box: CGRect? = nil
  for path in a[2...] {
    guard let s = CGImageSourceCreateWithURL(URL(fileURLWithPath: path) as CFURL, nil),
          let im = CGImageSourceCreateImageAtIndex(s, 0, nil) else { continue }
    let fr = VNDetectFaceRectanglesRequest()
    try? VNImageRequestHandler(cgImage: im, options: [:]).perform([fr])
    for f in fr.results ?? [] {
      let r = CGRect(x: f.boundingBox.minX, y: 1 - f.boundingBox.maxY, width: f.boundingBox.width, height: f.boundingBox.height)
      box = box.map { $0.union(r) } ?? r
    }
  }
  if let r = box { print(String(format: "%.4f %.4f %.4f %.4f", r.minX, r.minY, r.maxX, r.maxY)) } else { print("none") }
  exit(0)
}
if a.count == 4 && a[1] == "--masks" {
  // cutout --masks IN OUTPREFIX : one mask per thing that stands out, as big as the picture (white where it is),
  // written as OUTPREFIX_1.png, OUTPREFIX_2.png ...; prints how many
  guard let s = CGImageSourceCreateWithURL(URL(fileURLWithPath: a[2]) as CFURL, nil),
        let im = CGImageSourceCreateImageAtIndex(s, 0, nil) else { exit(3) }
  let rq = VNGenerateForegroundInstanceMaskRequest()
  let hd = VNImageRequestHandler(cgImage: im, options: [:])
  do { try hd.perform([rq]) } catch { exit(4) }
  guard let res = rq.results?.first else { print(0); exit(0) }
  var n = 0
  for inst in res.allInstances {
    guard let buf = try? res.generateScaledMaskForImage(forInstances: IndexSet(integer: inst), from: hd) else { continue }
    let ci = CIImage(cvPixelBuffer: buf)
    guard let cg = CIContext().createCGImage(ci, from: ci.extent, format: .L8, colorSpace: CGColorSpace(name: CGColorSpace.linearGray)) else { continue }
    n += 1
    guard let d = CGImageDestinationCreateWithURL(URL(fileURLWithPath: "\(a[3])_\(n).png") as CFURL, UTType.png.identifier as CFString, 1, nil) else { exit(7) }
    CGImageDestinationAddImage(d, cg, nil)
    CGImageDestinationFinalize(d)
  }
  print(n)
  exit(0)
}
guard a.count == 3 else { FileHandle.standardError.write("usage: cutout IN OUT.png\n".data(using: .utf8)!); exit(2) }
guard let src = CGImageSourceCreateWithURL(URL(fileURLWithPath: a[1]) as CFURL, nil),
      let cg = CGImageSourceCreateImageAtIndex(src, 0, [kCGImageSourceShouldAllowFloat: false] as CFDictionary) else {
  FileHandle.standardError.write("can't read picture\n".data(using: .utf8)!); exit(3) }
let props = CGImageSourceCopyPropertiesAtIndex(src, 0, nil) as? [CFString: Any]
let orient = CGImagePropertyOrientation(rawValue: (props?[kCGImagePropertyOrientation] as? UInt32) ?? 1) ?? .up
let req = VNGenerateForegroundInstanceMaskRequest()
let h = VNImageRequestHandler(cgImage: cg, orientation: orient, options: [:])
do { try h.perform([req]) } catch { FileHandle.standardError.write("vision: \(error)\n".data(using: .utf8)!); exit(4) }
guard let r = req.results?.first, !r.allInstances.isEmpty else { FileHandle.standardError.write("no subject found\n".data(using: .utf8)!); exit(5) }
let buf = try r.generateMaskedImage(ofInstances: r.allInstances, from: h, croppedToInstancesExtent: true)
let ci = CIImage(cvPixelBuffer: buf)
let ctx = CIContext()
guard let out = ctx.createCGImage(ci, from: ci.extent, format: .RGBA8, colorSpace: CGColorSpace(name: CGColorSpace.sRGB)) else { exit(6) }
guard let dst = CGImageDestinationCreateWithURL(URL(fileURLWithPath: a[2]) as CFURL, UTType.png.identifier as CFString, 1, nil) else { exit(7) }
CGImageDestinationAddImage(dst, out, nil)
exit(CGImageDestinationFinalize(dst) ? 0 : 8)
