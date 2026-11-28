import DeskCore
import Foundation
import Observation
import SkalaCore

extension ScreenCause {
    init(_ reason: TicketStopReason) {
        switch reason {
        case .unauthorized: self = .unauthorized
        case .notFound: self = .notFound
        case .full: self = .full
        }
    }
}

enum PanelDisplay: Equatable {
    case hidden, notConfigured, connecting, starting, connected, waiting, stopped(ScreenCause)

    init(configured: Bool, machine: ScreenMachine) {
        guard configured else {
            self = .notConfigured
            return
        }
        switch machine.state {
        case .idle: self = .hidden
        case .connecting: self = machine.startingRetries > 0 ? .starting : .connecting
        case .connected: self = .connected
        case .waiting: self = machine.lastCause == .starting ? .starting : .waiting
        case .stopped: self = machine.lastCause.map(Self.stopped) ?? .hidden
        }
    }
}

@MainActor
func logPanelChange(_ category: String, from before: ScreenMachine, to after: ScreenMachine, actions: [ScreenAction]) {
    guard before.state != after.state || before.attempt != after.attempt else { return }
    switch after.state {
    case .idle: log(category, "idle")
    case .connecting: log(category, "connecting attempt=\(after.attempt)")
    case .connected: log(category, "connected")
    case .waiting:
        if let cause = after.lastCause,
           case .scheduleRetry(let delay, _) = actions.last {
            log(category, "waiting retry=\(delay) cause=\(cause.rawValue)")
        }
    case .stopped:
        if let cause = after.lastCause { log(category, "stopped cause=\(cause.rawValue)") }
    }
}

@MainActor
@Observable
final class ScreenModel {
    private let config: AppConfig
    private let api: WorkspaceAPI
    private var machine = ScreenMachine()
    private var ticket: String?
    private var ticketTask: Task<Void, Never>?
    private var deadline: Task<Void, Never>?
    private var retry: Task<Void, Never>?
    private(set) var pageURL: URL?
    private(set) var webViewID = 0
    private(set) var renderDisplay: PanelDisplay?

    private var configured: Bool { config.workspaceTicketsURL != nil && config.workspaceScreenURL != nil }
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

    func receive(_ text: String, attempt: Int) {
        drive { $0.handle(ScreenEvent.parse(text), attempt: attempt) }
    }

    func loadFailed(attempt: Int) { drive { $0.fail(.load, attempt: attempt) } }
    func processTerminated(attempt: Int) { drive { $0.fail(.disconnect, attempt: attempt) } }

    func retryNow() {
        guard renderDisplay == nil else { return }
        retry?.cancel()
        retry = nil
        let attempt = attempt
        drive { $0.retry(attempt) }
    }

    func showForRender(_ display: PanelDisplay) {
        renderDisplay = display
        pageURL = nil
    }

    private func drive(_ transition: (inout ScreenMachine) -> [ScreenAction]) {
        let before = machine
        let actions = transition(&machine)
        logPanelChange("screen", from: before, to: machine, actions: actions)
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
        ticketTask = Task { [weak self, api] in
            let outcome = await api.ticket(for: .screen)
            guard !Task.isCancelled, let self, attempt == self.attempt else { return }
            switch outcome {
            case .ticket(let value):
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
        guard let base = config.workspaceScreenURL, let ticket else { return }
        let url = base.appending(queryItems: [URLQueryItem(name: "ticket", value: ticket)])
        let page = URL(string: "mrskala-desktop://app/screen.html")!
        pageURL = page.appending(queryItems: [URLQueryItem(name: "ws", value: url.absoluteString)])
        webViewID += 1
        self.ticket = nil
        deadline = Task { [weak self] in
            try? await Task.sleep(for: .seconds(10))
            guard !Task.isCancelled else { return }
            self?.drive { $0.fail(.timeout, attempt: attempt) }
        }
    }

    private func unload() {
        ticketTask?.cancel()
        ticketTask = nil
        deadline?.cancel()
        deadline = nil
        retry?.cancel()
        retry = nil
        ticket = nil
        pageURL = nil
        webViewID += 1
    }
}
