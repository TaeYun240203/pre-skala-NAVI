import Foundation
import Observation
import SkalaCore

@MainActor
enum ListeningState {
    case off, listening, paused, rejected
}

@MainActor
enum PermissionState {
    case notAsked, granted, denied
}

@MainActor
@Observable
final class ListeningController {
    private static let catchUpFrameDelay: Duration = .milliseconds(25)
    private let spool: AudioSpool
    private let capture: AudioCapture
    private let location: LocationSource
    private let config: AppConfig
    private let login: LoginStore

    private(set) var state = ListeningState.off
    private(set) var stateSummary: String?
    private(set) var keywords: [String] = []
    private(set) var isRecording = false
    private(set) var rejection: String?
    private(set) var micWanted: Bool
    private(set) var locationWanted: Bool
    private(set) var micPermission = PermissionState.notAsked
    private(set) var locationPermission = PermissionState.notAsked
    var onListeningChanged: (() -> Void)?

    private var started = false
    private var sender: Task<Void, Never>?
    private var senderGeneration = 0
    private var locationTimer: Task<Void, Never>?
    private var micRequest: Task<Void, Never>?
    private var socket: AOMSocket?
    private var connectionFailure: AOMSocketError?
    private var lastLocationSent: ContinuousClock.Instant?
    private var backoff = Backoff()

    init(spool: AudioSpool, capture: AudioCapture, location: LocationSource,
         config: AppConfig, login: LoginStore) {
        self.spool = spool
        self.capture = capture
        self.location = location
        self.config = config
        self.login = login
        let defaults = UserDefaults.standard
        micWanted = defaults.object(forKey: "launchMicOn") as? Bool ?? true
        locationWanted = defaults.object(forKey: "launchLocationOn") as? Bool ?? true

        capture.onStopped = { [weak self] reason in
            guard let self else { return }
            self.isRecording = false
            self.keywords = []
            self.spool.endSegment()
            if reason == .configurationChange && self.state == .listening { self.startCapture() }
        }
        capture.onInterruptionEnded = { [weak self] shouldResume in
            guard let self, shouldResume, self.state == .listening else { return }
            if !self.capture.isRunning { self.startCapture() }
        }
        location.onAuthorizationChange = { [weak self] in
            guard let self, self.started else { return }
            self.locationPermission = self.location.permission
        }
        location.onUpdate = { [weak self] in
            Task { @MainActor in await self?.sendLocation(after: .seconds(1)) }
        }
    }

    func start() {
        guard !started else { return }
        started = true
        readPermissions()
        syncLocation()
        if micPermission == .granted { startWithMicPreference() }
    }

    func setMicOn(_ on: Bool) {
        micWanted = on
        if !on {
            if state == .listening { pause() }
            return
        }
        micPermission = capture.permission
        guard started else { return }
        switch micPermission {
        case .granted:
            if state != .listening { resume() }
        case .denied:
            break
        case .notAsked:
            guard micRequest == nil else { return }
            micRequest = Task { [weak self] in
                guard let self else { return }
                await self.capture.requestPermission()
                guard !Task.isCancelled else { return }
                self.micRequest = nil
                self.micPermission = self.capture.permission
                if self.started && self.micWanted && self.micPermission == .granted {
                    self.resume()
                }
            }
        }
    }

    func setLocationOn(_ on: Bool) {
        locationWanted = on
        locationPermission = location.permission
        if on && locationPermission == .notAsked { location.requestPermission() }
        syncLocation()
    }

    func ensureRunning() {
        readPermissions()
        syncLocation()
        guard started, micPermission == .granted else { return }
        switch state {
        case .off:
            startWithMicPreference()
        case .listening:
            if !capture.isRunning { startCapture() }
            startLoops()
        case .paused, .rejected:
            break
        }
    }

    func shutdown() {
        started = false
        capture.stop()
        location.stop()
        micRequest?.cancel()
        micRequest = nil
        senderGeneration += 1
        sender?.cancel()
        sender = nil
        locationTimer?.cancel()
        locationTimer = nil
        closeSession()
        spool.reset()
        backoff.reset()
        changeState(.off)
        isRecording = false
        rejection = nil
    }

    private func readPermissions() {
        micPermission = capture.permission
        locationPermission = location.permission
    }

    private func syncLocation() {
        if started && locationWanted { location.start() }
        else { location.stop() }
    }

    private func startWithMicPreference() {
        if micWanted {
            resume()
        } else {
            changeState(.paused)
            startLoops()
        }
    }

    private func pause() {
        changeState(.paused)
        capture.stop()
        isRecording = false
        spool.endSegment()
    }

    private func resume() {
        rejection = nil
        changeState(.listening)
        startCapture()
        startLoops()
    }

    private func startCapture() {
        guard micPermission == .granted else { return }
        spool.endSegment()
        do {
            try capture.start(Self.audioSink(spool))
            isRecording = capture.isRunning
        } catch {
            isRecording = false
            spool.endSegment()
        }
    }

    private nonisolated static func audioSink(_ spool: AudioSpool) -> @Sendable (Data) -> Void {
        { data in
            if !spool.hasOpenSegment {
                let duration = Double(data.count) / Double(AudioSpool.bytesPerSecond)
                spool.beginSegment(startedAt: Date().addingTimeInterval(-duration))
            }
            spool.append(data)
        }
    }

