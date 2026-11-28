import Foundation
import NaturalLanguage

public struct AOMStart: Codable {
    public private(set) var type = "start"
    public private(set) var v = 1
    public let token: String
    public let userId: String
    public let userName: String?
    public let deviceId: String
    public let sessionId: String
    public let startedAt: String
    public private(set) var audio = AOMAudio()

    public init(
        token: String, userId: String, userName: String?, deviceId: String, sessionId: String,
        startedAt: String
    ) {
        self.token = token
        self.userId = userId
        self.userName = userName
        self.deviceId = deviceId
        self.sessionId = sessionId
        self.startedAt = startedAt
    }
}

public struct AOMAudio: Codable {
    public private(set) var encoding = "pcm_s16le"
    public private(set) var sampleRate = 16_000
    public private(set) var channels = 1
}

public struct AOMLocation: Codable {
    public private(set) var type = "location"
    public let at: String
    public let lat: Double
    public let lng: Double
    public let accuracyM: Double?
    public let speedMps: Double?

    public init(at: String, lat: Double, lng: Double, accuracyM: Double?, speedMps: Double?) {
        self.at = at
        self.lat = lat
        self.lng = lng
        self.accuracyM = accuracyM
        self.speedMps = speedMps
    }
}

public struct AOMStop: Codable {
    public private(set) var type = "stop"

    public init() {}
}

public enum AOMIncoming: Equatable {
    case ready
    case error(code: String, message: String)
    case state(summary: String)
    case transcript(keywords: [String])
    case other

    private struct Frame: Decodable {
        private enum CodingKeys: String, CodingKey {
            case type, code, message, summary, text
        }

        let event: AOMIncoming

        init(from decoder: Decoder) throws {
            let fields = try decoder.container(keyedBy: CodingKeys.self)
            switch try fields.decode(String.self, forKey: .type) {
            case "ready":
                event = .ready
            case "error":
                let code = (try? fields.decode(String.self, forKey: .code)) ?? ""
                let message = (try? fields.decode(String.self, forKey: .message)) ?? ""
                event = .error(code: code, message: message)
            case "state":
                event = .state(summary: try fields.decode(String.self, forKey: .summary))
            case "transcript":
                event = .transcript(keywords: Self.keywords(in: try fields.decode(String.self, forKey: .text)))
            default:
                event = .other
            }
        }

        private static func keywords(in text: String) -> [String] {
            let sentence = String(text.prefix(180))
            let tokenizer = NLTokenizer(unit: .word)
            tokenizer.string = sentence
            var seen = Set<String>()
            let words = tokenizer.tokens(for: sentence.startIndex..<sentence.endIndex)
                .map { String(sentence[$0]) }
                .filter { $0.count >= 2 && $0.contains(where: \.isLetter) && seen.insert($0.lowercased()).inserted }
            return Array(words.sorted { $0.count > $1.count }.prefix(3))
        }
    }

    public static func parse(_ text: String) -> AOMIncoming {
        (try? SkalaJSON.decoder().decode(Frame.self, from: Data(text.utf8)))?.event ?? .other
    }
}
