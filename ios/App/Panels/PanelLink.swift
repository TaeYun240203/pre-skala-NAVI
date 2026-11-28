import Foundation
import Observation
import SkalaCore

@MainActor
@Observable
final class PanelLink {
    private static let connectTimeout: Duration = .seconds(10)
    private let panel: ChatPanel
    private let api: WorkspaceAPI?
    private var backoff = Backoff()
    private var starting = StartingRetries()
    private var task: Task<Void, Never>?
    private var deadline: Task<Void, Never>?
    private(set) var isDisposed = false

    private(set) var state: PanelState
    private(set) var stopReason: TicketStopReason?
    private(set) var attempt = 0
    private(set) var socketURL: URL?
    private(set) var interactive = false

    init(panel: ChatPanel, api: WorkspaceAPI?) {
        self.panel = panel
        self.api = api
        state = api == nil ? .notConfigured : .connecting
    }

    func start() {
        guard state == .connecting, task == nil, socketURL == nil, !isDisposed else { return }
        requestTicket()
    }

    func opened(attempt: Int) {
        guard !isDisposed, self.attempt == attempt, state == .connecting, deadline != nil else { return }
        deadline?.cancel()
        deadline = nil
        state = .connected
        backoff.reset()
        starting.reset()
    }

    func lost(attempt: Int) {
        guard !isDisposed, self.attempt == attempt,
              state == .connecting && deadline != nil || state == .connected else { return }
        deadline?.cancel()
        deadline = nil
        scheduleRetry()
    }

    func retryNow() {
        guard !isDisposed, state == .waiting else { return }
        task?.cancel()
        requestTicket()
    }

    func retry() {
        guard !isDisposed, state == .stopped else { return }
        stopReason = nil
        backoff.reset()
        starting.reset()
        requestTicket()
    }

    func stop() {
        isDisposed = true
        task?.cancel()
        task = nil
        deadline?.cancel()
        deadline = nil
        socketURL = nil
    }

    private func requestTicket() {
        guard panel != .location, let api, !isDisposed else { return }
        if state != .starting { state = .connecting }
        let target = panel == .monitor ? "screen" : "terminal"
        let purpose = panel == .terminal ? "terminal_input" : target
        task = Task { [weak self] in
            let grant = await api.ticket(for: purpose)
            guard let self, !Task.isCancelled, !self.isDisposed else { return }
            self.task = nil
            switch grant.outcome {
            case let .ticket(ticket):
                var query = [URLQueryItem(name: "ticket", value: ticket)]
                if grant.interactive { query.append(URLQueryItem(name: "interactive", value: "1")) }
                guard let address = api.socketBase?.appending(path: target).appending(queryItems: query) else {
                    self.scheduleRetry()
                    return
                }
                self.state = .connecting
                self.attempt += 1
                self.interactive = grant.interactive
                self.socketURL = address
                let attempt = self.attempt
                self.deadline = Task { [weak self] in
                    do { try await Task.sleep(for: Self.connectTimeout) } catch { return }
                    self?.lost(attempt: attempt)
                }
            case let .stop(reason):
                self.stopReason = reason
                self.state = .stopped
            case .starting:
                guard let delay = self.starting.next() else {
                    self.scheduleRetry()
                    return
                }
                self.state = .starting
                self.task = Task { [weak self] in
                    do { try await Task.sleep(for: .seconds(delay)) } catch { return }
                    self?.requestTicket()
                }
            case .retry:
                self.scheduleRetry()
            }
        }
    }

    private func scheduleRetry() {
        state = .waiting
        let delay = backoff.next()
        task = Task { [weak self] in
            do { try await Task.sleep(for: .seconds(delay)) } catch { return }
            self?.requestTicket()
        }
    }
}
