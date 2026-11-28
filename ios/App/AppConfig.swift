import Foundation

@MainActor
struct AppConfig {
    static let defaultHost = "hack2026-team14.pre-skala.com"

    let backendBase: URL
    let chatBase: URL
    let harnessBase: URL
    let chatSocketURL: URL
    let aomSocketURL: URL
    let appToken: String
    let chatPollSeconds: Int?
    let vaultBase: URL?
    let workspaceBase: URL?
    let workspaceSocketBase: URL?

    init(info: [String: Any] = Bundle.main.infoDictionary ?? [:]) {
        func value(_ key: String) -> String {
            (info[key] as? String ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        }

        let secure = value("SKALA_SECURE") != "NO"
        let http = secure ? "https" : "http"
        let websocket = secure ? "wss" : "ws"
        let primary = Self.address(value("SKALA_HOST"), scheme: http)
            ?? Self.address(Self.defaultHost, scheme: http)!

        func endpoint(_ key: String, scheme: String, path: String = "") -> URL {
            var components = Self.address(value(key), scheme: scheme) ?? primary
            components.scheme = scheme
            components.path = path
            return components.url!
        }

        backendBase = endpoint("BACKEND_HOST", scheme: http)
        chatBase = endpoint("CHAT_HOST", scheme: http)
        harnessBase = endpoint("HARNESS_HOST", scheme: http)
        chatSocketURL = endpoint("CHAT_HOST", scheme: websocket, path: "/chat/v1/stream")
        aomSocketURL = endpoint("AOM_HOST", scheme: websocket, path: "/aom/v1/stream")
        appToken = value("APP_TOKEN")
        chatPollSeconds = Int(value("CHAT_POLL_SECONDS")).flatMap { $0 > 0 ? $0 : nil }
        var vault = Self.address(value("VAULT_HOST"), scheme: http)
        vault?.path = "/vault/v1"
        vaultBase = vault?.url
        var workspace = Self.address(value("WORKSPACE_HOST"), scheme: http)
        workspace?.path = "/workspace/v1"
        workspaceBase = workspace?.url
        workspace?.scheme = websocket
        workspaceSocketBase = workspace?.url
    }

    private static func address(_ value: String, scheme: String) -> URLComponents? {
        guard value.rangeOfCharacter(from: .whitespacesAndNewlines) == nil,
              !value.contains("%"),
              let components = URLComponents(string: "\(scheme)://\(value)"),
              let host = components.host, !host.isEmpty,
              components.user == nil, components.password == nil,
              components.path.isEmpty, components.query == nil, components.fragment == nil,
              !value.hasSuffix(":"),
              components.port.map({ (1...65535).contains($0) }) ?? true,
              components.url != nil else { return nil }
        return components
    }
}
