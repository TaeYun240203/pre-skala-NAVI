import Foundation

public struct ChatMessage: Codable, Equatable {
    public let id: Int
    public let role: String
    public let kind: String?
    public let source: String?
    public let replyTo: Int?
    public let text: String
    public let buttons: [String]
    public let notify: String?
    public let at: String

    public init(
        id: Int, role: String, kind: String? = nil, source: String? = nil,
        replyTo: Int? = nil, text: String, buttons: [String] = [], notify: String? = nil,
        at: String
    ) {
        self.id = id
        self.role = role
        self.kind = kind
        self.source = source
        self.replyTo = replyTo
        self.text = text
        self.buttons = buttons
        self.notify = notify
        self.at = at
    }

    private enum CodingKeys: String, CodingKey {
        case id, role, kind, source, replyTo, text, buttons, notify, at
    }

    public init(from decoder: Decoder) throws {
        let values = try decoder.container(keyedBy: CodingKeys.self)
        self.init(
            id: try values.decode(Int.self, forKey: .id),
            role: try values.decode(String.self, forKey: .role),
            kind: try values.decodeIfPresent(String.self, forKey: .kind),
            source: try values.decodeIfPresent(String.self, forKey: .source),
            replyTo: try values.decodeIfPresent(Int.self, forKey: .replyTo),
            text: try values.decode(String.self, forKey: .text),
            buttons: try values.decodeIfPresent([String].self, forKey: .buttons) ?? [],
            notify: try values.decodeIfPresent(String.self, forKey: .notify),
            at: try values.decode(String.self, forKey: .at)
        )
    }
}

public struct MessagesResponse: Codable {
    public let messages: [ChatMessage]
}

public struct MessageResponse: Codable {
    public let message: ChatMessage
}

public struct SendMessageBody: Codable {
    public let text: String
    public let clientId: String
    public let replyTo: Int?

    public init(text: String, clientId: String, replyTo: Int? = nil) {
        self.text = text
        self.clientId = clientId
        self.replyTo = replyTo
    }

    public static func nationalityAnswer(_ input: String) -> Self? {
        let nationality = input.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !nationality.isEmpty, nationality.unicodeScalars.count <= 80,
              nationality.rangeOfCharacter(from: .controlCharacters.union(.newlines)) == nil else { return nil }
        return Self(text: "유저는 \(nationality) 국적입니다.", clientId: "13eb2756-c40f-4397-84cc-4758503d0d71")
    }
}

public struct LoginResponse: Codable {
    public let accessToken: String
    public let expiresAt: String
    public let user: User
    public let isNewUser: Bool?
}

public struct User: Codable {
    public let userId: String
    public let name: String
    public let email: String?
    public let picture: String?
    public let plan: String?
    public let profile: Profile?
}

public struct Profile: Codable {
    public let age: Int?
    public let phone: String?
    public let occupation: String?
}

public struct ProfilePatch: Codable {
    public let age: Int?
    public let phone: String?
    public let occupation: String?

    public init(age: Int?, phone: String?, occupation: String?) {
        self.age = age
        self.phone = phone
        self.occupation = occupation
    }

    public func encode(to encoder: Encoder) throws {
        var values = encoder.container(keyedBy: CodingKeys.self)
        try values.encode(age, forKey: .age)
        try values.encode(phone, forKey: .phone)
        try values.encode(occupation, forKey: .occupation)
    }
}

public struct IntegrationsResponse: Codable {
    public let google: GoogleIntegration
    public let slack: SlackIntegration?
}

public struct SlackIntegration: Codable, Equatable {
    public let connected: Bool
    public let status: String
    public let teamId: String?
    public let teamName: String?
    public let slackUserId: String?

    private enum CodingKeys: String, CodingKey {
        case connected, status, teamId, teamName, slackUserId
    }

    public init(from decoder: Decoder) throws {
        let values = try decoder.container(keyedBy: CodingKeys.self)
        connected = try values.decode(Bool.self, forKey: .connected)
        status = try values.decodeIfPresent(String.self, forKey: .status)
            ?? (connected ? "connected" : "disconnected")
        teamId = try values.decodeIfPresent(String.self, forKey: .teamId)
        teamName = try values.decodeIfPresent(String.self, forKey: .teamName)
        slackUserId = try values.decodeIfPresent(String.self, forKey: .slackUserId)
    }
}

