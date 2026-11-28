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

    func loginGoogle(_ idToken: String) async throws -> LoginResponse {
        let body = try SkalaJSON.encoder().encode(["id_token": idToken])
        let response = try await http.send("POST", to: base.appending(path: "api/auth/google"),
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

    func connectGoogle(code: String, service: String) async throws -> IntegrationsResponse {
        let body = try SkalaJSON.encoder().encode(["code": code, "service": service])
        let response = try await http.send("POST", to: base.appending(path: "api/integrations/google"),
                                           body: body, headers: .backend)
        return try http.decode(IntegrationsResponse.self, from: response)
    }

    func disconnectGoogle() async throws -> IntegrationsResponse {
        let response = try await http.send("POST", to: base.appending(path: "api/integrations/google/disconnect"),
                                           headers: .backend)
        return try http.decode(IntegrationsResponse.self, from: response)
    }

    func authorizeSlack() async throws -> SlackAuthorization {
        let response = try await http.send("POST", to: base.appending(path: "api/integrations/slack/authorize"),
                                           headers: .backend)
        return try http.decode(SlackAuthorization.self, from: response)
    }

    func connectSlack(_ consent: SlackConsentBody) async throws -> IntegrationsResponse {
        let body = try SkalaJSON.encoder().encode(consent)
        let response = try await http.send("POST", to: base.appending(path: "api/integrations/slack"),
                                           body: body, headers: .backend)
        return try http.decode(IntegrationsResponse.self, from: response)
    }

    func disconnectSlack() async throws -> IntegrationsResponse {
        let response = try await http.send("POST", to: base.appending(path: "api/integrations/slack/disconnect"),
                                           headers: .backend)
        return try http.decode(IntegrationsResponse.self, from: response)
    }
}
