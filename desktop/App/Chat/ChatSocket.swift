import Foundation
import SkalaCore

@MainActor
final class ChatSocket {
    private let url: URL
    private let client: HTTPClient
    private let session = URLSession(configuration: .ephemeral)
    private var socket: URLSessionWebSocketTask?
    private var backoff = Backoff()
    private var wantsConnection = false
    private var receiveTask: Task<Void, Never>?
    private var readyDeadline: Task<Void, Never>?
    private var heartbeat: Task<Void, Never>?
    private var pongDeadline: Task<Void, Never>?
    private var retryTask: Task<Void, Never>?
    var onEvent: ((ChatSocketIncoming) -> Void)?

    init(url: URL, client: HTTPClient) {
        self.url = url
        self.client = client
    }

    func connect() {
        guard !wantsConnection else { return }
        wantsConnection = true
        open()
    }

    func reconnectNow() {
        guard wantsConnection, socket == nil else { return }
        retryTask?.cancel()
        retryTask = nil
        open()
    }

    func disconnect() {
        wantsConnection = false
        retryTask?.cancel()
        retryTask = nil
        closeSocket()
    }

    private func open() {
        let connection = session.webSocketTask(with: client.request(url, headers: .module))
        socket = connection
        connection.resume()

        readyDeadline = Task { [weak self] in
            try? await Task.sleep(for: .seconds(10))
            guard !Task.isCancelled, let self, socket === connection else { return }
            log("chat", "ready timeout")
            lost(connection)
        }

        receiveTask = Task { [weak self] in
            while !Task.isCancelled {
                do {
                    let frame = try await connection.receive()
                    guard !Task.isCancelled, let self, socket === connection else { break }
                    if case .string(let text) = frame {
                        receive(ChatSocketIncoming.parse(text), from: connection)
                    }
                } catch {
                    self?.lost(connection)
                    break
                }
            }
        }
    }

    private func receive(_ event: ChatSocketIncoming, from connection: URLSessionWebSocketTask) {
        if case .ready = event {
            readyDeadline?.cancel()
            readyDeadline = nil
            backoff.reset()
            if heartbeat == nil {
                heartbeat = Task { [weak self] in
                    while !Task.isCancelled {
                        try? await Task.sleep(for: .seconds(30))
                        guard !Task.isCancelled, let self, socket === connection else { break }
                        ping(connection)
                    }
                }
            }
        }
        if event != .other { onEvent?(event) }
    }

    private func ping(_ connection: URLSessionWebSocketTask) {
        pongDeadline = Task { [weak self] in
            try? await Task.sleep(for: .seconds(10))
            guard !Task.isCancelled else { return }
            self?.lost(connection)
        }
        connection.sendPing { [weak self] error in
            guard error == nil else { return }
            Task { @MainActor [weak self] in
                guard let self, socket === connection else { return }
                pongDeadline?.cancel()
                pongDeadline = nil
            }
        }
    }

    private func lost(_ connection: URLSessionWebSocketTask) {
        guard socket === connection else { return }
        closeSocket()
        guard wantsConnection else { return }
        let delay = backoff.next()
        log("chat", "socket closed retry=\(Int(delay))")
        retryTask = Task { [weak self] in
            try? await Task.sleep(for: .seconds(delay))
            guard !Task.isCancelled else { return }
            self?.reconnectNow()
        }
    }

    private func closeSocket() {
        let connection = socket
        socket = nil
        receiveTask?.cancel()
        receiveTask = nil
        readyDeadline?.cancel()
        readyDeadline = nil
        heartbeat?.cancel()
        heartbeat = nil
        pongDeadline?.cancel()
        pongDeadline = nil
        connection?.cancel(with: .goingAway, reason: nil)
    }
}
