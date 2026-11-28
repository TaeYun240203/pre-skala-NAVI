import Foundation
import SkalaCore

@MainActor
struct VaultAPI {
    let http: HTTPClient
    let base: URL

    private var endpoint: URL { base.appending(path: "items") }

    func items() async throws -> [VaultItem] {
        let response = try await http.send("GET", to: endpoint, headers: .module)
        return try http.decode(VaultItemsResponse.self, from: response).items
    }

    func put(_ entry: VaultPutBody) async throws -> VaultItem {
        let body = try SkalaJSON.encoder().encode(entry)
        let response = try await http.send("PUT", to: endpoint, body: body, headers: .module)
        return try http.decode(VaultItem.self, from: response)
    }

    func delete(_ id: String) async throws {
        _ = try await http.send("DELETE", to: endpoint.appending(component: id), headers: .module)
    }
}
