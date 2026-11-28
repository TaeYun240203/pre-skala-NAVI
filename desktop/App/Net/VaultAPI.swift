import Foundation
import SkalaCore

@MainActor
struct VaultAPI {
    let client: HTTPClient
    let config: AppConfig

    func items() async throws -> [VaultItem] {
        guard let base = config.vaultBase else { throw HTTPError.transport }
        let response = try await client.send("GET", base.appending(path: "items"), headers: .module)
        return try decode(VaultItemsResponse.self, data: response.body).items
    }

    func put(_ value: VaultPutBody) async throws -> VaultItem {
        guard let base = config.vaultBase else { throw HTTPError.transport }
        let body = try SkalaJSON.encoder().encode(value)
        let response = try await client.send("PUT", base.appending(path: "items"), body: body, headers: .module)
        return try decode(VaultItem.self, data: response.body)
    }

    func delete(_ id: String) async throws {
        guard let base = config.vaultBase else { throw HTTPError.transport }
        let endpoint = base.appending(path: "items").appending(component: id)
        _ = try await client.send("DELETE", endpoint, headers: .module)
    }

    private func decode<T: Decodable>(_ type: T.Type, data: Data) throws -> T {
        do {
            return try SkalaJSON.decoder().decode(type, from: data)
        } catch {
            throw HTTPError.transport
        }
    }
}
