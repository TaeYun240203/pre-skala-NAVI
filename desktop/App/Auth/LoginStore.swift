import AuthenticationServices
import Foundation
import Observation
import SkalaCore

@MainActor
@Observable
final class LoginStore {
    private let defaults: UserDefaults
    var userId: String?
    var accessToken: String?
    var name: String?
    var errorText: String?
    private(set) var isSigningIn = false
    var backend: BackendAPI?
    var onSignedIn: (() -> Void)?
    private let google = GoogleAuth()

    var isSignedIn: Bool { userId != nil && accessToken != nil }

    init(defaults: UserDefaults = .standard) {
        self.defaults = defaults
        userId = defaults.string(forKey: "userId")
        accessToken = defaults.string(forKey: "accessToken")
        name = defaults.string(forKey: "name")
    }

    func signInDev(_ draft: String) async {
        let name = draft.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !name.isEmpty, let backend else { return }
        await signIn { try await backend.loginDev(name) }
    }

    func signInGoogle() async {
        guard let backend else { return }
        await signIn { try await backend.loginGoogle(self.google.idToken()) }
    }

    private func signIn(_ request: () async throws -> LoginResponse) async {
        guard !isSigningIn else { return }
        isSigningIn = true
        errorText = nil
        defer { isSigningIn = false }
        do {
            let response = try await request()
            let user = response.user
            defaults.set(user.userId, forKey: "userId")
            defaults.set(response.accessToken, forKey: "accessToken")
            defaults.set(user.name, forKey: "name")
            self.name = user.name
            userId = user.userId
            accessToken = response.accessToken
            onSignedIn?()
        } catch let error as HTTPError {
            switch error {
            case .status(_, let detail): errorText = detail
            case .transport: errorText = "들어가지 못했어요. 연결을 확인하고 다시 해 주세요"
            }
        } catch is CancellationError {
            return
        } catch let error as ASWebAuthenticationSessionError where error.code == .canceledLogin {
            return
        } catch {
            errorText = "들어가지 못했어요. 다시 시도해 주세요."
        }
    }

    func clear() {
        for key in ["userId", "accessToken", "name"] { defaults.removeObject(forKey: key) }
        userId = nil
        accessToken = nil
        name = nil
        errorText = nil
        log("login", "signed out")
    }
}
