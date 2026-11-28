import CryptoKit
import Foundation

public enum SignupProfileField: String, CaseIterable {
    case nationality, name, age, phone, occupation

    public var next: Self? {
        Self.allCases.drop(while: { $0 != self }).dropFirst().first
    }

    public var label: String {
        switch self {
        case .nationality: "국적"
        case .name: "이름"
        case .age: "나이"
        case .phone: "전화번호"
        case .occupation: "직업"
        }
    }

    public func normalized(_ input: String) -> String? {
        let value = input.trimmingCharacters(in: .whitespacesAndNewlines)
        let limit: Int
        switch self {
        case .nationality: limit = 80
        case .name, .occupation: limit = 120
        case .age: limit = 3
        case .phone: limit = 32
        }
        let nonPrintable = CharacterSet.controlCharacters
            .union(.whitespacesAndNewlines).subtracting(CharacterSet(charactersIn: " "))
        guard !value.isEmpty, value.unicodeScalars.count <= limit,
              value.rangeOfCharacter(from: nonPrintable) == nil else { return nil }
        if self == .age {
            guard value.utf8.allSatisfy({ (48...57).contains($0) }),
                  let age = Int(value), age <= 130 else { return nil }
            return String(age)
        }
        return value
    }

    public func message(for value: String) -> SendMessageBody {
        let statement: String
        switch self {
        case .nationality: statement = "유저는 \(value) 국적입니다."
        case .name: statement = "유저의 이름은 \(value)입니다."
        case .age: statement = "유저의 나이는 만 \(value)세입니다."
        case .phone: statement = "유저의 전화번호는 \(value)입니다."
        case .occupation: statement = "유저의 직업은 \(value)입니다."
        }
        // Chat deduplicates a retried answer, including after an app restart.
        let digest = Data(SHA256.hash(data: Data(statement.utf8))).base64EncodedString()
        return SendMessageBody(text: statement, clientId: "signup-profile-\(digest)")
    }
}
