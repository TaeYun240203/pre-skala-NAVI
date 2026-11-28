import Foundation
import Observation

@MainActor
@Observable
final class LoginStore {
    private let defaults = UserDefaults.standard
    private(set) var userId: String?
    private(set) var accessToken: String?
    private(set) var name: String?
    let deviceId: String
    var backend: BackendAPI!
    var onSignedIn: (() -> Void)?

    var isSignedIn: Bool { userId != nil && accessToken != nil }

    init() {
        userId = defaults.string(forKey: "userId")
        accessToken = defaults.string(forKey: "accessToken")
        name = defaults.string(forKey: "name")
        if let stored = defaults.string(forKey: "deviceId") {
            deviceId = stored
        } else {
            let id = "iphone-\(UUID().uuidString.lowercased())"
            deviceId = id
            if ShotState.current == nil { defaults.set(id, forKey: "deviceId") }
        }
    }

    func signInDev(_ name: String) async throws {
        let response = try await backend.loginDev(name)
        try Task.checkCancellation()
        userId = response.user.userId
        accessToken = response.accessToken
        self.name = response.user.name
        defaults.set(response.user.userId, forKey: "userId")
        defaults.set(response.accessToken, forKey: "accessToken")
        defaults.set(response.user.name, forKey: "name")
        onSignedIn?()
    }

    func clear() {
        userId = nil
        accessToken = nil
        name = nil
        for key in ["userId", "accessToken", "name"] {
            defaults.removeObject(forKey: key)
        }
    }
}
