import Foundation
import SkalaCore
import GoogleSignIn
import Observation
import UIKit

@MainActor
@Observable
final class LoginStore {
    private let defaults = UserDefaults.standard
    private(set) var userId: String?
    private(set) var accessToken: String?
    private(set) var name: String?
    private(set) var signupProfileField: SignupProfileField?
    let deviceId: String
    var backend: BackendAPI!
    var onSignedIn: (() -> Void)?

    var isSignedIn: Bool { userId != nil && accessToken != nil }
    /// 구글 단추는 클라이언트 아이디가 빌드에 들어 있을 때만 보인다. 비어 있으면 GIDSignIn이 예외로 죽는다.
    let googleEnabled = !(Bundle.main.object(forInfoDictionaryKey: "GIDClientID") as? String ?? "").isEmpty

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
        if let userId, isSignedIn {
            signupProfileField = pendingProfileField(for: userId)
        }
    }

    func signInDev(_ name: String) async throws {
        try await finish(backend.loginDev(name))
    }

    /// 구글 창을 닫으면 GIDSignInError.canceled를 던진다.
    func signInGoogle() async throws {
        guard let root = UIApplication.shared.connectedScenes
            .compactMap({ ($0 as? UIWindowScene)?.keyWindow?.rootViewController }).first else { return }
        let result = try await GIDSignIn.sharedInstance.signIn(withPresenting: root)
        guard let idToken = result.user.idToken?.tokenString else { throw GIDSignInError(.unknown) }
        try await finish(backend.loginGoogle(idToken))
    }

    private func finish(_ response: LoginResponse) throws {
        try Task.checkCancellation()
        if response.isNewUser == true { saveProfileField(.nationality, for: response.user.userId) }
        signupProfileField = pendingProfileField(for: response.user.userId)
        userId = response.user.userId
        accessToken = response.accessToken
        self.name = response.user.name
        defaults.set(response.user.userId, forKey: "userId")
        defaults.set(response.accessToken, forKey: "accessToken")
        defaults.set(response.user.name, forKey: "name")
        onSignedIn?()
    }

    func advanceSignupProfile(_ field: SignupProfileField, for account: String) {
        guard userId == account, signupProfileField == field else { return }
        saveProfileField(field.next, for: account)
        signupProfileField = field.next
    }

    private func pendingProfileField(for account: String) -> SignupProfileField? {
        if let field = defaults.string(forKey: "signupProfileField.\(account)") {
            return SignupProfileField(rawValue: field)
        }
        return defaults.bool(forKey: "signupNationalityPending.\(account)") ? .nationality : nil
    }

    private func saveProfileField(_ field: SignupProfileField?, for account: String) {
        defaults.set(field?.rawValue, forKey: "signupProfileField.\(account)")
        defaults.removeObject(forKey: "signupNationalityPending.\(account)")
    }

    func clear() {
        GIDSignIn.sharedInstance.signOut()
        userId = nil
        accessToken = nil
        name = nil
        signupProfileField = nil
        for key in ["userId", "accessToken", "name"] {
            defaults.removeObject(forKey: key)
        }
    }
}
