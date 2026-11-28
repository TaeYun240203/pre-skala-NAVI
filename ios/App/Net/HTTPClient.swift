import Foundation
import SkalaCore

@MainActor
enum HTTPError: Error {
    case status(Int, String)
    case transport

    func text(or fallback: String) -> String {
        switch self {
        case let .status(_, detail): return detail
        case .transport: return fallback
        }
    }
}

@MainActor
final class HTTPClient {
    enum Headers {
        case none, backend, module
    }

    private let config: AppConfig
    private let login: LoginStore
    private let session = URLSession(configuration: .ephemeral)
    var onUnauthorized: (() -> Void)?
    var workspaceSocketBase: URL? { config.workspaceSocketBase }

    init(config: AppConfig, login: LoginStore) {
        self.config = config
        self.login = login
    }

    func headers(_ kind: Headers) -> [String: String] {
        switch kind {
        case .none:
            return [:]
        case .backend:
            return ["Authorization": "Bearer \(login.accessToken ?? "")"]
        case .module:
            var values = headers(.backend)
            values["X-User-Id"] = login.userId ?? ""
            if !config.appToken.isEmpty { values["X-App-Token"] = config.appToken }
            return values
        }
    }

    func send(_ method: String, to url: URL, body: Data? = nil,
              headers kind: Headers) async throws -> (data: Data, status: Int) {
        let token = login.accessToken
        var request = URLRequest(url: url, timeoutInterval: 10)
        request.httpMethod = method
        request.httpBody = body
        request.allHTTPHeaderFields = headers(kind)
        if body != nil { request.setValue("application/json", forHTTPHeaderField: "Content-Type") }

        let data: Data
        let response: URLResponse
        do {
            (data, response) = try await session.data(for: request)
        } catch {
            throw HTTPError.transport
        }
        guard let response = response as? HTTPURLResponse else { throw HTTPError.transport }
        let status = response.statusCode
        guard (200...299).contains(status) else {
            if status == 401, kind == .backend, token == login.accessToken { onUnauthorized?() }
            let error = try? SkalaJSON.decoder().decode(APIErrorBody.self, from: data)
            throw HTTPError.status(status, error?.detail ?? "HTTP \(status)")
        }
        return (data, status)
    }

    func decode<Value: Decodable>(
        _ type: Value.Type, from response: (data: Data, status: Int)
    ) throws -> Value {
        do {
            return try SkalaJSON.decoder().decode(type, from: response.data)
        } catch {
            throw HTTPError.status(response.status, "서버 응답을 읽을 수 없어요.")
        }
    }
}
