import Foundation
import SkalaCore

@MainActor
final class ChatSocket {
    private static let connectTimeout: Duration = .seconds(10)
    private let url: URL
    private let http: HTTPClient
    private var socket: URLSessionWebSocketTask?
    private var receiver: Task<Void, Never>?
    private var readyDeadline: Task<Void, Never>?
    private var pingLoop: Task<Void, Never>?
    private var pongDeadline: Task<Void, Never>?
    private var retry: Task<Void, Never>?
    private var backoff = Backoff()
    var onEvent: ((ChatSocketIncoming) -> Void)?

    init(url: URL, http: HTTPClient) {
        self.url = url
        self.http = http
    }

    func connect() {
        guard socket == nil, retry == nil else { return }
        var request = URLRequest(url: url)
        request.allHTTPHeaderFields = http.headers(.module)
        let connection = URLSession.shared.webSocketTask(with: request)
        socket = connection
        connection.resume()
        readyDeadline = Task { [weak self] in
            do { try await Task.sleep(for: Self.connectTimeout) } catch { return }
            self?.lost(connection)
        }
        receiver = Task { [weak self] in
            do {
                while !Task.isCancelled {
                    let result = try await connection.receive()
                    guard let self, self.socket === connection else { return }
                    if case let .string(text) = result {
                        self.handle(ChatSocketIncoming.parse(text), on: connection)
                    }
                }
            } catch {
                self?.lost(connection)
            }
        }
    }

    func disconnect() {
        retry?.cancel()
        retry = nil
        closeSocket()
        backoff.reset()
    }

    func reconnectNow() {
        guard socket == nil else { return }
        retry?.cancel()
        retry = nil
        connect()
    }

    private func handle(_ event: ChatSocketIncoming, on connection: URLSessionWebSocketTask) {
        if case .ready = event {
            backoff.reset()
            readyDeadline?.cancel()
            readyDeadline = nil
            if pingLoop == nil { startPings(on: connection) }
        }
        if event != .other { onEvent?(event) }
    }

    private func startPings(on connection: URLSessionWebSocketTask) {
        pingLoop = Task { [weak self] in
            while !Task.isCancelled {
                do { try await Task.sleep(for: .seconds(30)) } catch { return }
                guard let self, self.socket === connection else { return }
                self.pongDeadline = Task { [weak self] in
                    do { try await Task.sleep(for: .seconds(10)) } catch { return }
                    self?.lost(connection)
                }
                connection.sendPing { [weak self] error in
                    Task { @MainActor in
                        guard let self, self.socket === connection else { return }
                        self.pongDeadline?.cancel()
                        self.pongDeadline = nil
                        if error != nil { self.lost(connection) }
                    }
                }
            }
        }
    }

    private func lost(_ connection: URLSessionWebSocketTask) {
        guard socket === connection else { return }
        closeSocket()
        let delay = backoff.next()
        retry = Task { [weak self] in
            do { try await Task.sleep(for: .seconds(delay)) } catch { return }
            self?.retry = nil
            self?.connect()
        }
    }

    private func closeSocket() {
        let old = socket
        socket = nil
        receiver?.cancel()
        receiver = nil
        readyDeadline?.cancel()
        readyDeadline = nil
        pingLoop?.cancel()
        pingLoop = nil
        pongDeadline?.cancel()
        pongDeadline = nil
        old?.cancel(with: .goingAway, reason: nil)
    }
}
