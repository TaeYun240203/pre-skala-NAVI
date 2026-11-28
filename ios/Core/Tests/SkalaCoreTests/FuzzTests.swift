import Foundation
import XCTest
import SkalaCore

enum FuzzSettings {
    static let defaultSeed: UInt64 = 1

    static func forEachCase(name: String, baseCount: Int,
                            body: (UInt64, inout SeededGenerator, Bool) throws -> Void) rethrows {
        let environment = ProcessInfo.processInfo.environment
        let trace = environment["FUZZ_TRACE"] == "1"
        if let only = environment["FUZZ_ONE"].flatMap(UInt64.init) {
            if trace { write("\(name) seed=\(only)") }
            var generator = SeededGenerator(seed: only)
            try body(only, &generator, true)
            return
        }
        let scale = environment["FUZZ_SCALE"].flatMap(Int.init) ?? 1
        guard scale > 0 else { return }
        let (count, overflow) = baseCount.multipliedReportingOverflow(by: scale)
        guard !overflow else {
            XCTFail("FUZZ_SCALE overflows the case count")
            return
        }
        var seeds = SeededGenerator(seed: environment["FUZZ_SEED"].flatMap(UInt64.init) ?? defaultSeed)
        for _ in 0..<count {
            let seed = seeds.next()
            if trace { write("\(name) seed=\(seed)") }
            var generator = SeededGenerator(seed: seed)
            try body(seed, &generator, false)
        }
    }

    static func write(_ line: String) {
        FileHandle.standardError.write(Data((line + "\n").utf8))
    }
}

extension FuzzTests {
    private struct SocketFrame: Codable {
        let type: String
        var lastId: Int?
        var message: ChatMessage?
        var code: String?
        var summary: String?
        var data: String?
    }

