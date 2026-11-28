import DeskCore
import Foundation
import XCTest

final class FuzzTests: XCTestCase {
    private let environment = ProcessInfo.processInfo.environment
    private let hexDigits = Array("0123456789abcdef".utf8)

    func testSeededGeneratorReference() {
        var generator = SeededGenerator(seed: 42)
        XCTAssertEqual([generator.next(), generator.next(), generator.next()],
                       [13679457532755275413, 2949826092126892291, 5139283748462763858])
    }

    func testFuzzF1ChunkBoundaries() {
        cases(2_000) { generator, context in
            let count = generator.integer(0...4096)
            let bytes = Data((0..<count).map { _ -> UInt8 in
                switch generator.integer(0...15) {
                case 0, 1: 10
                case 2: 13
                default: UInt8(truncatingIfNeeded: generator.next())
                }
            })
            let stepCount = generator.integer(1...16)
            let boundaries = ([0, count] + (1..<stepCount).map { _ in generator.integer(0...count) }).sorted()
            let chunks = zip(boundaries, boundaries.dropFirst()).map { bytes[$0..<$1] }
            let input = diagnostic(context, hex(bytes) + " boundaries=\(boundaries)")
            for maximum in [64, 65_536] {
                var full = LineSplitter(maxLineBytes: maximum)
                var split = LineSplitter(maxLineBytes: maximum)
                let expected = full.feed(bytes)
                let actual = chunks.flatMap { split.feed($0) }
                XCTAssertEqual(actual, expected, input)
                XCTAssertEqual(split.droppedCount, full.droppedCount, input)
                XCTAssertTrue(actual.allSatisfy { !$0.isEmpty && $0.count <= maximum && !$0.contains(10) }, input)
            }
        }
    }

