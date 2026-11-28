import Foundation

public enum VaultKind: String {
    case login, card
}

public enum VaultField: Hashable {
    case site, label, username, password, totp, paymentPassword, cardNumber, cardExpiry, cardCvc, cardHolder
}

public enum VaultFieldError: Equatable {
    case site, label, tooLong, cardNumber, cardExpiry, cardCvc, totpSeed, otpauth
}

public struct VaultForm: Equatable {
    public var kind: VaultKind = .login
    public var site = ""
    public var label = ""
    public var username = ""
    public var password = ""
    public var totp = ""
    public var paymentPassword = ""
    public var cardNumber = ""
    public var cardExpiry = ""
    public var cardCvc = ""
    public var cardHolder = ""

    public init() {}
}

public struct VaultCheck: Equatable {
    public let errors: [VaultField: VaultFieldError]
    public let totpDropped: Bool
    public let body: VaultPutBody?
}

public enum VaultOTP: Equatable {
    case none
    case seed(String)
    case dropped
    case invalid(VaultFieldError)
}

public enum VaultRules {
    public static let maxSiteLength = 255
    public static let maxLabelLength = 40
    public static let maxValueLength = 256
    public static let otpDigits = 6
    public static let otpPeriod = 30

    public static func check(_ form: VaultForm) -> VaultCheck {
        let site = form.site.trimmingCharacters(in: .whitespacesAndNewlines)
        let label = form.label.trimmingCharacters(in: .whitespacesAndNewlines)
        let hostname = site.dropFirst("https://".count)
        var errors: [VaultField: VaultFieldError] = [:]
        var hasRequiredFields = !site.isEmpty && !label.isEmpty
        var values: [String: String] = [:]
        var totpDropped = false

        if !site.isEmpty && (!site.hasPrefix("https://") || hostname.isEmpty
            || hostname.rangeOfCharacter(from: CharacterSet(charactersIn: "/?#").union(.whitespacesAndNewlines)) != nil
            || site.unicodeScalars.count > maxSiteLength) {
            errors[.site] = .site
        }
        if label.unicodeScalars.count > maxLabelLength { errors[.label] = .label }

        func checkValue(_ value: String, field: VaultField, key: String, required: Bool = true) {
            if value.isEmpty {
                if required { hasRequiredFields = false }
            } else if value.unicodeScalars.count > maxValueLength {
                errors[field] = .tooLong
            } else {
                values[key] = value
            }
        }

        switch form.kind {
        case .login:
            checkValue(form.username, field: .username, key: "username")
            checkValue(form.password, field: .password, key: "password")
            switch otp(form.totp) {
            case .none: break
            case let .seed(seed): values["totp_seed"] = seed
            case .dropped: totpDropped = true
            case let .invalid(error): errors[.totp] = error
            }
            checkValue(form.paymentPassword, field: .paymentPassword, key: "payment_password", required: false)
        case .card:
            let number = form.cardNumber.filter { $0 != " " && $0 != "-" }
            let expiry = form.cardExpiry.trimmingCharacters(in: .whitespacesAndNewlines)
            let cvc = form.cardCvc.trimmingCharacters(in: .whitespacesAndNewlines)
            hasRequiredFields = hasRequiredFields && !number.isEmpty && !expiry.isEmpty && !cvc.isEmpty
            if !number.isEmpty && !digits(number, count: 12...19) { errors[.cardNumber] = .cardNumber }
            if !expiry.isEmpty && expiry.range(of: "^(0[1-9]|1[0-2])/[0-9]{2}$", options: .regularExpression) == nil {
                errors[.cardExpiry] = .cardExpiry
            }
            if !cvc.isEmpty && !digits(cvc, count: 3...4) { errors[.cardCvc] = .cardCvc }
            values["card_number"] = number
            values["card_expiry"] = expiry
            values["card_cvc"] = cvc
            checkValue(form.cardHolder, field: .cardHolder, key: "card_holder", required: false)
        }
        let body = hasRequiredFields && errors.isEmpty
            ? VaultPutBody(site: site, kind: form.kind.rawValue, label: label, values: values) : nil
        return VaultCheck(errors: errors, totpDropped: totpDropped, body: body)
    }

    public static func otp(_ input: String) -> VaultOTP {
        let value = input.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !value.isEmpty else { return .none }
        guard value.lowercased().hasPrefix("otpauth://") else { return seed(value) }
        guard let components = URLComponents(string: value),
              let host = components.host, !host.isEmpty, let query = components.queryItems,
              let secret = query.first(where: { $0.name == "secret" })?.value,
              case let .seed(normalized) = seed(secret) else { return .invalid(.otpauth) }

        func matches(_ name: String, expected: String) -> Bool {
            guard let item = query.first(where: { $0.name == name }) else { return true }
            return item.value?.uppercased() == expected
        }
        guard host.lowercased() == "totp",
              matches("digits", expected: String(otpDigits)),
              matches("period", expected: String(otpPeriod)),
              matches("algorithm", expected: "SHA1") else { return .dropped }
        return .seed(normalized)
    }

    public static func host(of site: String) -> String {
        site.hasPrefix("https://") ? String(site.dropFirst("https://".count)) : site
    }

    public static func masked(_ item: VaultItem) -> String {
        guard item.kind == VaultKind.card.rawValue else { return "••••••" }
        return item.hint.map { "•••• \($0)" } ?? "••••"
    }

    private static func digits(_ value: String, count: ClosedRange<Int>) -> Bool {
        count.contains(value.utf8.count) && value.utf8.allSatisfy { (48...57).contains($0) }
    }

    private static func seed(_ value: String) -> VaultOTP {
        let scalars = value.unicodeScalars.filter { !CharacterSet.whitespacesAndNewlines.contains($0) }
        guard scalars.count <= maxValueLength else { return .invalid(.tooLong) }
        var normalized = String.UnicodeScalarView()
        var hasSymbol = false
        var inPadding = false
        for scalar in scalars {
            switch scalar.value {
            case 61 where hasSymbol:
                inPadding = true
                normalized.append(scalar)
            case 65...90, 50...55:
                guard !inPadding else { return .invalid(.totpSeed) }
                hasSymbol = true
                normalized.append(scalar)
            case 97...122:
                guard !inPadding else { return .invalid(.totpSeed) }
                hasSymbol = true
                normalized.append(UnicodeScalar(scalar.value - 32)!)
            default:
                return .invalid(.totpSeed)
            }
        }
        return hasSymbol ? .seed(String(normalized)) : .invalid(.totpSeed)
    }
}