    func testFuzzF9SocketFrames() throws {
        let name = "F9"
        try FuzzSettings.forEachCase(name: name, baseCount: Self.f9Cases) { seed, random, trace in
            let id = Int.random(in: 0...10_000, using: &random)
            let value = randomText(&random)
            let chat = ChatMessage(id: id, role: "agent", text: value, buttons: [value], at: Self.time)
            let frames: [(SocketFrame, ChatSocketIncoming, AOMIncoming)] = [
                (SocketFrame(type: "ready", lastId: id), .ready(lastId: id), .ready),
                (SocketFrame(type: "message", message: chat), .message(chat), .other),
                (SocketFrame(type: "error", code: value), .other, .error(code: value, message: "")),
                (SocketFrame(type: "state", summary: value), .other, .state(summary: value)),
            ]
            let (frame, expectedChat, expectedAOM) = frames.randomElement(using: &random)!
            let encoded = try sortedEncoder().encode(frame)
            let valid = String(decoding: encoded, as: UTF8.self)
            switch Int.random(in: 0...3, using: &random) {
            case 0:
                if trace { _ = tag(name, seed, value.debugDescription, trace: true) }
                _ = ChatSocketIncoming.parse(value)
                _ = AOMIncoming.parse(value)
            case 1:
                let damaged = String(decoding: changed(encoded, &random), as: UTF8.self)
                if trace { _ = tag(name, seed, damaged.debugDescription, trace: true) }
                _ = ChatSocketIncoming.parse(damaged)
                _ = AOMIncoming.parse(damaged)
            case 2:
                let cases: [(String, ChatSocketIncoming, AOMIncoming)] = [
                    (#"{"last_id":1}"#, .other, .other),
                    (#"{"type":7}"#, .other, .other),
                    (#"{"type":"unknown"}"#, .other, .other),
                    (#"{"type":"READY","last_id":0}"#, .other, .other),
                    (#"{"type":"ready","last_id":"1"}"#, .other, .ready),
                    (#"{"type":"message","message":{"id":"1","role":"agent","text":"","at":""}}"#, .other, .other),
                    (#"{"type":"error","code":1,"message":"example"}"#, .other, .error(code: "", message: "example")),
                    (#"{"type":"error","code":"internal","message":[]}"#, .other, .error(code: "internal", message: "")),
                    (#"{"type":"error","message":"example"}"#, .other, .error(code: "", message: "example")),
                    (#"{"type":"state"}"#, .other, .other),
                ]
                let (changed, expectedChat, expectedAOM) = cases.randomElement(using: &random)!
                let detail = tag(name, seed, changed, trace: trace)
                XCTAssertEqual(ChatSocketIncoming.parse(changed), expectedChat, detail)
                XCTAssertEqual(AOMIncoming.parse(changed), expectedAOM, detail)
                let depth = Int.random(in: 1...1_000, using: &random)
                let nested = String(repeating: "[", count: depth) + "0" + String(repeating: "]", count: depth)
                _ = ChatSocketIncoming.parse(nested)
                _ = AOMIncoming.parse(nested)
            default:
                break
            }
            let detail = tag(name, seed, valid, trace: trace)
            XCTAssertEqual(ChatSocketIncoming.parse(valid), expectedChat, detail)
            XCTAssertEqual(AOMIncoming.parse(valid), expectedAOM, detail)

            // Encode the text itself first so its leading Unicode scalars stay intact.
            let messageText = String(decoding: try sortedEncoder().encode(value), as: UTF8.self)
            let errorJSON = "{\"type\":\"error\",\"code\":\"internal\",\"message\":\(messageText)}"
            XCTAssertEqual(AOMIncoming.parse(errorJSON), .error(code: "internal", message: value), detail)
        }
    }

    private func matches(_ value: String, _ regex: String) -> Bool {
        value.range(of: regex, options: .regularExpression) != nil
    }

    private func trim(_ value: String) -> String {
        value.trimmingCharacters(in: .whitespacesAndNewlines)
    }

    func testFuzzF10VaultForm() {
        let name = "F10"
        FuzzSettings.forEachCase(name: name, baseCount: Self.f10Cases) { seed, random, trace in
            var form = VaultForm()
            form.kind = Bool.random(using: &random) ? .login : .card
            let arbitrary = randomText(&random)
            form.site = ["https://example.com", "", "http://example.com", "https://example.com/pay",
                         " https://example.com:8443 ", "https://" + arbitrary].randomElement(using: &random)!
            form.label = ["", "  Demo  ", arbitrary, String(repeating: "한", count: 40),
                          String(repeating: "a", count: 41)].randomElement(using: &random)!
            let valueChoices = ["", "Demo", " space ", arbitrary, String(repeating: "🧪", count: 256),
                                String(repeating: "a", count: 257)]
            form.username = valueChoices.randomElement(using: &random)!
            form.password = valueChoices.randomElement(using: &random)!
            form.cardHolder = valueChoices.randomElement(using: &random)!
            form.cardNumber = ["", "1234 5678-9012 3456", arbitrary,
                               String(repeating: "4", count: Int.random(in: 11...20, using: &random))]
                .randomElement(using: &random)!
            form.cardExpiry = ["", " 01/30 ", "13/28", "12/28", "1/28", arbitrary].randomElement(using: &random)!
            form.cardCvc = ["", "123", "1234", "12", "12x", arbitrary].randomElement(using: &random)!
            let otpOptions: [(String, String?, Bool, VaultFieldError?)] = [
                ("", nil, false, nil),
                ("jbsw y3dp", "JBSWY3DP", false, nil),
                ("JB=SW", nil, false, .totpSeed),
                ("otpauth://totp/Demo?secret=JBSWY3DP&digits=8", nil, true, nil),
                ("otpauth://totp/Demo", nil, false, .otpauth),
            ]
            let (otp, seedValue, otpDropped, otpError) = otpOptions.randomElement(using: &random)!
            form.totp = otp
            let detail = tag(name, seed, String(reflecting: form), trace: trace)
            let result = VaultRules.check(form)
            XCTAssertEqual(result, VaultRules.check(form), detail)
            let site = trim(form.site)
            let label = trim(form.label)
            let number = form.cardNumber.replacingOccurrences(of: " ", with: "").replacingOccurrences(of: "-", with: "")
            let expiry = trim(form.cardExpiry)
            let cvc = trim(form.cardCvc)
            let required = form.kind == .login
                ? [site, label, form.username, form.password]
                : [site, label, number, expiry, cvc]
            var expected: [VaultField: VaultFieldError] = [:]
            if !site.isEmpty && (!matches(site, #"^https://[^/?#\s]+\z"#)
                || site.unicodeScalars.count > 255) { expected[.site] = .site }
            if label.unicodeScalars.count > 40 { expected[.label] = .label }
            if form.kind == .login {
                if form.username.unicodeScalars.count > 256 { expected[.username] = .tooLong }
                if form.password.unicodeScalars.count > 256 { expected[.password] = .tooLong }
                expected[.totp] = otpError
            } else {
                if !number.isEmpty && !matches(number, #"^[0-9]{12,19}\z"#) { expected[.cardNumber] = .cardNumber }
                if !expiry.isEmpty && !matches(expiry, #"^(0[1-9]|1[0-2])/[0-9]{2}\z"#) { expected[.cardExpiry] = .cardExpiry }
                if !cvc.isEmpty && !matches(cvc, #"^[0-9]{3,4}\z"#) { expected[.cardCvc] = .cardCvc }
                if form.cardHolder.unicodeScalars.count > 256 { expected[.cardHolder] = .tooLong }
            }
            XCTAssertEqual(result.errors, expected, detail)
            XCTAssertEqual(result.totpDropped, form.kind == .login && otpDropped, detail)
            let canSave = expected.isEmpty && !required.contains("")
            XCTAssertEqual(result.body != nil, canSave, detail)
            if let body = result.body {
                XCTAssertEqual(body.site, site, detail)
                XCTAssertEqual(body.label, label, detail)
                XCTAssertEqual(body.kind, form.kind.rawValue, detail)
                if form.kind == .login {
                    var values = ["username": form.username, "password": form.password]
                    values["totp_seed"] = seedValue
                    XCTAssertEqual(body.values, values, detail)
                } else {
                    var values = ["card_number": number, "card_expiry": expiry, "card_cvc": cvc]
                    if !form.cardHolder.isEmpty { values["card_holder"] = form.cardHolder }
                    XCTAssertEqual(body.values, values, detail)
                }
            }
            var inactiveChanged = form
            if form.kind == .login { inactiveChanged.cardNumber = arbitrary + "!" }
            else { inactiveChanged.totp = arbitrary + "!" }
            XCTAssertEqual(VaultRules.check(inactiveChanged), result, detail)
        }
    }

    func testFuzzF11OtpAuth() {
        let name = "F11"
        FuzzSettings.forEachCase(name: name, baseCount: Self.f11Cases) { seed, random, trace in
            let secrets: [(String?, String?)] = [
                ("jbsw%20y3dp", "JBSWY3DP"), ("JBSWY3DP%3D%3D", "JBSWY3DP=="),
                ("ABC234", "ABC234"), ("JB%3DSW", nil), ("hi1", nil), ("", nil), (nil, nil),
            ]
            let (secret, normalized) = secrets.randomElement(using: &random)!
            let digits = [nil, "6", "8", "0", "06", "bad"].randomElement(using: &random)!
            let period = [nil, "30", "60", "5", "bad"].randomElement(using: &random)!
            let algorithm = [nil, "SHA1", "sha1", "ShA1", "SHA256", "MD5"].randomElement(using: &random)!
            let host = ["totp", "ToTp", "hotp", "other-\(seed)"].randomElement(using: &random)!
            let scheme = Bool.random(using: &random) ? "OTPAUTH" : "otpauth"
            let parameters = [("secret", secret), ("digits", digits), ("period", period), ("algorithm", algorithm)]
                .compactMap { key, value in value.map { "\(key)=\($0)" } }
                .shuffled(using: &random)
            let input = "\(scheme)://\(host)/Demo?" + parameters.joined(separator: "&")
            let detail = tag(name, seed, input, trace: trace)
            let result = VaultRules.otp(input)
            if let normalized {
                let supported = host.lowercased() == "totp" && (digits == nil || digits == "6")
                    && (period == nil || period == "30") && (algorithm == nil || algorithm?.uppercased() == "SHA1")
                XCTAssertEqual(result, supported ? .seed(normalized) : .dropped, detail)
                if case let .seed(value) = result { XCTAssertTrue(matches(value, #"^[A-Z2-7]+=*\z"#), detail) }
            } else {
                XCTAssertEqual(result, .invalid(.otpauth), detail)
            }
            let broken = "\(scheme)://[\(seed)?secret=ABC234"
            XCTAssertEqual(VaultRules.otp(broken), .invalid(.otpauth), detail)
            _ = VaultRules.otp(randomText(&random))
        }
    }

    func testFuzzF12TerminalBuffer() {
        let name = "F12"
        let visible = Array("abc123한글🧪🙂\n".unicodeScalars)
        let mixed = visible + Array("\r\u{8}\t\u{1B}[]012;m\u{7}\u{0}\u{7F}\u{85}\\".unicodeScalars)
        FuzzSettings.forEachCase(name: name, baseCount: Self.f12Cases) { seed, random, trace in
            let plain = Bool.random(using: &random)
            let alphabet = plain ? visible : mixed
            let scalars = (0..<Int.random(in: 0...2_000, using: &random)).map { _ in
                alphabet.randomElement(using: &random)!
            }
            let input = String(String.UnicodeScalarView(scalars))
            let cuts = (0..<Int.random(in: 1...5, using: &random)).map { _ in
                Int.random(in: 0...scalars.count, using: &random)
            }.sorted() + [scalars.count]
            let detail = tag(name, seed, "\(input.debugDescription) cuts=\(cuts)", trace: trace)
            var whole = TerminalBuffer()
            whole.append(input)

            var split = TerminalBuffer()
            var offset = 0
            for end in cuts {
                split.append(String(String.UnicodeScalarView(Array(scalars[offset..<end]))))
                offset = end
            }
            XCTAssertEqual(split.lines, whole.lines, detail)
            let lines = whole.lines
            XCTAssertTrue((1...2_000).contains(lines.count), detail)
            XCTAssertTrue(lines.allSatisfy { line in
                line.unicodeScalars.allSatisfy { $0.value >= 0x20 && !(0x7F...0x9F).contains($0.value) }
            }, detail)
            if plain {
                let expected = input.split(separator: "\n", omittingEmptySubsequences: false).map(String.init)
                XCTAssertEqual(lines, expected.isEmpty ? [""] : Array(expected.suffix(2_000)), detail)
            }
            let cut = cuts[0]
            split.reset()
            XCTAssertEqual(split.lines, [""], detail)
            let tail = String(String.UnicodeScalarView(Array(scalars[cut...])))
            split.append(tail)
            var reference = TerminalBuffer()
            reference.append(tail)
            XCTAssertEqual(split.lines, reference.lines, detail)
        }
    }

    func testFuzzF13WorkspaceMessages() throws {
        let name = "F13"
        try FuzzSettings.forEachCase(name: name, baseCount: Self.f13Cases) { seed, random, trace in
            let status = Int.random(in: 100...599, using: &random)
            let randomBytes = bytes(Int.random(in: 0...512, using: &random), &random)
            let detail = tag(name, seed, "\(status) \(hex(randomBytes))", trace: trace)
            if status == 401 {
                XCTAssertEqual(TicketOutcome.from(status: status, body: randomBytes), .stop(.unauthorized), detail)
            } else if status == 404 {
                XCTAssertEqual(TicketOutcome.from(status: status, body: randomBytes), .stop(.notFound), detail)
            } else if !(200...299).contains(status) {
                XCTAssertEqual(TicketOutcome.from(status: status, body: randomBytes), .retry, detail)
            } else {
                _ = TicketOutcome.from(status: status, body: randomBytes)
            }
            let tickets = ["", "valid_9-OK", "dot.invalid", " space", "tilde~",
                           String(repeating: "a", count: Int.random(in: 127...129, using: &random)),
                           randomText(&random)]
            let ticket = tickets.randomElement(using: &random)!
            let body = try json(["ticket": ticket, "expires_at": Self.time])
            let expected: TicketOutcome = matches(ticket, #"^[A-Za-z0-9_-]{1,128}\z"#) ? .ticket(ticket) : .retry
            let ticketDetail = tag(name, seed, ticket.debugDescription, trace: trace)
            XCTAssertEqual(TicketOutcome.from(status: 200, body: body), expected, ticketDetail)
            XCTAssertEqual(TicketOutcome.from(status: 200, body: try json(["ticket": 7])), .retry, detail)
            XCTAssertEqual(TicketOutcome.from(status: 200, body: try json(["expires_at": Self.time])), .retry, detail)
            let output = randomText(&random)
            let outputFrame = SocketFrame(type: "output", data: output)
            let outputData = try sortedEncoder().encode(outputFrame)
            let outputText = String(decoding: outputData, as: UTF8.self)
            let frameDetail = tag(name, seed, outputText, trace: trace)
            XCTAssertEqual(TerminalIncoming.parse(outputText), .output(output), frameDetail)
            XCTAssertEqual(TerminalIncoming.parse(#"{"type":"reset"}"#), .reset, detail)
            let example = Data(#"{"type":"output","data":"demo > ls\r\nfile\r\n"}"#.utf8)
            _ = TerminalIncoming.parse(String(decoding: changed(example, &random), as: UTF8.self))
            _ = TerminalIncoming.parse(randomText(&random))
        }
    }
}

final class FuzzTests: XCTestCase {
    private static let f1Cases = 5_000
    private static let f2Cases = 2_000
    private static let f3Cases = 312
    private static let f4Cases = 250
    private static let f5Cases = 2_000
    private static let f6Cases = 2_000
    private static let f7Cases = 37
    private static let f8Cases = 1
    private static let f9Cases = 10_000
    private static let f10Cases = 2_000
    private static let f11Cases = 2_000
    private static let f12Cases = 250
    private static let f13Cases = 2_500

    private static let time = "2026-11-28T09:41:02.123+09:00"
    private static let textAlphabet = Array("abc한글🧪🙂\"\\\n\t\u{0}\u{7F}\u{FEFF}".unicodeScalars)

    private func tag(_ name: String, _ seed: UInt64, _ input: @autoclosure () -> String,
                     trace: Bool = false) -> String {
        let tag = "\(name) seed=\(seed) input=\(input())"
        if trace { FuzzSettings.write(tag) }
        return tag
    }

    private func randomText(_ random: inout SeededGenerator, max: Int = 30) -> String {
        let count = Int.random(in: 0...max, using: &random)
        var text = String.UnicodeScalarView()
        for _ in 0..<count {
            if Bool.random(using: &random) {
                text.append(Self.textAlphabet.randomElement(using: &random)!)
            } else {
                let value = UInt32.random(in: 0...0x10FFFF, using: &random)
                if let scalar = UnicodeScalar(value) { text.append(scalar) }
            }
        }
        return String(text)
    }

    private func bytes(_ count: Int, _ random: inout SeededGenerator) -> Data {
        Data((0..<count).map { _ in UInt8(truncatingIfNeeded: random.next()) })
    }

    private func hex(_ data: Data) -> String {
        let alphabet = Array("0123456789abcdef".utf8)
        return String(decoding: data.prefix(256).flatMap {
            [alphabet[Int($0 >> 4)], alphabet[Int($0 & 0x0F)]]
        }, as: UTF8.self)
    }

    private func changed(_ data: Data, _ random: inout SeededGenerator) -> Data {
        guard !data.isEmpty else { return data }
        var result = data
        for _ in 0..<Int.random(in: 1...4, using: &random) {
            let index = Int.random(in: 0..<result.count, using: &random)
            result[index] = UInt8(truncatingIfNeeded: random.next())
        }
        return result
    }

    private func sortedEncoder() -> JSONEncoder {
        let encoder = SkalaJSON.encoder()
        encoder.outputFormatting = .sortedKeys
        return encoder
    }

    private enum Fixture: CaseIterable {
        case message, messages, response, login, schedules, integrations

        var type: any Codable.Type {
            switch self {
            case .message: return ChatMessage.self
            case .messages: return MessagesResponse.self
            case .response: return MessageResponse.self
            case .login: return LoginResponse.self
            case .schedules: return SchedulesResponse.self
            case .integrations: return IntegrationsResponse.self
            }
        }

        var fields: [String: Any] {
            switch self {
            case .message, .messages, .response:
                return ["id": 9, "role": "agent", "kind": "proactive", "source": NSNull(),
                        "reply_to": NSNull(), "text": "예시", "buttons": ["네", "아니요"],
                        "notify": "alert", "at": FuzzTests.time]
            case .login:
                return ["user_id": "u_1", "name": "Demo", "email": "demo@example.com",
                        "picture": NSNull(), "plan": "free", "profile": ["age": 24]]
            case .schedules:
                return ["schedule_id": "s_1", "title": "Alarm", "repeat": "daily",
                        "next_at": FuzzTests.time, "enabled": true, "created_at": FuzzTests.time]
            case .integrations:
                return ["connected": true, "email": "demo@example.com", "services": ["gmail", "calendar"]]
            }
        }

        var required: [String] {
            switch self {
            case .message, .messages, .response: return ["id", "role", "text", "at"]
            case .login: return ["user_id", "name"]
            case .schedules: return ["schedule_id", "title", "repeat", "enabled", "created_at"]
            case .integrations: return ["connected"]
            }
        }

        var optional: [String] {
            switch self {
            case .message, .messages, .response: return ["kind", "source", "reply_to", "buttons", "notify"]
            case .login: return ["email", "picture", "plan", "profile"]
            case .schedules: return ["next_at"]
            case .integrations: return ["email", "services"]
            }
        }

        func wrap(_ value: [String: Any]) -> [String: Any] {
            switch self {
            case .message: return value
            case .messages: return ["messages": [fields, value]]
            case .response: return ["message": value]
            case .login: return ["access_token": "synthetic", "expires_at": FuzzTests.time, "user": value]
            case .schedules: return ["schedules": [value]]
            case .integrations: return ["google": value]
            }
        }

        func unwrap(_ value: [String: Any]) -> [String: Any]? {
            switch self {
            case .message: return value
            case .messages: return (value["messages"] as? [[String: Any]])?.last
            case .response: return value["message"] as? [String: Any]
            case .login: return value["user"] as? [String: Any]
            case .schedules: return (value["schedules"] as? [[String: Any]])?.last
            case .integrations: return value["google"] as? [String: Any]
            }
        }
    }

    private func json(_ object: Any) throws -> Data {
        try JSONSerialization.data(withJSONObject: object, options: [.sortedKeys])
    }

    private func object(_ data: Data) throws -> [String: Any] {
        try XCTUnwrap(JSONSerialization.jsonObject(with: data) as? [String: Any])
    }

    private func normalized<Value: Codable>(_ type: Value.Type, _ data: Data) throws -> Data {
        try sortedEncoder().encode(SkalaJSON.decoder().decode(type, from: data))
    }

    func testFuzzF1ModelDecoding() throws {
        let name = "F1"
        try FuzzSettings.forEachCase(name: name, baseCount: Self.f1Cases) { seed, random, trace in
            let fixture = Fixture.allCases.randomElement(using: &random)!
            let original = try json(fixture.wrap(fixture.fields))
            let branch = Int.random(in: 0...2, using: &random)
            if branch < 2 {
                let input = branch == 0 ? bytes(Int.random(in: 0...512, using: &random), &random) : changed(original, &random)
                if trace { _ = tag(name, seed, hex(input), trace: true) }
                _ = try? normalized(fixture.type, input)
                return
            }
            var fields = fixture.fields
            var container = fixture.wrap(fields)
            let mutation = Int.random(in: 0...5, using: &random)
            switch mutation {
            case 0:
                let key = fixture.required.randomElement(using: &random)!
                fields.removeValue(forKey: key)
                let input = try json(fixture.wrap(fields))
                XCTAssertThrowsError(try normalized(fixture.type, input), tag(name, seed, hex(input), trace: trace))
            case 1:
                let key = fixture.optional.randomElement(using: &random)!
                fields[key] = Bool.random(using: &random) ? NSNull() : nil
                let input = try json(fixture.wrap(fields))
                let detail = tag(name, seed, hex(input), trace: trace)
                let decoded = try XCTUnwrap(
                    try? normalized(fixture.type, input), detail
                )
                let result = try fixture.unwrap(object(decoded))
                if key == "buttons" || key == "services" {
                    XCTAssertEqual(result?[key] as? [String], [], detail)
                } else {
                    XCTAssertNil(result?[key], detail)
                }
            case 2:
                let key = (fixture.optional + fixture.required).randomElement(using: &random)!
                fields[key] = key == "profile" || Bool.random(using: &random) ? [1, 2] as Any : ["wrong": true]
                let input = try json(fixture.wrap(fields))
                XCTAssertThrowsError(try normalized(fixture.type, input), tag(name, seed, hex(input), trace: trace))
            case 3:
                fields["attachments"] = [1, 2, 3]
                let input = try json(fixture.wrap(fields))
                XCTAssertEqual(try normalized(fixture.type, input), try normalized(fixture.type, original),
                               tag(name, seed, hex(input), trace: trace))
            case 4:
                let depth = Int.random(in: 1...1_000, using: &random)
                let nested = String(repeating: "[", count: depth) + "0" + String(repeating: "]", count: depth)
                let input = Data(("{" + "\"nested\":" + nested + "}").utf8)
                if trace { _ = tag(name, seed, hex(input), trace: true) }
                _ = try? normalized(fixture.type, input)
            default:
                let key = container.keys.sorted().randomElement(using: &random)!
                container[key] = 7.5
                let input = try json(container)
                if trace { _ = tag(name, seed, hex(input), trace: true) }
                _ = try? normalized(fixture.type, input)
            }
        }
    }

    private func roundTrip<Value: Codable>(_ value: Value, keys: Set<String>, detail: String) throws -> [String: Any] {
        let encoded = try sortedEncoder().encode(value)
        XCTAssertEqual(try normalized(Value.self, encoded), encoded, detail)
        let object = try object(encoded)
        XCTAssertEqual(Set(object.keys), keys, detail)
        return object
    }

    func testFuzzF2RoundTrip() throws {
        let name = "F2"
        try FuzzSettings.forEachCase(name: name, baseCount: Self.f2Cases) { seed, random, trace in
            let fixture = Fixture.allCases.randomElement(using: &random)!
            let fixtureData = try json(fixture.wrap(fixture.fields))
            let input = Bool.random(using: &random) ? changed(fixtureData, &random)
                : Bool.random(using: &random) ? bytes(Int.random(in: 0...512, using: &random), &random) : fixtureData
            if let encoded = try? normalized(fixture.type, input) {
                XCTAssertEqual(try normalized(fixture.type, encoded), encoded, tag(name, seed, hex(input)))
            }
            let text = randomText(&random)
            let optional = Bool.random(using: &random) ? text : nil
            let detail = tag(name, seed, text.debugDescription, trace: trace)
            switch Int.random(in: 0...5, using: &random) {
            case 0:
                let reply = optional.map { _ in Int.random(in: 0...1_000, using: &random) }
                _ = try roundTrip(SendMessageBody(text: text, clientId: text, replyTo: reply),
                                  keys: reply == nil ? ["text", "client_id"] : ["text", "client_id", "reply_to"],
                                  detail: detail)
            case 1:
                let patch = ProfilePatch(age: nil, phone: optional, occupation: text)
                let fields = try roundTrip(patch, keys: ["age", "phone", "occupation"], detail: detail)
                XCTAssertTrue(fields["age"] is NSNull, detail)
                XCTAssertEqual(fields["phone"] is NSNull, optional == nil, detail)
            case 2:
                _ = try roundTrip(SchedulePatch(enabled: Bool.random(using: &random)), keys: ["enabled"], detail: detail)
            case 3:
                let start = AOMStart(token: text, userId: text, userName: optional, deviceId: text,
                                     sessionId: text, startedAt: Self.time)
                var keys: Set<String> = ["type", "v", "token", "user_id", "device_id", "session_id", "started_at", "audio"]
                if optional != nil { keys.insert("user_name") }
                let fields = try roundTrip(start, keys: keys, detail: detail)
                let audio = try XCTUnwrap(fields["audio"] as? [String: Any], detail)
                XCTAssertEqual(Set(audio.keys), ["sample_rate", "encoding", "channels"], detail)
            case 4:
                let lat = Double.random(in: -90...90, using: &random)
                let lng = Double.random(in: -180...180, using: &random)
                let value = AOMLocation(at: Self.time, lat: lat, lng: lng,
                                        accuracyM: optional.map { _ in 3.4 }, speedMps: optional.map { _ in 2.1 })
                let required: Set<String> = ["type", "at", "lat", "lng"]
                _ = try roundTrip(value, keys: optional == nil ? required : required.union(["accuracy_m", "speed_mps"]),
                                  detail: detail)
            default:
                _ = try roundTrip(AOMStop(), keys: ["type"], detail: detail)
            }
        }
    }

    func testFuzzF3Time() {
        let name = "F3"
        FuzzSettings.forEachCase(name: name, baseCount: Self.f3Cases) { seed, random, trace in
            let millis = Int64.random(in: 946_684_800_000...4_133_980_799_999, using: &random)
            let date = Date(timeIntervalSince1970: Double(millis) / 1_000)
            let value = SkalaTime.format(date)
            let input = randomText(&random)
            let detail = tag(name, seed, "\(millis) \(value) \(input.debugDescription)", trace: trace)
            XCTAssertEqual(SkalaTime.parse(value).map { Int64(($0.timeIntervalSince1970 * 1_000).rounded()) },
                           millis, detail)
            XCTAssertNotNil(value.range(of: #"\.[0-9]{3}(Z|[+-][0-9]{2}:[0-9]{2})$"#,
                                        options: .regularExpression), detail)
            _ = SkalaTime.parse(input)
            _ = SkalaTime.parse(String(decoding: changed(Data(value.utf8), &random), as: UTF8.self))
        }
    }

    private func message(_ id: Int, role: String = "agent", buttons: [String] = [], replyTo: Int? = nil) -> ChatMessage {
        ChatMessage(id: id, role: role, replyTo: replyTo, text: "Message \(id)", buttons: buttons, at: Self.time)
    }

    func testFuzzF4Merge() {
        let name = "F4"
        FuzzSettings.forEachCase(name: name, baseCount: Self.f4Cases) { seed, random, trace in
            let batches = (0..<Int.random(in: 1...20, using: &random)).map { _ in
                (0..<Int.random(in: 0...30, using: &random)).map { _ in Int.random(in: 1...60, using: &random) }
            }
            let detail = tag(name, seed, String(describing: batches), trace: trace)
            var timeline = ChatTimeline()
            var expected: Set<Int> = []
            for batch in batches {
                let messages = batch.map { message($0) }
                let added = Set(batch).subtracting(expected).sorted()
                expected.formUnion(batch)
                XCTAssertEqual(timeline.merge(messages).map(\.id), added, detail)
                XCTAssertEqual(timeline.messages.map(\.id), expected.sorted(), detail)
                XCTAssertTrue(timeline.merge(messages).isEmpty, detail)
                XCTAssertEqual(timeline.maxID, expected.max() ?? 0, detail)
                XCTAssertEqual(timeline.minID, expected.min() ?? 0, detail)
                let max = timeline.maxID
                let bounds = [0, 1, max, max + 1, max + 2, 100,
                              Int.random(in: 0...100, using: &random), Int.random(in: 0...100, using: &random)]
                for id in bounds {
                    XCTAssertEqual(timeline.hasGap(before: id), !expected.isEmpty && id > max + 1, detail)
                }
            }
            var reordered = ChatTimeline()
            for batch in batches.shuffled(using: &random) { reordered.merge(batch.map { message($0) }) }
            XCTAssertEqual(reordered.messages.map(\.id), timeline.messages.map(\.id), detail)
        }
    }

    func testFuzzF5Buttons() {
        let name = "F5"
        FuzzSettings.forEachCase(name: name, baseCount: Self.f5Cases) { seed, random, trace in
            let messages = (0..<Int.random(in: 0...30, using: &random)).map { index in
                let role = Bool.random(using: &random) ? "agent" : "user"
                let options = (0..<Int.random(in: 0...3, using: &random)).map { "Option \($0)" }
                let reply = Bool.random(using: &random) ? nil : Int.random(in: 0...index + 2, using: &random)
                return message(index + 1, role: role, buttons: options, replyTo: reply)
            }
            let detail = tag(name, seed, String(describing: messages.map { "\($0.id):\($0.role):\($0.buttons):\($0.replyTo ?? 0)" }),
                             trace: trace)
            let lastAgent = messages.reversed().first { $0.role == "agent" }
            let expected = lastAgent.flatMap { agent in
                agent.buttons.isEmpty || messages.contains { $0.role == "user" && $0.replyTo == agent.id }
                    ? nil : agent.id
            }
            var timeline = ChatTimeline()
            timeline.merge(messages.shuffled(using: &random))
            XCTAssertEqual(timeline.openButtonsMessageID, expected, detail)
        }
    }

    func testFuzzF6Backoff() {
        var reference = SeededGenerator(seed: 42)
        XCTAssertEqual(reference.next(), 13_679_457_532_755_275_413)
        let name = "F6"
        FuzzSettings.forEachCase(name: name, baseCount: Self.f6Cases) { seed, random, trace in
            let actions = (0..<Int.random(in: 0...60, using: &random)).map { _ in
                Int.random(in: 0...9, using: &random) == 0
            }
            let detail = tag(name, seed, actions.map { $0 ? "reset" : "next" }.joined(separator: ","), trace: trace)
            let expected: [TimeInterval] = [1, 2, 4, 8, 16, 30]
            var iterator = Backoff()
            var index = 0
            for reset in actions {
                if reset {
                    iterator.reset()
                    index = 0
                } else {
                    XCTAssertEqual(iterator.next(), expected[min(index, expected.count - 1)], detail)
                    index += 1
                }
            }
        }
    }
}

private struct SpoolModel {
    struct Segment {
        let id: Int
        let start: Date
        var data = Data()
        var consumed = 0
        var closed = false

        var remaining: Int { data.count - consumed }
    }

    var segments: [Segment] = []
    var id = 1
    var backlog: Int { segments.reduce(0) { $0 + $1.remaining } }

    mutating func open(at date: Date) {
        end()
        segments.append(Segment(id: id, start: date))
        id += 1
    }

    mutating func end() {
        if let last = segments.indices.last { segments[last].closed = true }
    }

    mutating func append(_ data: Data) -> Bool {
        guard data.count > 0, data.count % 2 == 0, let last = segments.indices.last,
              !segments[last].closed else { return false }
        segments[last].data.append(data)
        return true
    }

    mutating func read(_ id: Int, consume: Bool) -> Data {
        guard let i = segments.firstIndex(where: { $0.id == id }) else { return Data() }
        let segment = segments[i]
        let count: Int
        if segment.remaining >= 3_200 {
            count = 3_200
        } else if !segment.closed {
            return Data()
        } else if segment.remaining < 640 {
            segments[i].consumed = segment.data.count
            return Data()
        } else {
            count = segment.remaining
        }
        if consume { segments[i].consumed += count }
        return segment.data.subdata(in: segment.consumed..<(segment.consumed + count))
    }

    mutating func finish(_ id: Int) {
        segments.removeAll { $0.id == id && $0.closed && $0.remaining == 0 }
    }

    mutating func trim(to cap: Int) {
        var remaining = backlog
        for i in segments.indices {
            while remaining > cap && segments[i].remaining > 0 {
                let dropped = min(3_200, segments[i].remaining)
                segments[i].consumed += dropped
                remaining -= dropped
            }
        }
    }

    var partCount: Int {
        segments.reduce(0) { total, segment in
            let starts = stride(from: 0, to: segment.data.count, by: 6_400)
            return total + starts.filter { start in
                let end = min(start + 6_400, segment.data.count)
                return end > segment.consumed || !segment.closed && end - start < 6_400
            }.count
        }
    }
}

private final class SpoolThreadResult: @unchecked Sendable {
    private let lock = NSLock()
    private var appendSucceeded = false
    private var output: Data?

    func recordAppend(_ succeeded: Bool) { lock.withLock { appendSucceeded = succeeded } }
    func recordOutput(_ value: Data) { lock.withLock { output = value } }

    func values() -> (Bool, Data?) { lock.withLock { (appendSucceeded, output) } }
}

extension FuzzTests {
    private func spoolDirectory(_ name: String, seed: UInt64) -> URL {
        let pid = ProcessInfo.processInfo.processIdentifier
        return FileManager.default.temporaryDirectory.appending(path: "SkalaCore-\(name)-\(seed)-\(pid)")
    }

    private func segmentID(_ model: SpoolModel, random: inout SeededGenerator) -> Int {
        let pick = Int.random(in: 0...9, using: &random)
        if pick == 9 { return Int.max }
        if pick >= 7, let other = model.segments.dropFirst().randomElement(using: &random) { return other.id }
        return model.segments.first?.id ?? Int.max
    }

    func testFuzzF7SpoolSequence() throws {
        let name = "F7"
        try FuzzSettings.forEachCase(name: name, baseCount: Self.f7Cases) { seed, random, trace in
            let directory = spoolDirectory(name, seed: seed)
            defer { try? FileManager.default.removeItem(at: directory) }
            var spool = AudioSpool(directory: directory, maxPartBytes: 6_400)
            spool.reset()
            var reference = SpoolModel()
            var steps: [(String, Data?)] = []
            func description() -> String {
                let inputs = steps.map { action, data in
                    data.map { "\(action) \(hex($0))" } ?? action
                }.joined(separator: ", ")
                return tag(name, seed, inputs)
            }
            for step in 0..<Int.random(in: 1...80, using: &random) {
                switch Int.random(in: 0...9, using: &random) {
                case 0:
                    let at = Date(timeIntervalSince1970: 1_790_000_000 + Double(step))
                    steps.append(("begin(\(step))", nil))
                    spool.beginSegment(startedAt: at)
                    reference.open(at: at)
                case 1, 2:
                    let input = bytes(Int.random(in: 0...10_000, using: &random), &random)
                    steps.append(("append(\(input.count))", input))
                    XCTAssertEqual(spool.append(input), reference.append(input), description())
                case 3:
                    steps.append(("end", nil))
                    spool.endSegment()
                    reference.end()
                case 4, 5:
                    let id = segmentID(reference, random: &random)
                    let consume = Bool.random(using: &random)
                    steps.append(("\(consume ? "read+advance" : "read")(\(id))", nil))
                    let output = spool.read(id, maxBytes: 3_200)
                    XCTAssertEqual(output, reference.read(id, consume: consume), description())
                    XCTAssertTrue(output.count.isMultiple(of: 2), description())
                    XCTAssertTrue(output.isEmpty || (640...3_200).contains(output.count), description())
                    if consume { spool.advance(id, bytes: output.count) }
                case 6:
                    let id = segmentID(reference, random: &random)
                    steps.append(("finish(\(id))", nil))
                    spool.finish(id)
                    reference.finish(id)
                case 7:
                    let cap = [0, 3_200, 6_400, 32_000, 115_200_000].randomElement(using: &random)!
                    steps.append(("trim(\(cap))", nil))
                    spool.trim(cap)
                    reference.trim(to: cap)
                    XCTAssertLessThanOrEqual(spool.backlogBytes, cap, description())
                case 8:
                    steps.append(("reset", nil))
                    spool.reset()
                    reference.segments.removeAll()
                default:
                    steps.append(("reopen", nil))
                    spool = AudioSpool(directory: directory, maxPartBytes: 6_400)
                    spool.reset()
                    reference = SpoolModel()
                }
                XCTAssertEqual(spool.backlogBytes, reference.backlog, description())
                XCTAssertEqual(spool.hasOpenSegment, reference.segments.last?.closed == false, description())
                let current = spool.current()
                if let head = reference.segments.first {
                    let sampleTime = head.start.addingTimeInterval(Double(head.consumed) / 32_000)
                    XCTAssertEqual(current?.id, head.id, description())
                    XCTAssertEqual(current?.remainingBytes, head.remaining, description())
                    XCTAssertEqual(current?.isClosed, head.closed, description())
                    if let current {
                        XCTAssertEqual(current.nextStartedAt.timeIntervalSince(sampleTime), 0, accuracy: 0.001, description())
                    }
                } else {
                    XCTAssertNil(current, description())
                }
                let parts = try FileManager.default.contentsOfDirectory(
                    at: directory, includingPropertiesForKeys: [.fileSizeKey]
                )
                XCTAssertEqual(parts.count, reference.partCount, description())
                for part in parts {
                    let size = try part.resourceValues(forKeys: [.fileSizeKey]).fileSize ?? -1
                    XCTAssertTrue((0...6_400).contains(size), description())
                }
            }
            if trace { FuzzSettings.write(description()) }
        }
    }

    func testFuzzF8SpoolThreads() {
        let name = "F8"
        FuzzSettings.forEachCase(name: name, baseCount: Self.f8Cases) { seed, random, trace in
            let directory = spoolDirectory(name, seed: seed)
            let spool = AudioSpool(directory: directory, maxPartBytes: 6_400)
            spool.reset()
            spool.beginSegment(startedAt: Date(timeIntervalSince1970: 1_790_000_000))
            let chunks = (0..<2_000).map { i -> Data in
                let count = 2 * Int.random(in: 1...4_000, using: &random)
                var chunk = Data(repeating: UInt8(truncatingIfNeeded: i), count: count)
                chunk[1] = UInt8(truncatingIfNeeded: i >> 8)
                return chunk
            }
            let lengths = chunks.map(\.count)
            let detail = tag(name, seed, String(describing: lengths), trace: trace)
            let group = DispatchGroup()
            let result = SpoolThreadResult()
            let deadline = Date().addingTimeInterval(59)

            group.enter()
            Thread {
                defer {
                    spool.endSegment()
                    group.leave()
                }
                for chunk in chunks {
                    if !spool.append(chunk) { return }
                }
                result.recordAppend(true)
            }.start()

            group.enter()
            Thread {
                defer { group.leave() }
                var collected = Data()
                while let head = spool.current(), Date() < deadline {
                    let frame = spool.read(head.id, maxBytes: 3_200)
                    if !frame.isEmpty {
                        collected.append(frame)
                        spool.advance(head.id, bytes: frame.count)
                    } else if head.isClosed {
                        spool.finish(head.id)
                    } else {
                        Thread.sleep(forTimeInterval: 0.0002)
                    }
                }
                result.recordOutput(collected)
            }.start()

            guard group.wait(timeout: .now() + 60) == .success else {
                XCTFail(detail)
                return
            }
            defer { try? FileManager.default.removeItem(at: directory) }
            let actual = result.values()
            var expected = Data()
            expected.reserveCapacity(lengths.reduce(0, +))
            for chunk in chunks { expected.append(chunk) }
            let tail = expected.count % 3_200
            if tail < 640 { expected.removeLast(tail) }
            XCTAssertTrue(actual.0, detail)
            XCTAssertEqual(actual.1, expected, detail)
            XCTAssertNil(spool.current(), detail)
        }
    }
}
