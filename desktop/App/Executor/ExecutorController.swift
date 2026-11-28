import DeskCore
import Foundation
import Observation
import SkalaCore

@MainActor
@Observable
final class ExecutorController {
    private let config: AppConfig
    private let anchor: () -> Int
    private let signedIn: () -> Bool
    private var process: ExecutorProcess?
    private var accessToken: String?
    private var reconnect: Task<Void, Never>?
    private var backoff = Backoff()
    private var receivedFrame = false

    var isConnected = false
    private(set) var isHeld = false
    var ledger = ApprovalLedger()
    var isPreview = false
    var canLaunch: Bool { isPreview || config.executorPath != nil }

    init(config: AppConfig, anchor: @escaping () -> Int, signedIn: @escaping () -> Bool) {
        self.config = config
        self.anchor = anchor
        self.signedIn = signedIn
    }

    func start(_ accessToken: String) {
        self.accessToken = accessToken
        isHeld = false
        backoff.reset()
        launch()
    }

    func hold() {
        isHeld = true
        closeChild()
    }

    func resume() {
        if isPreview {
            isConnected = true
            isHeld = false
            return
        }
        guard accessToken != nil, canLaunch else { return }
        isHeld = false
        closeChild()
        backoff.reset()
        launch()
    }

    func stop() {
        closeChild()
        accessToken = nil
    }

    func reset() { ledger.removeAll() }

    func answer(_ id: String, allow: Bool) {
        guard let reply = ledger.answer(id: id, allow: allow) else { return }
        guard !isPreview else { return }
        do {
            guard let process else { throw CocoaError(.fileWriteUnknown) }
            try process.write(reply.line())
            log("executor", "reply id=\(safe(id)) allow=\(allow)")
        } catch {
            ledger.markUndelivered(id: id)
            log("executor", "reply failed id=\(safe(id))")
            if process != nil { lost(status: -1) }
        }
    }

    private func launch() {
        guard let token = accessToken else { return }
        guard let path = config.executorPath else {
            log("executor", "no path")
            return
        }
        guard FileManager.default.isExecutableFile(atPath: path) else {
            log("executor", "not executable")
            return
        }
        ledger.startRun()
        let run = ledger.run
        receivedFrame = false
        let child = ExecutorProcess(path: path, serverURL: config.serverURL, token: token) { [weak self] line in
            guard let self, ledger.run == run, process != nil else { return }
            receive(line)
        } onClosed: { [weak self] status in
            guard let self, ledger.run == run, process != nil else { return }
            lost(status: status)
        }
        do {
            try child.start()
            process = child
            log("executor", "launched pid=\(child.pid)")
        } catch {
            log("executor", "not executable")
        }
    }

    private func receive(_ line: Data) {
        let event = ExecutorIncoming.parse(line)
        if event != .other && !receivedFrame {
            receivedFrame = true
            backoff.reset()
        }
        switch event {
        case .state(let connected):
            isConnected = connected
            log("executor", "state connected=\(connected)")
        case .approveRequest(let id, let kind, let summary):
            let messageAnchor = anchor()
            if ledger.add(id: id, kind: kind, summary: summary, anchor: messageAnchor) {
                log("executor", "approve_request id=\(safe(id)) kind=\(safe(kind))")
            } else {
                log("executor", "duplicate id=\(safe(id))")
            }
        case .approveCancel(let id):
            let canceled = ledger.cancel(id: id)
            log("executor", "cancel\(canceled ? "" : " ignored") id=\(safe(id))")
        case .other:
            log("executor", "unreadable line bytes=\(line.count)")
        }
    }

    private func lost(status: Int32) {
        closeChild()
        guard !isHeld, signedIn(), accessToken != nil else {
            log("executor", "closed status=\(status) retry=none")
            return
        }
        let delay = backoff.next()
        log("executor", "closed status=\(status) retry=\(Int(delay))")
        reconnect = Task { [weak self] in
            try? await Task.sleep(for: .seconds(delay))
            guard !Task.isCancelled else { return }
            self?.launch()
        }
    }

    private func closeChild() {
        reconnect?.cancel()
        reconnect = nil
        let child = process
        process = nil
        child?.close()
        isConnected = false
        ledger.expireAll()
    }

    private func safe(_ value: String) -> String {
        String(value.prefix(64)).components(separatedBy: .newlines).joined(separator: " ")
    }
}
