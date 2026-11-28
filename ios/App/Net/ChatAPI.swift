import Foundation
import SkalaCore

@MainActor
struct ChatAPI {
    let http: HTTPClient
    let base: URL

    private var endpoint: URL { base.appending(path: "chat/v1/messages") }

    func naviState() async throws -> NaviStateSnapshot {
        let response = try await http.send("GET", to: base.appending(path: "chat/v1/navi-state"), headers: .module)
        return try http.decode(NaviStateSnapshot.self, from: response)
    }

    func messages(limit: Int, before: Int? = nil, after: Int? = nil) async throws -> [ChatMessage] {
        var query = [URLQueryItem(name: "limit", value: String(limit))]
        if let before { query.append(URLQueryItem(name: "before", value: String(before))) }
        if let after { query.append(URLQueryItem(name: "after", value: String(after))) }
        let response = try await http.send("GET", to: endpoint.appending(queryItems: query), headers: .module)
        return try http.decode(MessagesResponse.self, from: response).messages
    }

    func send(_ message: SendMessageBody) async throws -> ChatMessage {
        let body = try SkalaJSON.encoder().encode(message)
        let response = try await http.send("POST", to: endpoint, body: body, headers: .module)
        return try http.decode(MessageResponse.self, from: response).message
    }

    func clear() async throws -> ClearResponse {
        let response = try await http.send("POST", to: base.appending(path: "chat/v1/clear"), headers: .module)
        return try http.decode(ClearResponse.self, from: response)
    }
}
