import AVFAudio
import Foundation
import SkalaCore

@MainActor
final class AudioCapture {
    enum StopReason {
        case interruption, configurationChange
    }

    private enum CaptureError: Error {
        case inputUnavailable
    }

    private let engine = AVAudioEngine()
    private var tap: TapConverter?
    private var observers: [NSObjectProtocol] = []
    var onStopped: ((StopReason) -> Void)?
    var onInterruptionEnded: ((Bool) -> Void)?

    init() {
        let center = NotificationCenter.default
        observers.append(center.addObserver(forName: AVAudioSession.interruptionNotification,
                                            object: nil, queue: .main) { [weak self] notification in
            guard let raw = notification.userInfo?[AVAudioSessionInterruptionTypeKey] as? UInt,
                  let event = AVAudioSession.InterruptionType(rawValue: raw) else { return }
            let options = AVAudioSession.InterruptionOptions(
                rawValue: notification.userInfo?[AVAudioSessionInterruptionOptionKey] as? UInt ?? 0
            )
            Task { @MainActor in
                switch event {
                case .began: self?.interrupt(.interruption)
                case .ended: self?.onInterruptionEnded?(options.contains(.shouldResume))
                @unknown default: break
                }
            }
        })
        observers.append(center.addObserver(forName: .AVAudioEngineConfigurationChange,
                                            object: engine, queue: .main) { [weak self] _ in
            Task { @MainActor in self?.interrupt(.configurationChange) }
        })
    }

    deinit {
        for observer in observers { NotificationCenter.default.removeObserver(observer) }
    }

    var permission: PermissionState {
        switch AVAudioApplication.shared.recordPermission {
        case .undetermined: return .notAsked
        case .granted: return .granted
        case .denied: return .denied
        @unknown default: return .denied
        }
    }

    var isRunning: Bool { tap != nil && engine.isRunning }

    func requestPermission() async {
        _ = await AVAudioApplication.requestRecordPermission()
    }

    func start(_ receive: @escaping @Sendable (Data) -> Void) throws {
        stopEngine()
        let session = AVAudioSession.sharedInstance()
        try session.setCategory(.playAndRecord, mode: .default, options: [.mixWithOthers, .defaultToSpeaker])
        try session.setPrefersNoInterruptionsFromSystemAlerts(true)
        try session.setActive(true)

        let input = engine.inputNode
        let source = input.outputFormat(forBus: 0)
        guard source.sampleRate > 0, source.channelCount > 0,
              let output = AVAudioFormat(commonFormat: .pcmFormatInt16, sampleRate: 16_000,
                                         channels: 1, interleaved: true),
              let converter = AVAudioConverter(from: source, to: output) else {
            throw CaptureError.inputUnavailable
        }
        if source.channelCount > 1 { converter.channelMap = [0] }
        let helper = TapConverter(converter: converter, format: output, receive: receive)
        tap = helper
        input.installTap(onBus: 0, bufferSize: AVAudioFrameCount(source.sampleRate / 10),
                         format: source, block: Self.tapBlock(helper))
        engine.prepare()
        do {
            try engine.start()
        } catch {
            stopEngine()
            throw error
        }
    }

    func stop() {
        stopEngine()
        try? AVAudioSession.sharedInstance().setActive(false, options: .notifyOthersOnDeactivation)
    }

    func takePeaks() -> [Int] {
        tap?.takePeaks() ?? []
    }

    func meterBars() -> [Int] {
        LiveCardRules.bars(from: tap?.recentPeaks() ?? [])
    }

    private func interrupt(_ reason: StopReason) {
        guard tap != nil else { return }
        stopEngine()
        onStopped?(reason)
    }

    private func stopEngine() {
        guard let tap else { return }
        tap.stop()
        self.tap = nil
        engine.inputNode.removeTap(onBus: 0)
        engine.stop()
    }

    private nonisolated static func tapBlock(_ helper: TapConverter) -> AVAudioNodeTapBlock {
        { input, _ in helper.convert(input) }
    }
}

private final class TapConverter: @unchecked Sendable {
    private let converter: AVAudioConverter
    private let format: AVAudioFormat
    private let receive: @Sendable (Data) -> Void
    private let lock = NSLock()
    private var stopped = false
    private var peaks: [Int] = []
    private var meterPeaks: [Int] = []

    init(converter: AVAudioConverter, format: AVAudioFormat, receive: @escaping @Sendable (Data) -> Void) {
        self.converter = converter
        self.format = format
        self.receive = receive
    }

    func stop() {
        lock.withLock {
            stopped = true
            peaks.removeAll()
            meterPeaks.removeAll()
        }
    }

    func takePeaks() -> [Int] {
        lock.withLock {
            let values = peaks
            peaks.removeAll()
            return values
        }
    }

    func recentPeaks() -> [Int] {
        lock.withLock { meterPeaks }
    }

    func convert(_ input: AVAudioPCMBuffer) {
        lock.withLock {
            guard !stopped, input.frameLength > 0, input.format.sampleRate > 0 else { return }
            let estimated = ceil(Double(input.frameLength) * format.sampleRate / input.format.sampleRate) * 2
            guard estimated >= 1, estimated <= Double(AVAudioFrameCount.max),
                  let output = AVAudioPCMBuffer(pcmFormat: format, frameCapacity: AVAudioFrameCount(estimated))
            else { return }
            var supplied = false
            var error: NSError?
            let status = converter.convert(to: output, error: &error) { _, inputStatus in
                if supplied {
                    inputStatus.pointee = .noDataNow
                    return nil
                }
                supplied = true
                inputStatus.pointee = .haveData
                return input
            }
            guard status != .error, error == nil, output.frameLength > 0,
                  let samples = output.int16ChannelData?[0] else { return }
            let data = Data(bytes: samples, count: Int(output.frameLength) * MemoryLayout<Int16>.size)
            let peak = LiveCardRules.peak(of: data)
            peaks.append(peak)
            meterPeaks.append(peak)
            if meterPeaks.count > LiveCardRules.barCount { meterPeaks.removeFirst() }
            if peaks.count > LiveCardRules.maxPendingPeaks {
                peaks.removeFirst(peaks.count - LiveCardRules.maxPendingPeaks)
            }
            receive(data)
        }
    }
}
