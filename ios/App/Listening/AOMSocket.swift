import Foundation
import SkalaCore

@MainActor
enum AOMSocketError: Error {
    case rejected(code: String, message: String)
    case timeout
    case closed
}

@MainActor
final class AOMSocket {
    private let url: URL
    private var socket: URLSessionWebSocketTask?
    private var receiver: Task<Void, Never>?
    private var stopping = false
    private var remotelyClosed = false
    private(set) var isReady = false
    var onState: ((String) -> Void)?
    var onKeywords: (([String]) -> Void)?
    var onClosed: ((AOMSocketError) -> Void)?

    init(url: URL) {
        self.url = url
    }

    func open(_ start: AOMStart) async throws {
        let connection = URLSession.shared.webSocketTask(with: url)
        socket = connection
        connection.resume()
        let waitForReady = Task {
            try await withTaskCancellationHandler {
                try await connection.send(.string(Self.encode(start)))
                while !Task.isCancelled {
                    if case let .string(text) = try await connection.receive() {
                        switch AOMIncoming.parse(text) {
                        case .ready: return
                        case let .error(code, message): throw AOMSocketError.rejected(code: code, message: message)
                        default: break
                        }
                    }
                }
                throw AOMSocketError.closed
            } onCancel: {
                connection.cancel(with: .goingAway, reason: nil)
            }
        }
        var timedOut = false
        let deadline = Task {
            do { try await Task.sleep(for: .seconds(5)) } catch { return }
            timedOut = true
            waitForReady.cancel()
        }
        defer { deadline.cancel() }
        do {
            try await withTaskCancellationHandler {
                try await waitForReady.value
            } onCancel: {
                waitForReady.cancel()
            }
            guard socket === connection, !Task.isCancelled, !timedOut else { throw AOMSocketError.closed }
        } catch {
            close()
            if timedOut { throw AOMSocketError.timeout }
            throw (error as? AOMSocketError) ?? .closed
        }
        isReady = true
        receive(on: connection)
    }

    func sendAudio(_ data: Data) async throws {
        try await send(.data(data))
    }

    func sendLocation(_ location: AOMLocation) async throws {
        do {
            try await send(.string(Self.encode(location)))
        } catch {
            throw AOMSocketError.closed
        }
    }

    func stop() async {
        guard let connection = socket, !stopping else { return }
        stopping = true
        isReady = false
        do {
            try await connection.send(.string(Self.encode(AOMStop())))
            for _ in 0..<40 {
                if remotelyClosed || Task.isCancelled { break }
                try await Task.sleep(for: .milliseconds(50))
            }
        } catch {}
        close(with: .normalClosure)
    }

    func close() {
        close(with: .goingAway)
    }

    private func send(_ message: URLSessionWebSocketTask.Message) async throws {
        guard let socket, isReady else { throw AOMSocketError.closed }
        do {
            try await socket.send(message)
        } catch {
            throw AOMSocketError.closed
        }
    }

    private func receive(on connection: URLSessionWebSocketTask) {
        receiver = Task { [weak self] in
            do {
                while !Task.isCancelled {
                    let frame = try await connection.receive()
                    guard let self, self.socket === connection else { return }
                    guard case let .string(text) = frame else { continue }
                    switch AOMIncoming.parse(text) {
                    case let .state(summary):
                        if !self.stopping { self.onState?(summary) }
                    case let .transcript(keywords):
                        if !self.stopping { self.onKeywords?(keywords) }
                    case let .error(code, message):
                        throw AOMSocketError.rejected(code: code, message: message)
                    default:
                        break
                    }
                }
            } catch {
                guard let self, self.socket === connection else { return }
                self.remotelyClosed = true
                self.isReady = false
                if !self.stopping { self.onClosed?((error as? AOMSocketError) ?? .closed) }
            }
        }
    }

    private func close(with code: URLSessionWebSocketTask.CloseCode) {
        let connection = socket
        socket = nil
        isReady = false
        receiver?.cancel()
        receiver = nil
        connection?.cancel(with: code, reason: nil)
    }

    private static func encode<Value: Encodable>(_ value: Value) throws -> String {
        String(decoding: try SkalaJSON.encoder().encode(value), as: UTF8.self)
    }
}
