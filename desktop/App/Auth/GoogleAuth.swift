import AppKit
import AuthenticationServices
import CryptoKit
import Foundation

/// 구글 로그인 창(PKCE)을 띄워 ID 토큰을 받는다. 앱이 팀 서명 없이 돌아 GoogleSignIn이 쓰는 키체인을 쓸 수 없다.
/// iPhone 앱과 같은 iOS 유형 클라이언트 아이디를 쓰므로 계정 서버가 같은 아이디로 토큰을 확인한다.
@MainActor
final class GoogleAuth: NSObject, ASWebAuthenticationPresentationContextProviding {
    static let clientID = (Bundle.main.object(forInfoDictionaryKey: "GIDClientID") as? String ?? "")
        .trimmingCharacters(in: .whitespacesAndNewlines)
    /// 연동에 쓰는 서버(웹 유형) 클라이언트. GoogleSignIn처럼 audience로 실어 토큰 응답의 server_code를 받는다.
    static let serverClientID = (Bundle.main.object(forInfoDictionaryKey: "GIDServerClientID") as? String ?? "")
        .trimmingCharacters(in: .whitespacesAndNewlines)

    struct Failure: Error {}

    private var session: ASWebAuthenticationSession?

    nonisolated func presentationAnchor(for session: ASWebAuthenticationSession) -> ASPresentationAnchor {
        MainActor.assumeIsolated { NSApp.keyWindow ?? NSApp.windows.first ?? NSWindow() }
    }

    /// 창을 닫으면 ASWebAuthenticationSessionError.canceledLogin을 던진다.
    func idToken() async throws -> String {
        guard let token = try await authorize(scopes: [])["id_token"] as? String else { throw Failure() }
        return token
    }

    /// 그 서비스(calendar, gmail)의 읽기·쓰기 권한을 받고, 서버가 바꿀 일회용 코드를 돌려준다.
    func serverCode(for service: String) async throws -> String {
        guard !Self.serverClientID.isEmpty else { throw Failure() }
        let body = try await authorize(scopes: Self.googleScopes(for: service),
                                       audience: Self.serverClientID)
        guard let code = body["server_code"] as? String else { throw Failure() }
        return code
    }

    private static func googleScopes(for service: String) -> [String] {
        switch service {
        case "calendar": ["https://www.googleapis.com/auth/calendar.events"]
        case "gmail": ["https://www.googleapis.com/auth/gmail.readonly", "https://www.googleapis.com/auth/gmail.compose"]
        default: []
        }
    }

    private func authorize(scopes: [String], audience: String? = nil) async throws -> [String: Any] {
        let clientID = Self.clientID
        let scheme = clientID.split(separator: ".").reversed().joined(separator: ".")
        let redirect = "\(scheme):/oauth2redirect"
        let verifier = Self.random()
        let state = Self.random()
        var authorize = URLComponents(string: "https://accounts.google.com/o/oauth2/v2/auth")!
        authorize.queryItems = [
            URLQueryItem(name: "client_id", value: clientID),
            URLQueryItem(name: "redirect_uri", value: redirect),
            URLQueryItem(name: "response_type", value: "code"),
            URLQueryItem(name: "scope", value: (["openid", "email", "profile"] + scopes).joined(separator: " ")),
            URLQueryItem(name: "code_challenge", value: Self.base64URL(Data(SHA256.hash(data: Data(verifier.utf8))))),
            URLQueryItem(name: "code_challenge_method", value: "S256"),
            URLQueryItem(name: "state", value: state),
        ] + (audience.map { [URLQueryItem(name: "audience", value: $0)] } ?? [])
        let callback: URL = try await withCheckedThrowingContinuation { continuation in
            let session = ASWebAuthenticationSession(url: authorize.url!, callbackURLScheme: scheme) { url, error in
                if let url {
                    continuation.resume(returning: url)
                } else {
                    continuation.resume(throwing: error ?? Failure())
                }
            }
            session.presentationContextProvider = self
            self.session = session
            session.start()
        }
        session = nil

        let items = URLComponents(url: callback, resolvingAgainstBaseURL: false)?.queryItems ?? []
        guard items.first(where: { $0.name == "state" })?.value == state,
              let code = items.first(where: { $0.name == "code" })?.value else { throw Failure() }

        var form = URLComponents()
        form.queryItems = [
            URLQueryItem(name: "code", value: code),
            URLQueryItem(name: "client_id", value: clientID),
            URLQueryItem(name: "redirect_uri", value: redirect),
            URLQueryItem(name: "grant_type", value: "authorization_code"),
            URLQueryItem(name: "code_verifier", value: verifier),
        ]
        var request = URLRequest(url: URL(string: "https://oauth2.googleapis.com/token")!)
        request.httpMethod = "POST"
        request.setValue("application/x-www-form-urlencoded", forHTTPHeaderField: "Content-Type")
        request.httpBody = Data((form.percentEncodedQuery ?? "").utf8)
        let (data, response) = try await URLSession.shared.data(for: request)
        guard (response as? HTTPURLResponse)?.statusCode == 200,
              let body = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else { throw Failure() }
        return body
    }

    private static func random() -> String {
        base64URL(Data((0..<32).map { _ in UInt8.random(in: .min ... .max) }))
    }

    private static func base64URL(_ data: Data) -> String {
        data.base64EncodedString()
            .replacingOccurrences(of: "+", with: "-")
            .replacingOccurrences(of: "/", with: "_")
            .replacingOccurrences(of: "=", with: "")
    }
}
