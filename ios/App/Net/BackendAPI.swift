import Foundation
import SkalaCore

@MainActor
struct BackendAPI {
    let http: HTTPClient
    let base: URL

    func loginDev(_ name: String) async throws -> LoginResponse {
        let body = try SkalaJSON.encoder().encode(["name": name])
        let response = try await http.send("POST", to: base.appending(path: "api/auth/dev"),
                                           body: body, headers: .none)
        return try http.decode(LoginResponse.self, from: response)
    }

    func logout() async throws {
        _ = try await http.send("POST", to: base.appending(path: "api/auth/logout"), headers: .backend)
    }

    func me() async throws -> User {
        let response = try await http.send("GET", to: base.appending(path: "api/me"), headers: .backend)
        return try http.decode(User.self, from: response)
    }

    func updateProfile(_ patch: ProfilePatch) async throws -> User {
        let body = try SkalaJSON.encoder().encode(patch)
        let response = try await http.send("PATCH", to: base.appending(path: "api/me"),
                                           body: body, headers: .backend)
        return try http.decode(User.self, from: response)
    }

    func integrations() async throws -> IntegrationsResponse {
        let response = try await http.send("GET", to: base.appending(path: "api/integrations"), headers: .backend)
        return try http.decode(IntegrationsResponse.self, from: response)
    }
}
