import Foundation
import SkalaCore

@MainActor
final class TerminalSocket: NSObject, URLSessionWebSocketDelegate {
    private let url: URL
    private var session: URLSession?
    private var socket: URLSessionWebSocketTask?
    private var receiver: Task<Void, Never>?
    var onOpen: (() -> Void)?
    var onIncoming: ((TerminalIncoming) -> Void)?
    var onClosed: (() -> Void)?

    init(url: URL) {
        self.url = url
        super.init()
    }

    func connect() {
        guard socket == nil else { return }
        let session = URLSession(configuration: .ephemeral, delegate: self, delegateQueue: nil)
        self.session = session
        let connection = session.webSocketTask(with: url)
        socket = connection
        connection.resume()
        receiver = Task { [weak self] in
            do {
                while !Task.isCancelled {
                    let frame = try await connection.receive()
                    guard let self, self.socket === connection else { return }
                    guard case let .string(text) = frame else { continue }
                    let event = TerminalIncoming.parse(text)
                    if event != .other { self.onIncoming?(event) }
                }
            } catch {
                self?.unexpectedClosure(connection)
            }
        }
    }

    func sendInput(_ data: String) -> Bool {
        guard let connection = socket, let packet = TerminalInput.frame(data) else { return false }
        connection.send(.string(packet)) { [weak self] error in
            guard error != nil else { return }
            Task { @MainActor in self?.unexpectedClosure(connection) }
        }
        return true
    }

    func close() {
        let connection = socket
        socket = nil
        receiver?.cancel()
        receiver = nil
        connection?.cancel(with: .goingAway, reason: nil)
        session?.invalidateAndCancel()
        session = nil
    }

    nonisolated func urlSession(_ session: URLSession, webSocketTask: URLSessionWebSocketTask,
                                didOpenWithProtocol negotiatedProtocol: String?) {
        Task { @MainActor [weak self] in
            guard let self, self.socket === webSocketTask else { return }
            self.onOpen?()
        }
    }

    nonisolated func urlSession(_ session: URLSession, webSocketTask: URLSessionWebSocketTask,
                                didCloseWith closeCode: URLSessionWebSocketTask.CloseCode, reason: Data?) {
        Task { @MainActor [weak self] in self?.unexpectedClosure(webSocketTask) }
    }

    private func unexpectedClosure(_ connection: URLSessionWebSocketTask) {
        guard socket === connection else { return }
        close()
        onClosed?()
    }
}
