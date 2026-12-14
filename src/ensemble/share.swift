// Offline rendering with the system General MIDI bank. Run inside a private temporary directory.
import AppKit
import AVFoundation

func file(_ name: String) -> URL { URL(fileURLWithPath: name) }
struct Frame: Decodable {
    let start: Double
    let x, y: Double
    let page: Int
}
struct Comment: Decodable {
    let text: String
    let start, top: Double
    let fixed: Bool
    let tint: Int
}
let comments = try JSONDecoder().decode([Comment].self, from: Data(contentsOf: file("comments.json")))
let frames = try JSONDecoder().decode([Frame].self, from: Data(contentsOf: file("frames.json")))
let fps = Double(CommandLine.arguments[1])!
let speed = Double(CommandLine.arguments[2])!
let maxWidth = Double(CommandLine.arguments[3])!
let engine = AVAudioEngine()
let synth = AVAudioUnitSampler()
engine.attach(synth)
let format = AVAudioFormat(standardFormatWithSampleRate: 44100, channels: 2)!
engine.connect(synth, to: engine.mainMixerNode, format: format)
let bank = file("/System/Library/Components/CoreAudio.component/Contents/Resources/gs_instruments.dls")
try synth.loadSoundBankInstrument(at: bank, program: UInt8(CommandLine.arguments[4])!,
                                 bankMSB: UInt8(kAUSampler_DefaultMelodicBankMSB), bankLSB: 0)
synth.masterGain = 6
let seq = AVAudioSequencer(audioEngine: engine)
try seq.load(from: file("score.mid"))
seq.tracks[0].destinationAudioUnit = synth
try engine.enableManualRenderingMode(.offline, format: format, maximumFrameCount: 1024)
try engine.start()
try seq.start()
let length = seq.tracks[0].lengthInSeconds + 0.4
let frameCount = Int(ceil(length * fps))
let duration = comments.isEmpty ? length : Double(frameCount) / fps
do {
    let settings: [String: Any] = [AVFormatIDKey: kAudioFormatMPEG4AAC, AVSampleRateKey: 44100,
                                   AVNumberOfChannelsKey: 2, AVEncoderBitRateKey: 128000]
    let audio = try AVAudioFile(forWriting: file("audio.m4a"), settings: settings)
    let buffer = AVAudioPCMBuffer(pcmFormat: format, frameCapacity: 1024)!
    while engine.manualRenderingSampleTime < Int64(duration * format.sampleRate) {
        switch try engine.renderOffline(1024, to: buffer) {
        case .success: try audio.write(from: buffer)
        case .cannotDoInCurrentContext: continue
        default: throw CocoaError(.fileWriteUnknown)
        }
    }
}
seq.stop()
engine.stop()

let width = 1080, height = comments.isEmpty ? 608 : 844
let writer = try AVAssetWriter(url: file("video.mov"), fileType: .mov)
let input = AVAssetWriterInput(mediaType: .video, outputSettings: [
    AVVideoCodecKey: AVVideoCodecType.h264, AVVideoWidthKey: width, AVVideoHeightKey: height,
    AVVideoCompressionPropertiesKey: [AVVideoAllowFrameReorderingKey: false, AVVideoAverageBitRateKey: comments.isEmpty ? 960000 : 3000000]])
let adaptor = AVAssetWriterInputPixelBufferAdaptor(assetWriterInput: input, sourcePixelBufferAttributes: [
    kCVPixelBufferPixelFormatTypeKey as String: kCVPixelFormatType_32BGRA,
    kCVPixelBufferWidthKey as String: width, kCVPixelBufferHeightKey as String: height])