    func testFuzzF2ArbitraryExecutorData() {
        cases(10_000) { generator, context in
            let input: Data
            switch generator.integer(0...2) {
            case 0:
                input = Data((0..<generator.integer(0...1024)).map { _ in UInt8(truncatingIfNeeded: generator.next()) })
            case 1:
                let depth = generator.integer(0...1000)
                input = Data((String(repeating: "[", count: depth) + "0" + String(repeating: "]", count: depth)).utf8)
            default:
                input = Data((#"{"type":"approve_request","id":"a","kind":"shell","summary":""#
                    + String(repeating: "a", count: generator.integer(0...1024)) + #""}"#).utf8)
            }
            let info = diagnostic(context, hex(input))
            switch ExecutorIncoming.parse(input) {
            case .approveRequest(let id, _, let summary):
                XCTAssertTrue(!id.isEmpty && !summary.isEmpty, info)
            case .approveCancel(let id):
                XCTAssertFalse(id.isEmpty, info)
            case .state, .other:
                break
            }
        }
    }

    func testFuzzF3MutatedExecutorMessages() {
        let frames: [[String: Any]] = [
            ["type": "state", "connected": true],
            ["type": "approve_request", "id": "x1", "kind": "computer", "summary": "inspect"],
            ["type": "approve_cancel", "id": "x1"]
        ]
        cases(10_000) { generator, context in
            var object = generator.choose(frames)
            for _ in 0..<generator.integer(1...3) {
                let key = generator.choose(object.keys.sorted() + ["future"])
                switch generator.integer(0...4) {
                case 0: object.removeValue(forKey: key)
                case 1: object[key] = 1
                case 2: object[key] = ""
                case 3: object[key] = "unexpected-\(generator.next())"
                default: object[key] = [false]
                }
            }
            let data = try! JSONSerialization.data(withJSONObject: object, options: .sortedKeys)
            let expected: ExecutorIncoming
            let id = object["id"] as? String ?? ""
            switch object["type"] as? String {
            case "state" where object["connected"].map({ type(of: $0) == Bool.self }) == true:
                expected = .state(connected: object["connected"] as! Bool)
            case "approve_request" where !id.isEmpty:
                if let kind = object["kind"] as? String, let summary = object["summary"] as? String, !summary.isEmpty {
                    expected = .approveRequest(id: id, kind: kind, summary: summary)
                } else {
                    expected = .other
                }
            case "approve_cancel" where !id.isEmpty:
                expected = .approveCancel(id: id)
            default:
                expected = .other
            }
            XCTAssertEqual(ExecutorIncoming.parse(data), expected, diagnostic(context, String(decoding: data, as: UTF8.self)))
        }
    }

    func testFuzzF4ReplyJSONRoundTrip() {
        cases(5_000) { generator, context in
            let count = generator.integer(0...64)
            let id = (0..<count).map { _ in generator.choose(["a", "\"", "\\", "\n", "\r", "\u{1}", "🧪", "한"]) }.joined()
            let allow = generator.flag()
            let data = ApproveReply(id: id, allow: allow).line()
            let info = diagnostic(context, "id=\(String(reflecting: id)), allow=\(allow)")
            XCTAssertEqual(data.last, 10, info)
            XCTAssertFalse(data.dropLast().contains(10), info)
            let value = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any]
            XCTAssertEqual(value?["id"] as? String, id, info)
            XCTAssertEqual(value?["allow"] as? Bool, allow, info)
        }
    }

    func testFuzzF5ApprovalOperations() {
        let names = ["add", "answer", "markUndelivered", "cancel", "expireAll", "startRun"]
        cases(1_000) { generator, context in
            let operations = (0..<generator.integer(1...40)).map { _ in
                (generator.integer(0...5), generator.choose(["x1", "x2", "x3", "x4"]), generator.flag())
            }
            let info = diagnostic(context, operations.map { "\(names[$0.0])(\($0.1),\($0.2))" }.joined(separator: " "))
            var ledger = ApprovalLedger()
            var answered: [Int: Set<String>] = [:]
            for (operation, id, allow) in operations {
                let before = ledger.cards
                let current = before.first { $0.run == ledger.run && $0.id == id }
                switch operation {
                case 0:
                    XCTAssertEqual(ledger.add(id: id, kind: "shell", summary: "pwd", anchor: 1), current == nil, info)
                case 1:
                    let reply = ledger.answer(id: id, allow: allow)
                    XCTAssertEqual(reply != nil, current?.state == .pending, info)
                    if reply != nil { XCTAssertTrue(answered[ledger.run, default: []].insert(id).inserted, info) }
                case 2: ledger.markUndelivered(id: id)
                case 3: XCTAssertEqual(ledger.cancel(id: id), current?.state == .pending, info)
                case 4: ledger.expireAll()
                default: ledger.startRun()
                }
                for (previous, updated) in zip(before, ledger.cards) {
                    if previous.state == .expired || previous.run != ledger.run && operation != 5 {
                        XCTAssertEqual(previous, updated, info)
                    }
                }
                let currentIDs = ledger.cards.filter { $0.run == ledger.run }.map(\.id)
                XCTAssertEqual(Set(currentIDs).count, currentIDs.count, info)
                XCTAssertTrue(ledger.cards.allSatisfy { $0.state != .pending || $0.run == ledger.run }, info)
            }
        }
    }

    func testFuzzF6FeedOrdering() {
        cases(2_000) { generator, context in
            let messages = Set((0..<generator.integer(0...50)).map { _ in generator.integer(1...60) }).sorted()
            var ledger = ApprovalLedger()
            for seq in 0..<generator.integer(0...10) {
                _ = ledger.add(id: "x\(seq)", kind: "shell", summary: "pwd", anchor: generator.integer(0...70))
            }
            let cards = ledger.cards
            let info = diagnostic(context, "messages=\(messages), anchors=\(cards.map(\.anchor))")
            let feed = ApprovalLedger.feed(messages, cards)
            XCTAssertEqual(feed.compactMap { if case .message(let id) = $0 { id } else { nil } }, messages, info)
            XCTAssertEqual(Set(feed), Set(messages.map(FeedItem.message) + cards.map { .card($0.seq) }), info)
            XCTAssertEqual(feed.count, messages.count + cards.count, info)
            var seen: [Int] = []
            var lastForAnchor: [Int: Int] = [:]
            for item in feed {
                switch item {
                case .message(let id): seen.append(id)
                case .card(let seq):
                    guard cards.indices.contains(seq - 1) else { XCTFail(info); continue }
                    let anchor = cards[seq - 1].anchor
                    XCTAssertEqual(seen, messages.filter { $0 <= anchor }, info)
                    XCTAssertGreaterThan(seq, lastForAnchor[anchor] ?? 0, info)
                    lastForAnchor[anchor] = seq
                }
            }
        }
    }

    func testFuzzF7ScreenParser() {
        cases(10_000) { generator, context in
            let count = generator.integer(0...5000)
            let bytes = (0..<count).map { _ in UInt8(truncatingIfNeeded: generator.next()) }
            let text = String(decoding: bytes, as: UTF8.self)
            let info = diagnostic(context, hex(Data(bytes)))
            XCTAssertEqual(ScreenEvent.parse(text), .other, info)
            let suffix = String(repeating: "z", count: count)
            let valid = #"{"event":"connect","extra":"\#(suffix)"}"#
            XCTAssertEqual(ScreenEvent.parse(valid), valid.unicodeScalars.count <= 4096 ? .connect : .other, info)
        }
    }

    func testFuzzF7ScreenMachine() {
        let names = ["activate", "deactivate", "ticketReceived", "ticketFailed", "handle", "fail", "retry"]
        let events: [ScreenEvent] = [.connect, .disconnect(clean: false), .credentialsRequired, .securityFailure, .other]
        cases(1_000) { generator, context in
            var machine = ScreenMachine()
            var lastLoad = 0
            var opened: Set<Int> = []
            var operations: [String] = []
            for _ in 0..<generator.integer(1...40) {
                let operation = generator.integer(0...6)
                let attempt = generator.flag() ? machine.attempt : generator.integer(0...(machine.attempt + 2))
                let cause = generator.choose(ScreenCause.allCases)
                let event = generator.choose(events)
                operations.append("\(names[operation])(\(attempt),\(cause),\(event))")
                let before = machine
                let actions: [ScreenAction]
                switch operation {
                case 0: actions = machine.activate()
                case 1: actions = machine.deactivate()
                case 2: actions = machine.ticketReceived(attempt)
                case 3: actions = machine.ticketFailed(cause, attempt: attempt)
                case 4: actions = machine.handle(event, attempt: attempt)
                case 5: actions = machine.fail(cause, attempt: attempt)
                default: actions = machine.retry(attempt)
                }
                let info = "\(context) \(operations.joined(separator: " "))"
                if before.state == .idle && operation != 0 { XCTAssertTrue(actions.isEmpty, info) }
                if before.state == .stopped && operation != 1 && !(operation == 6 && attempt == before.attempt) {
                    XCTAssertTrue(actions.isEmpty, info)
                }
                if before.state != .connected && machine.state == .connected {
                    XCTAssertTrue(before.state == .connecting && before.hasTicket && operation == 4
                                  && event == .connect && attempt == before.attempt, info)
                }
                for action in actions {
                    switch action {
                    case .load(let step):
                        XCTAssertGreaterThan(step, lastLoad, info)
                        lastLoad = step
                    case .open(let step):
                        XCTAssertEqual(step, lastLoad, info)
                        XCTAssertTrue(opened.insert(step).inserted, info)
                    case .scheduleRetry(let delay, _):
                        XCTAssertTrue((1...30).contains(delay) && before.state != .stopped, info)
                    case .unload: break
                    }
                }
            }
            _ = diagnostic(context, operations.joined(separator: " "))
        }
    }

    private func cases(_ count: Int, name: String = #function, run: (inout SeededGenerator, String) -> Void) {
        let base = environment["FUZZ_SEED"].flatMap(UInt64.init) ?? 1
        let scale = max(1, environment["FUZZ_SCALE"].flatMap(Int.init) ?? 1)
        let one = environment["FUZZ_ONE"].flatMap(UInt64.init)
        var seeds = SeededGenerator(seed: base)
        let (scaled, overflow) = count.multipliedReportingOverflow(by: scale)
        for index in 0..<(one == nil ? (overflow ? count : scaled) : 1) {
            let seed = one ?? seeds.next()
            let context = "\(name) case=\(index + 1) seed=\(seed)"
            if environment["FUZZ_TRACE"] == "1" { trace(context) }
            var generator = SeededGenerator(seed: seed)
            run(&generator, context)
        }
    }

    private func diagnostic(_ context: String, _ input: String) -> String {
        let detail = "\(context) input=\(input)"
        if environment["FUZZ_ONE"] != nil { trace(detail) }
        return detail
    }

    private func trace(_ line: String) { try? FileHandle.standardError.write(contentsOf: Data("\(line)\n".utf8)) }

    private func hex(_ data: Data) -> String {
        var bytes: [UInt8] = []
        bytes.reserveCapacity(min(256, data.count) * 2)
        for byte in data.prefix(256) {
            bytes.append(hexDigits[Int(byte >> 4)])
            bytes.append(hexDigits[Int(byte & 15)])
        }
        return String(decoding: bytes, as: UTF8.self)
    }
}
