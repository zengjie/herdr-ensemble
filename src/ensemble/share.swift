// Offline rendering with the system General MIDI bank. Run inside a private temporary directory.
import Accelerate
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
func aac(_ format: AVAudioFormat) throws -> AVAudioFile {
    try AVAudioFile(forWriting: file("audio.m4a"), settings: [
        AVFormatIDKey: kAudioFormatMPEG4AAC, AVSampleRateKey: format.sampleRate,
        AVNumberOfChannelsKey: 2, AVEncoderBitRateKey: 128000])
}

func synthesize(_ wav: Bool) throws -> Double {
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
    let duration = ceil(length * fps) / fps
    do {
        let audio = wav ? try AVAudioFile(forWriting: file("render.wav"), settings: [
            AVFormatIDKey: kAudioFormatLinearPCM, AVSampleRateKey: 44100, AVNumberOfChannelsKey: 2,
            AVLinearPCMBitDepthKey: 16, AVLinearPCMIsFloatKey: false]) : try aac(format)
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
    return length
}

// Use the same PCM samples for the AAC track and the animation. A fast
// envelope drives the ribbon, a slow one controls the light and dust.
struct Level {
    var fast = 0.0, slow = 0.0, onset = 0.0
}
var levels = [Level]()
func soundtrack() throws -> Double {
    let source = try AVAudioFile(forReading: file("take.wav"))
    let format = source.processingFormat
    let audio = try aac(format)
    let samples = AVAudioFrameCount((format.sampleRate / fps).rounded())
    let buffer = AVAudioPCMBuffer(pcmFormat: format, frameCapacity: samples)!
    var level = Level()
    while source.framePosition < source.length {
        try source.read(into: buffer)
        if buffer.frameLength == 0 { throw CocoaError(.fileReadCorruptFile) }
        try audio.write(from: buffer)
        let channels = buffer.floatChannelData!
        var energy = 0.0
        for channel in 0..<Int(format.channelCount) {
            var rms: Float = 0
            vDSP_rmsqv(channels[channel], 1, &rms, vDSP_Length(buffer.frameLength))
            energy += Double(rms) / Double(format.channelCount)
        }
        let value = min(1, 2.8 * energy)
        level.onset = max(level.onset * 0.81, value - level.fast)
        level.fast += (value - level.fast) * (value > level.fast ? 0.28 : 0.135)
        level.slow += (value - level.slow) * 0.045
        levels.append(level)
    }
    return Double(source.length) / format.sampleRate
}

func ease(_ t: Double) -> Double {
    let x = min(1, max(0, t))
    return x * x * (3 - 2 * x)
}

let rgb = CGColorSpaceCreateDeviceRGB()
let center = CGPoint(x: 540, y: 304)
let bounds = CGRect(x: 0, y: 0, width: 1080, height: 608)
func overlay() -> CGImage {
    let g = CGContext(data: nil, width: 1080, height: 608, bitsPerComponent: 8, bytesPerRow: 0,
                      space: rgb, bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)!
    let shade = NSColor(calibratedRed: 0.018, green: 0.025, blue: 0.075, alpha: 1)
    let edges = [0.8, 0.49, 0.01, 0.05, 0.83].map { shade.withAlphaComponent($0).cgColor }
    let scrim = CGGradient(colorsSpace: rgb, colors: edges as CFArray, locations: nil)!
    g.drawLinearGradient(scrim, start: .zero, end: CGPoint(x: 0, y: 608), options: [])
    let vignette = CGGradient(colorsSpace: rgb, colors: [shade.withAlphaComponent(0).cgColor,
                             shade.withAlphaComponent(0.42).cgColor] as CFArray, locations: nil)!
    g.drawRadialGradient(vignette, startCenter: center, startRadius: 155, endCenter: center,
                         endRadius: 645, options: [])
    return g.makeImage()!
}

struct Mote {
    let phase, x, y, radius: Double
    let glow: CGGradient
}

// Prefer a bright, saturated accent (candlelight, sunset) to the white paper.
func accent(_ bitmap: NSBitmapImageRep) -> NSColor {
    var best = NSColor.white
    var score = 0.0
    for x in stride(from: 0, to: bitmap.pixelsWide, by: 24) {
        for y in stride(from: 0, to: bitmap.pixelsHigh, by: 24) {
            guard let sample = bitmap.colorAt(x: x, y: y)?.usingColorSpace(.deviceRGB) else { continue }
            let weight = sample.brightnessComponent * (0.45 + sample.saturationComponent)
            if weight > score { best = sample; score = weight }
        }
    }
    return best.blended(withFraction: 0.38, of: .white) ?? best
}

func particles(_ bitmap: NSBitmapImageRep) -> [Mote] {
    // Fixed low-discrepancy positions, tinted from the same points on the cover.
    return (0..<24).map { i in
        let x = Double(i * 431 % 1080), y = Double(i * 193 % 608)
        let color = bitmap.colorAt(x: Int(x * Double(bitmap.pixelsWide) / 1080),
                                   y: Int(y * Double(bitmap.pixelsHigh) / 608)) ?? .white
        let tint = color.blended(withFraction: 0.68, of: .white) ?? .white
        let colors = [0.87, 0.39, 0.09, 0].map { tint.withAlphaComponent($0).cgColor }
        return Mote(phase: Double(i) * 2.4, x: x, y: y, radius: i % 5 == 0 ? 15 : Double(i % 4 + 4),
                    glow: CGGradient(colorsSpace: rgb, colors: colors as CFArray, locations: [0, 0.18, 0.45, 1])!)
    }
}

func backdrop(_ g: CGContext, _ image: NSImage, _ now: Double, _ level: Level, _ end: Double) {
    let size = image.size
    let progress = ease(now / duration)
    let scale = max(1080 / size.width, 608 / size.height) * (1.015 + 0.07 * progress)
    let w = size.width * scale, h = size.height * scale
    image.draw(in: CGRect(x: (1080-w) * (0.35 + progress * 0.32), y: (608-h)/2, width: w, height: h))
    g.setFillColor(gray: 0, alpha: 0.063 * (1 - level.slow))
    g.fill(bounds)
    g.draw(shading!, in: bounds)
    let t = now - 0.5 * pow(max(0, now - duration + 2), 2) / 2
    for mote in dust {
        let point = CGPoint(x: mote.x + 48 * sin(mote.phase + 0.08*t), y: mote.y + 53 * sin(0.13*t + mote.phase))
        g.setAlpha(end * (0.23 + 0.25 * level.slow) * (0.7 + 0.3 * sin(t + mote.phase)))
        g.drawRadialGradient(mote.glow, startCenter: point, startRadius: 0, endCenter: point,
                             endRadius: mote.radius * (1 + 0.52 * level.fast), options: [])
    }
    g.setAlpha(1)
}

func ribbon(_ g: CGContext, _ index: Int, _ opacity: Double, _ settle: Double) {
    let path = CGMutablePath()
    let level = levels[index]
    for i in 0...76 {
        let u = Double(i - 38) / 38
        let delayed = levels[max(0, index - Int(abs(u) * 16))]
        let amplitude = 7 + settle * (1 - u*u) * (87 * level.fast + 35 * delayed.onset)
        let x = 122 + Double(i) * 11
        path.move(to: CGPoint(x: x, y: 130 - amplitude/2))
        path.addLine(to: CGPoint(x: x, y: 130 + amplitude/2))
    }
    g.setLineCap(.round)
    // Concentric strokes soften both edges and keep the glow local to each onset.
    for (width, alpha) in [(27.0, 0.022), (18.0, 0.04), (12.0, 0.08), (9.0, 0.12),
                           (7.0, 0.18), (5.0, 0.27), (3.0, 0.19)] {
        g.setStrokeColor(tint.withAlphaComponent(alpha * opacity).cgColor)
        g.setLineWidth(width)
        g.addPath(path)
        g.strokePath()
    }
}

let fps = Double(CommandLine.arguments[1])!
let speed = Double(CommandLine.arguments[2])!
let maxWidth = Double(CommandLine.arguments[3])!
if CommandLine.arguments.last == "wav" {
    _ = try synthesize(true)
    exit(0)
}
let scored = CommandLine.arguments.last == "cover"
let cover = scored ? NSImage(contentsOf: file("cover")) : nil
if scored && cover == nil { throw CocoaError(.fileReadCorruptFile) }
let shading = scored ? overlay() : nil
let bitmap = cover.flatMap { $0.tiffRepresentation }.flatMap { NSBitmapImageRep(data: $0) }
let tint = bitmap.map(accent) ?? NSColor.white
let dust = bitmap.map(particles) ?? []
let pass = scored ? Double(CommandLine.arguments[5])! : 0
let comments = try JSONDecoder().decode([Comment].self, from: Data(contentsOf: file("comments.json")))
let frames = try JSONDecoder().decode([Frame].self, from: Data(contentsOf: file("frames.json")))
let length = try scored ? soundtrack() : synthesize(false)
let frameCount = Int(ceil(length * fps))
let duration = scored || comments.isEmpty ? length : Double(frameCount) / fps
let width = 1080, height = comments.isEmpty ? 608 : 844
let writer = try AVAssetWriter(url: file("video.mov"), fileType: .mov)
let input = AVAssetWriterInput(mediaType: .video, outputSettings: [
    AVVideoCodecKey: AVVideoCodecType.h264, AVVideoWidthKey: width, AVVideoHeightKey: height,
    AVVideoCompressionPropertiesKey: [AVVideoAllowFrameReorderingKey: scored, AVVideoAverageBitRateKey: scored ? 370000 : comments.isEmpty ? 960000 : 3000000]])
let adaptor = AVAssetWriterInputPixelBufferAdaptor(assetWriterInput: input, sourcePixelBufferAttributes: [
    kCVPixelBufferPixelFormatTypeKey as String: kCVPixelFormatType_32BGRA,
    kCVPixelBufferWidthKey as String: width, kCVPixelBufferHeightKey as String: height])
writer.add(input)
guard writer.startWriting() else { throw writer.error ?? CocoaError(.fileWriteUnknown) }
writer.startSession(atSourceTime: .zero)
func time(_ seconds: Double) -> CMTime { CMTime(seconds: seconds, preferredTimescale: scored ? 14112000 : 600) }
// Static pages need only one frame per note. Round the end to a whole frame for constant-rate video.
let times = comments.isEmpty && !scored ? frames.map { $0.start } : (0..<frameCount).map { Double($0) / fps }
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
        let fade = ease((duration-now)/1.7)
        if let cover = cover {
            let index = min(levels.count - 1, Int((now * fps).rounded()))
            backdrop(ctx, cover, now, levels[index], fade)
            let blend = ease(now-pass)
            ctx.saveGState()
            ctx.clip(to: CGRect(x: 0, y: 350, width: 1080, height: 258))
            image.draw(in: bounds)
            ctx.restoreGState()
            if blend < 1 {
                ctx.saveGState()
                ctx.clip(to: CGRect(x: 0, y: 0, width: 1080, height: 350))
                image.draw(in: bounds, from: .zero, operation: .sourceOver, fraction: 1-blend)
                ctx.restoreGState()
            }
            if blend > 0 { ribbon(ctx, index, blend, fade) }
        } else {
            image.draw(in: CGRect(x: 0, y: 0, width: width, height: height))
        }
        if !scored || now < pass {
            NSColor.systemYellow.withAlphaComponent(0.65).setFill()
            NSBezierPath(ovalIn: CGRect(x: frame.x-22, y: Double(height)-frame.y-22, width: 44, height: 44)).fill()
        }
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
        if scored && (now < 1 || fade < 1) {
            ctx.setFillColor(gray: 0, alpha: 1 - ease(now) * fade)
            ctx.fill(bounds)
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
