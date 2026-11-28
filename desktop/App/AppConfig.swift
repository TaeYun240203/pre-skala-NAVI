import Foundation

@MainActor
struct AppConfig {
    static let defaultHost = "hack2026-team14.pre-skala.com"

    let backendBase: URL
    let chatBase: URL
    let harnessBase: URL
    let vaultBase: URL?
    let workspaceTicketsURL: URL?
    let workspaceSeatURL: URL?
    let workspaceScreenURL: URL?
    let workspaceTerminalURL: URL?
    let chatSocketURL: URL
    let appToken: String
    let chatPollSeconds: Int?
    let displayName: String
    let serverURL: String
    let executorPath: String?
    let startupMessage: String

    init(bundle: Bundle = .main) {
        func value(_ key: String) -> String {
            bundle.object(forInfoDictionaryKey: key) as? String ?? ""
        }

        let secure = value("SKALA_SECURE") != "NO"
        let scheme = secure ? "https" : "http"
        let skala = Self.host(value("SKALA_HOST"), scheme: scheme) ?? Self.host(Self.defaultHost, scheme: scheme)
        let backend = Self.host(value("BACKEND_HOST"), scheme: scheme) ?? skala
        let chat = Self.host(value("CHAT_HOST"), scheme: scheme) ?? skala
        let harness = Self.host(value("HARNESS_HOST"), scheme: scheme) ?? skala
        let vault = Self.host(value("VAULT_HOST"), scheme: scheme)
        let workspace = Self.host(value("WORKSPACE_HOST"), scheme: scheme)
        let wsScheme = secure ? "wss" : "ws"
        let workspaceSocket = Self.host(value("WORKSPACE_HOST"), scheme: wsScheme)
        let fallback = URL(string: "\(scheme)://localhost")!
        backendBase = backend ?? fallback
        chatBase = chat ?? fallback
        harnessBase = harness ?? fallback
        vaultBase = vault?.appending(path: "vault/v1")
        workspaceTicketsURL = workspace?.appending(path: "workspace/v1/tickets")
        workspaceSeatURL = workspace?.appending(path: "workspace/v1/seat")
        workspaceScreenURL = workspaceSocket?.appending(path: "workspace/v1/screen")
        workspaceTerminalURL = workspaceSocket?.appending(path: "workspace/v1/terminal")

        var socket = URLComponents(url: chatBase, resolvingAgainstBaseURL: false)!
        socket.scheme = wsScheme
        socket.path = "/chat/v1/stream"
        chatSocketURL = socket.url!

        appToken = value("APP_TOKEN")
        chatPollSeconds = Int(value("CHAT_POLL_SECONDS")).flatMap { $0 > 0 ? $0 : nil }
        displayName = value("CFBundleDisplayName")
        serverURL = (skala ?? fallback).absoluteString
        let path = value("EXECUTOR_PATH")
        // 설정이 없으면 앱에 들어 있는 실행기(computer/executor)를 쓴다. 설치 패키지는 이 길로 돈다.
        executorPath = path.hasPrefix("/") ? path : bundle.resourceURL?.appending(path: "executor/executor.py").path

        func authority(_ url: URL?) -> String {
            guard let url, let host = url.host else { return "unset" }
            return url.port.map { "\(host):\($0)" } ?? host
        }

        startupMessage = "started backend=\(authority(backend)) chat=\(authority(chat)) "
            + "harness=\(authority(harness)) vault=\(authority(vault)) workspace=\(authority(workspace)) secure=\(secure) "
            + "poll=\(chatPollSeconds.map(String.init) ?? "off") executor_path=\(executorPath == nil ? "no" : "yes")"
    }

    private static func host(_ value: String, scheme: String) -> URL? {
        let authority = value.trimmingCharacters(in: .whitespacesAndNewlines)
        guard let parts = URLComponents(string: "\(scheme)://\(authority)"),
              let host = parts.host, !host.isEmpty,
              host.rangeOfCharacter(from: .whitespacesAndNewlines.union(.controlCharacters)) == nil,
              parts.port.map({ (1...65535).contains($0) }) ?? true,
              parts.user == nil, parts.password == nil, parts.path.isEmpty,
              parts.query == nil, parts.fragment == nil else { return nil }
        return parts.url
    }
}
