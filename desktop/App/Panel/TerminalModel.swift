import DeskCore
import Foundation
import Observation
import SkalaCore

@MainActor
@Observable
final class TerminalModel {
    private let config: AppConfig
    private let api: WorkspaceAPI
    private var machine = ScreenMachine()
    private var buffer = TerminalBuffer()
    private var ticket: String?
    private var interactive = false
    private var inputReady = false
    var canInput: Bool { interactive && inputReady && renderDisplay == nil && display == .connected }
    private var session: URLSession?
    private var socket: URLSessionWebSocketTask?
    private var ticketTask: Task<Void, Never>?
    private var receiver: Task<Void, Never>?
    private var deadline: Task<Void, Never>?
    private var retry: Task<Void, Never>?
    private(set) var text = ""
    private var renderDisplay: PanelDisplay?
    private(set) var scrolledUpForRender = false

    private var configured: Bool { config.workspaceTicketsURL != nil && config.workspaceTerminalURL != nil }
    var display: PanelDisplay { renderDisplay ?? PanelDisplay(configured: configured, machine: machine) }
    var attempt: Int { machine.attempt }

    init(config: AppConfig, api: WorkspaceAPI) {
        self.config = config
        self.api = api
    }

    func setActive(_ active: Bool) {
        guard configured else { return }
        drive { active ? $0.activate() : $0.deactivate() }
    }

    func retryNow() {
        guard renderDisplay == nil else { return }
        retry?.cancel()
        retry = nil
        let attempt = attempt
        drive { $0.retry(attempt) }
    }

    func showForRender(_ display: PanelDisplay, text: String, scrolledUp: Bool = false) {
        renderDisplay = display
        self.text = text
        scrolledUpForRender = scrolledUp
    }

    private func drive(_ transition: (inout ScreenMachine) -> [ScreenAction]) {
        let before = machine
        let actions = transition(&machine)
        logPanelChange("terminal", from: before, to: machine, actions: actions)
        if machine.state == .connected {
            deadline?.cancel()
            deadline = nil
        }
        for action in actions {
            switch action {
            case .load(let attempt): loadTicket(attempt)
            case .open(let attempt): open(attempt)
            case .unload: unload()
            case .scheduleRetry(let delay, let attempt):
                retry = Task { [weak self] in
                    try? await Task.sleep(for: .seconds(delay))
                    guard !Task.isCancelled else { return }
                    self?.drive { $0.retry(attempt) }
                }
            }
        }
    }

    private func loadTicket(_ attempt: Int) {
        buffer.reset()
        text = ""
        ticketTask = Task { [weak self, api] in
            let grant = await api.ticket(purpose: "terminal_input")
            guard !Task.isCancelled, let self, attempt == self.attempt else { return }
            switch grant.outcome {
            case .ticket(let value):
                interactive = grant.interactive
                ticket = value
                drive { $0.ticketReceived(attempt) }
            case .stop(let reason):
                drive { $0.ticketFailed(ScreenCause(reason), attempt: attempt) }
            case .starting:
                drive { $0.ticketFailed(.starting, attempt: attempt) }
            case .retry:
                drive { $0.ticketFailed(.ticket, attempt: attempt) }
            }
        }
    }

    private func open(_ attempt: Int) {
        guard let endpoint = config.workspaceTerminalURL, let ticket else { return }
        var query = [URLQueryItem(name: "ticket", value: ticket)]
        if interactive { query.append(URLQueryItem(name: "interactive", value: "1")) }
        let url = endpoint.appending(queryItems: query)
        let delegate = TerminalSocketDelegate { [weak self] event in
            self?.drive { $0.handle(event, attempt: attempt) }
        }
        let session = URLSession(configuration: .ephemeral, delegate: delegate, delegateQueue: nil)
        let socket = session.webSocketTask(with: url)
        self.session = session
        self.socket = socket
        self.ticket = nil
        socket.resume()
        receiver = Task { [weak self] in
            while !Task.isCancelled {
                do {
                    let packet = try await socket.receive()
                    guard !Task.isCancelled, let self, attempt == self.attempt else { break }
                    if case .string(let text) = packet { receive(text) }
                } catch {
                    guard !Task.isCancelled else { break }
                    self?.drive { $0.handle(.disconnect(clean: false), attempt: attempt) }
                    break
                }
            }
        }
        deadline = Task { [weak self] in
            try? await Task.sleep(for: .seconds(10))
            guard !Task.isCancelled else { return }
            self?.drive { $0.fail(.timeout, attempt: attempt) }
        }
    }

    func sendInput(_ data: String) -> Bool {
        guard canInput, let connection = socket, let packet = TerminalInput.frame(data) else { return false }
        let sentAttempt = attempt
        connection.send(.string(packet)) { [weak self] error in
            guard error != nil else { return }
            Task { @MainActor in
                guard let self, self.socket === connection else { return }
                self.drive { $0.handle(.disconnect(clean: false), attempt: sentAttempt) }
            }
        }
        return true
    }

    private func receive(_ text: String) {
        switch TerminalIncoming.parse(text) {
        case .ready(let enabled):
            inputReady = enabled
            return
        case .output(let chunk): buffer.append(chunk)
        case .reset: buffer.reset()
        case .other: return
        }
        self.text = buffer.text
    }

    private func unload() {
        inputReady = false
        interactive = false
        ticketTask?.cancel()
        ticketTask = nil
        deadline?.cancel()
        deadline = nil
        retry?.cancel()
        retry = nil
        receiver?.cancel()
        receiver = nil
        socket?.cancel(with: .goingAway, reason: nil)
        socket = nil
        session?.invalidateAndCancel()
        session = nil
        ticket = nil
    }
}

final class TerminalSocketDelegate: NSObject, URLSessionWebSocketDelegate {
    let onEvent: @MainActor @Sendable (ScreenEvent) -> Void

    init(onEvent: @escaping @MainActor @Sendable (ScreenEvent) -> Void) {
        self.onEvent = onEvent
    }

    func urlSession(_ session: URLSession, webSocketTask: URLSessionWebSocketTask,
                    didOpenWithProtocol protocol: String?) {
        Task { @MainActor in onEvent(.connect) }
    }

    func urlSession(_ session: URLSession, webSocketTask: URLSessionWebSocketTask,
                    didCloseWith closeCode: URLSessionWebSocketTask.CloseCode, reason: Data?) {
        Task { @MainActor in onEvent(.disconnect(clean: false)) }
    }
}
