import Foundation
import SkalaCore

enum HTTPError: LocalizedError {
    case status(Int, String)
    case transport

    var errorDescription: String? {
        switch self {
        case .status(_, let detail): detail
        case .transport: "연결에 실패했어요. 연결을 확인해 주세요."
        }
    }

    var logDescription: String {
        switch self {
        case .status(let status, _): "status=\(status)"
        case .transport: "transport"
        }
    }
}

@MainActor
final class HTTPClient {
    enum Headers {
        case none, backend, module
    }

    private let config: AppConfig
    private weak var login: LoginStore?
    private let session = URLSession(configuration: .ephemeral)
    var onUnauthorized: (() -> Void)?

    init(config: AppConfig, login: LoginStore) {
        self.config = config
        self.login = login
    }

    func request(_ url: URL, headers: Headers) -> URLRequest {
        var request = URLRequest(url: url, timeoutInterval: 10)
        if headers != .none {
            request.setValue("Bearer \(login?.accessToken ?? "")", forHTTPHeaderField: "Authorization")
        }
        if headers == .module {
            request.setValue(login?.userId ?? "", forHTTPHeaderField: "X-User-Id")
            if !config.appToken.isEmpty {
                request.setValue(config.appToken, forHTTPHeaderField: "X-App-Token")
            }
        }
        return request
    }

    func send(_ method: String, _ url: URL, body: Data? = nil, headers: Headers) async throws -> (body: Data, status: Int) {
        var request = request(url, headers: headers)
        request.httpMethod = method
        if let body {
            request.httpBody = body
            request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        }

        let (data, response): (Data, URLResponse)
        do {
            (data, response) = try await session.data(for: request)
        } catch {
            try Task.checkCancellation()
            throw HTTPError.transport
        }
        try Task.checkCancellation()
        guard let status = (response as? HTTPURLResponse)?.statusCode else { throw HTTPError.transport }
        guard (200..<300).contains(status) else {
            if status == 401, headers == .backend {
                onUnauthorized?()
            }
            let detail = try? SkalaJSON.decoder().decode(APIErrorBody.self, from: data).detail
            throw HTTPError.status(status, detail ?? "HTTP \(status)")
        }
        return (data, status)
    }

    func decode<T: Decodable>(_ type: T.Type, from response: (body: Data, status: Int)) throws -> T {
        do {
            return try SkalaJSON.decoder().decode(type, from: response.body)
        } catch {
            throw HTTPError.status(response.status, "서버 응답을 읽을 수 없어요.")
        }
    }
}
