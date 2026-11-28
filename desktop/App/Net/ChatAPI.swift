import Foundation
import SkalaCore

@MainActor
struct ChatAPI {
    let client: HTTPClient
    let config: AppConfig

    private var messagesURL: URL { config.chatBase.appending(path: "chat/v1/messages") }

    func messages(limit: Int, before: Int? = nil, after: Int? = nil) async throws -> [ChatMessage] {
        var query = [URLQueryItem(name: "limit", value: String(limit))]
        if let before { query.append(URLQueryItem(name: "before", value: String(before))) }
        if let after { query.append(URLQueryItem(name: "after", value: String(after))) }
        let response = try await client.send("GET", messagesURL.appending(queryItems: query), headers: .module)
        return try client.decode(MessagesResponse.self, from: response).messages
    }

    func naviState() async throws -> NaviStateSnapshot {
        let url = config.chatBase.appending(path: "chat/v1/navi-state")
        let response = try await client.send("GET", url, headers: .module)
        return try client.decode(NaviStateSnapshot.self, from: response)
    }

    func send(_ message: SendMessageBody) async throws -> ChatMessage {
        let body = try SkalaJSON.encoder().encode(message)
        let response = try await client.send("POST", messagesURL, body: body, headers: .module)
        return try client.decode(MessageResponse.self, from: response).message
    }

    func clear() async throws -> ClearResponse {
        let response = try await client.send("POST", config.chatBase.appending(path: "chat/v1/clear"), headers: .module)
        return try client.decode(ClearResponse.self, from: response)
    }
}