public struct SlackAuthorization: Codable {
    public let authorizationUrl: String
}

public struct SlackConsentBody: Codable, Equatable {
    public let code: String
    public let state: String

    public init(code: String, state: String) {
        self.code = code
        self.state = state
    }
}

public enum SlackCallback: Equatable {
    public static let scheme = "mrskala"

    case consent(SlackConsentBody)
    case denied
    case invalid

    public static func parse(_ url: URL) -> SlackCallback {
        guard let parts = URLComponents(url: url, resolvingAgainstBaseURL: false),
              parts.scheme?.lowercased() == scheme, parts.host == "slack", parts.path == "/callback"
        else { return .invalid }
        func item(_ name: String) -> String? {
            parts.queryItems?.first { $0.name == name }?.value.flatMap { $0.isEmpty ? nil : $0 }
        }
        if item("error") != nil { return .denied }
        guard let code = item("code"), let state = item("state") else { return .invalid }
        return .consent(SlackConsentBody(code: code, state: state))
    }
}

public struct GoogleIntegration: Codable {
    public let connected: Bool
    public let email: String?
    public let services: [String]

    private enum CodingKeys: String, CodingKey {
        case connected, email, services
    }

    public init(from decoder: Decoder) throws {
        let values = try decoder.container(keyedBy: CodingKeys.self)
        connected = try values.decode(Bool.self, forKey: .connected)
        email = try values.decodeIfPresent(String.self, forKey: .email)
        services = try values.decodeIfPresent([String].self, forKey: .services) ?? []
    }
}

public struct SchedulesResponse: Codable {
    public let schedules: [Schedule]
}

public struct Schedule: Codable {
    public let scheduleId: String
    public let title: String
    public let `repeat`: String
    public let nextAt: String?
    public let enabled: Bool
    public let createdAt: String
}

public struct SchedulePatch: Codable {
    public let enabled: Bool

    public init(enabled: Bool) {
        self.enabled = enabled
    }
}

public struct APIErrorBody: Codable {
    public let detail: String?
}

public struct VaultItem: Codable, Equatable {
    public let id: String
    public let site: String
    public let kind: String
    public let label: String
    public let fields: [String]
    public let hint: String?
    public let updatedAt: String?

    private enum CodingKeys: String, CodingKey {
        case id, site, kind, label, fields, hint, updatedAt
    }

    public init(from decoder: Decoder) throws {
        let values = try decoder.container(keyedBy: CodingKeys.self)
        id = try values.decode(String.self, forKey: .id)
        site = try values.decode(String.self, forKey: .site)
        kind = try values.decode(String.self, forKey: .kind)
        label = try values.decode(String.self, forKey: .label)
        fields = try values.decodeIfPresent([String].self, forKey: .fields) ?? []
        hint = try values.decodeIfPresent(String.self, forKey: .hint)
        updatedAt = try values.decodeIfPresent(String.self, forKey: .updatedAt)
    }
}

public struct VaultItemsResponse: Codable {
    public let items: [VaultItem]
}

public struct VaultPutBody: Codable, Equatable {
    public let site: String
    public let kind: String
    public let label: String
    public let values: [String: String]

    public init(site: String, kind: String, label: String, values: [String: String]) {
        self.site = site
        self.kind = kind
        self.label = label
        self.values = values
    }
}

public struct TicketRequest: Codable {
    public let `for`: String

    public init(for panel: String) {
        self.for = panel
    }
}

public struct TicketResponse: Codable {
    public let ticket: String
    public let expiresAt: String?
}

public enum SkalaJSON {
    public static func encoder() -> JSONEncoder {
        let encoder = JSONEncoder()
        encoder.keyEncodingStrategy = .convertToSnakeCase
        return encoder
    }

    public static func decoder() -> JSONDecoder {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        return decoder
    }
}