    private func startLoops() {
        if sender == nil {
            senderGeneration += 1
            let generation = senderGeneration
            sender = Task { [weak self] in await self?.sendLoop(generation: generation) }
        }
        if locationTimer == nil {
            locationTimer = Task { [weak self] in
                while !Task.isCancelled {
                    do { try await Task.sleep(for: .seconds(1)) } catch { return }
                    await self?.sendLocation(after: .seconds(30))
                }
            }
        }
    }

    private func sendLoop(generation: Int) async {
        defer {
            if senderGeneration == generation {
                closeSession()
                sender = nil
            }
        }
        while !Task.isCancelled, state == .listening || state == .paused {
            do {
                guard var segment = spool.current() else {
                    try await Task.sleep(for: .milliseconds(50))
                    continue
                }
                if socket == nil {
                    spool.trim(115_200_000)
                    guard let current = spool.current() else { continue }
                    segment = current
                    if segment.isClosed && segment.remainingBytes < AudioSpool.minFrameBytes {
                        _ = spool.read(segment.id, maxBytes: AudioSpool.frameBytes)
                        spool.finish(segment.id)
                        continue
                    }
                    try await openSession(at: segment.nextStartedAt)
                }
                if let connectionFailure { throw connectionFailure }
                guard let socket, !Task.isCancelled else { return }
                let frame = spool.read(segment.id, maxBytes: AudioSpool.frameBytes)
                if !frame.isEmpty {
                    try await socket.sendAudio(frame)
                    guard !Task.isCancelled else { return }
                    spool.advance(segment.id, bytes: frame.count)
                    if spool.backlogBytes > AudioSpool.bytesPerSecond {
                        try await Task.sleep(for: Self.catchUpFrameDelay)
                    }
                } else if let current = spool.current(), current.isClosed && current.remainingBytes == 0 {
                    await socket.stop()
                    guard !Task.isCancelled else { return }
                    closeSession()
                    spool.finish(segment.id)
                } else {
                    try await Task.sleep(for: .milliseconds(50))
                }
            } catch {
                guard !Task.isCancelled else { return }
                let failure = connectionFailure ?? (error as? AOMSocketError) ?? .closed
                closeSession()
                if case let .rejected(code, message) = failure,
                   ["unauthorized", "bad_start", "unsupported_audio"].contains(code) {
                    if state == .listening {
                        capture.stop()
                        spool.endSegment()
                        isRecording = false
                        rejection = message
                        changeState(.rejected)
                    }
                    return
                }
                do { try await Task.sleep(for: .seconds(backoff.next())) } catch { return }
            }
        }
    }

    private func openSession(at date: Date) async throws {
        guard let userId = login.userId else { throw AOMSocketError.closed }
        let connection = AOMSocket(url: config.aomSocketURL)
        socket = connection
        connection.onState = { [weak self, weak connection] summary in
            guard let self, self.socket === connection else { return }
            self.changeSummary(summary)
        }
        connection.onKeywords = { [weak self, weak connection] keywords in
            guard let self, self.socket === connection, self.isRecording else { return }
            self.keywords = keywords
        }
        connection.onClosed = { [weak self, weak connection] error in
            guard let self, self.socket === connection else { return }
            self.connectionFailure = error
        }
        let start = AOMStart(
            token: config.appToken, userId: userId, userName: login.name, deviceId: login.deviceId,
            sessionId: UUID().uuidString.lowercased(), startedAt: SkalaTime.format(date)
        )
        try await connection.open(start)
        try Task.checkCancellation()
        backoff.reset()
        await sendLocation(after: .zero)
    }

    private func closeSession() {
        let connection = socket
        socket = nil
        connection?.close()
        connectionFailure = nil
        changeSummary(nil)
        keywords = []
        lastLocationSent = nil
    }

    private func sendLocation(after interval: Duration) async {
        guard state == .listening, locationWanted, locationPermission == .granted,
              let socket, socket.isReady, let latest = location.latest else { return }
        let now = ContinuousClock.now
        if let lastLocationSent, lastLocationSent.duration(to: now) < interval { return }
        lastLocationSent = now
        do {
            try await socket.sendLocation(latest)
        } catch {
            if self.socket === socket && socket.isReady { connectionFailure = .closed }
        }
    }

    func showForShot(state: ListeningState, summary: String?, isRecording: Bool, rejection: String?,
                     micWanted: Bool, locationWanted: Bool, micPermission: PermissionState,
                     locationPermission: PermissionState) {
        self.isRecording = isRecording
        self.rejection = rejection
        self.micWanted = micWanted
        self.locationWanted = locationWanted
        self.micPermission = micPermission
        self.locationPermission = locationPermission
        changeSummary(summary)
        changeState(state)
    }

    private func changeState(_ state: ListeningState) {
        guard self.state != state else { return }
        self.state = state
        if state != .listening { keywords = [] }
        onListeningChanged?()
    }

    private func changeSummary(_ summary: String?) {
        guard stateSummary != summary else { return }
        stateSummary = summary
        onListeningChanged?()
    }
}