writer.add(input)
guard writer.startWriting() else { throw writer.error ?? CocoaError(.fileWriteUnknown) }
writer.startSession(atSourceTime: .zero)
func time(_ seconds: Double) -> CMTime { CMTime(value: Int64((seconds * 600).rounded()), timescale: 600) }
// Static pages need only one frame per note. Round the end to a whole frame for constant-rate video.
let times = comments.isEmpty ? frames.map { $0.start } : (0..<frameCount).map { Double($0) / fps }
let shadow = NSShadow()
shadow.shadowColor = NSColor.black
shadow.shadowOffset = NSSize(width: 0, height: -1)
shadow.shadowBlurRadius = 1
var note = 0, first = 0
var page = -1
var image: NSImage!
for now in times {
    while note + 1 < frames.count && frames[note + 1].start <= now { note += 1 }
    let frame = frames[note]
    if page != frame.page {
        page = frame.page
        image = NSImage(contentsOf: file("\(page).svg"))
    }
    while first < comments.count && comments[first].start + (Double(width) + maxWidth) / speed < now { first += 1 }
    while !input.isReadyForMoreMediaData && writer.status == .writing { usleep(1000) }
    try autoreleasepool {
        var pixel: CVPixelBuffer?
        CVPixelBufferPoolCreatePixelBuffer(nil, adaptor.pixelBufferPool!, &pixel)
        let p = pixel!
        CVPixelBufferLockBaseAddress(p, [])
        let ctx = CGContext(data: CVPixelBufferGetBaseAddress(p), width: width, height: height,
            bitsPerComponent: 8, bytesPerRow: CVPixelBufferGetBytesPerRow(p), space: CGColorSpaceCreateDeviceRGB(),
            bitmapInfo: CGBitmapInfo.byteOrder32Little.rawValue | CGImageAlphaInfo.premultipliedFirst.rawValue)!
        NSGraphicsContext.current = NSGraphicsContext(cgContext: ctx, flipped: false)
        image.draw(in: CGRect(x: 0, y: 0, width: width, height: height))
        NSColor.systemYellow.withAlphaComponent(0.65).setFill()
        NSBezierPath(ovalIn: CGRect(x: frame.x-22, y: Double(height)-frame.y-22, width: 44, height: 44)).fill()
        for line in comments.dropFirst(first) {
            if line.start > now { break }
            let elapsed = now - line.start
            if line.fixed && elapsed >= 2 { continue }
            let color: NSColor = line.fixed ? .systemYellow :
                line.tint == 1 ? .cyan : line.tint == 5 ? NSColor(red: 1, green: 0.65, blue: 0.8, alpha: 1) : .white
            let text = line.text as NSString
            var attributes: [NSAttributedString.Key: Any] = [
                .font: NSFont.systemFont(ofSize: 30, weight: .semibold),
                .foregroundColor: color, .shadow: shadow]
            let size = text.size(withAttributes: attributes)
            if size.width > maxWidth {
                attributes[.font] = NSFont.systemFont(ofSize: 30 * maxWidth / size.width, weight: .semibold)
            }
            let x = line.fixed ? (Double(width) - text.size(withAttributes: attributes).width) / 2
                               : Double(width) - elapsed * speed
            let y = line.fixed ? 14 : Double(height) - line.top - 37
            text.draw(at: CGPoint(x: x, y: y), withAttributes: attributes)
        }
        NSGraphicsContext.current = nil
        CVPixelBufferUnlockBaseAddress(p, [])
        guard adaptor.append(p, withPresentationTime: time(now)) else {
            throw writer.error ?? CocoaError(.fileWriteUnknown)
        }
    }
}
writer.endSession(atSourceTime: time(duration))
input.markAsFinished()
await writer.finishWriting()
if let error = writer.error { throw error }
let movie = AVMutableComposition()
for (name, type) in [("video.mov", AVMediaType.video), ("audio.m4a", .audio)] {
    let asset = AVURLAsset(url: file(name))
    let source = try await asset.loadTracks(withMediaType: type)[0]
    let track = movie.addMutableTrack(withMediaType: type, preferredTrackID: kCMPersistentTrackID_Invalid)!
    try track.insertTimeRange(CMTimeRange(start: .zero, duration: time(duration)), of: source, at: .zero)
}
let export = AVAssetExportSession(asset: movie, presetName: AVAssetExportPresetPassthrough)!
export.outputURL = file("share.mp4")
export.outputFileType = .mp4
await export.export()
if let error = export.error { throw error }
