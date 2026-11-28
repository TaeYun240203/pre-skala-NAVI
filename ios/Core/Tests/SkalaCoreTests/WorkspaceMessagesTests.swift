import XCTest
import SkalaCore

final class WorkspaceMessagesTests: XCTestCase {
    func testK43TicketStatusAndCharacterRules() throws {
        let valid = Data(#"{"ticket":"t_3f9a2c","expires_at":"2026-11-28T12:41:33.900+09:00"}"#.utf8)
        XCTAssertEqual(TicketOutcome.from(status: 200, body: valid), .ticket("t_3f9a2c"))
        XCTAssertEqual(TicketOutcome.from(status: 200, body: Data("wrong".utf8)), .retry)
        for invalid in ["", "a b", "a.b", "a~b", String(repeating: "a", count: 129)] {
            let body = try JSONSerialization.data(withJSONObject: ["ticket": invalid])
            XCTAssertEqual(TicketOutcome.from(status: 200, body: body), .retry)
        }
        XCTAssertEqual(TicketOutcome.from(status: 401, body: Data()), .stop(.unauthorized))
        XCTAssertEqual(TicketOutcome.from(status: 404, body: Data()), .stop(.notFound))
        for code in [400, 422, 500, 503] {
            XCTAssertEqual(TicketOutcome.from(status: code, body: valid), .retry)
        }
    }

    func testWorkspaceBusyAnswers() {
        func body(_ detail: String) -> Data { Data(#"{"detail":"\#(detail)"}"#.utf8) }
        XCTAssertEqual(TicketOutcome.from(status: 503, body: body("workspace_starting")), .starting)
        XCTAssertEqual(TicketOutcome.from(status: 503, body: body("workspace_full")), .stop(.full))
        XCTAssertEqual(TicketOutcome.from(status: 503, body: body("workspace_unavailable")), .retry)
        XCTAssertEqual(TicketOutcome.from(status: 503, detail: "workspace_starting"), .starting)
        XCTAssertEqual(TicketOutcome.from(status: 503, detail: "HTTP 503"), .retry)
        XCTAssertEqual(TicketOutcome.from(status: 404, detail: "workspace_starting"), .stop(.notFound))
        XCTAssertEqual(SeatOutcome.from(status: 200, body: Data(#"{"status":"created"}"#.utf8)), .created)
        XCTAssertEqual(SeatOutcome.from(status: 200, body: Data(#"{"status":"replaced"}"#.utf8)), .replaced)
        XCTAssertEqual(SeatOutcome.from(status: 200, body: Data(#"{"status":"connected"}"#.utf8)), .replaced)
        XCTAssertEqual(SeatOutcome.from(status: 200, body: Data(#"{"status":"bogus"}"#.utf8)), .failed(200))
        XCTAssertEqual(SeatOutcome.from(status: 503, detail: "workspace_full"), .full)
        XCTAssertEqual(SeatOutcome.from(status: 503, detail: "workspace_unavailable"), .unavailable)
        XCTAssertEqual(SeatOutcome.from(status: 401, detail: "x"), .unauthorized)
        var retries = StartingRetries()
        XCTAssertEqual((0..<11).map { _ in retries.next() }, Array(repeating: 2, count: 10) + [nil])
    }

    func testTerminalInputFrames() throws {
        XCTAssertEqual(TerminalIncoming.parse(#"{"type":"ready","input":true}"#), .ready(input: true))
        XCTAssertEqual(TerminalIncoming.parse(#"{"type":"ready","input":false}"#), .ready(input: false))
        XCTAssertEqual(TerminalIncoming.parse(#"{"type":"ready"}"#), .other)
        for input in ["한글 명령\r", "\r", "\u{03}", String(repeating: "x", count: TerminalInput.maximumBytes)] {
            let frame = try XCTUnwrap(TerminalInput.frame(input))
            let json = try JSONDecoder().decode([String: String].self, from: Data(frame.utf8))
            XCTAssertEqual(json, ["type": "input", "data": input])
        }
        XCTAssertNil(TerminalInput.frame(""))
        XCTAssertNil(TerminalInput.frame(String(repeating: "가", count: TerminalInput.maximumBytes / 3 + 1)))
    }

    func testK44TerminalFrames() {
        let output = #"{"type":"output","data":"demo > ls\r\nDocuments  Downloads\r\n"}"#
        XCTAssertEqual(TerminalIncoming.parse(output), .output("demo > ls\r\nDocuments  Downloads\r\n"))
        XCTAssertEqual(TerminalIncoming.parse(#"{"type":"reset"}"#), .reset)
        for frame in [#"{"type":"output"}"#, #"{"type":"output","data":7}"#, #"{"type":3}"#,
                      #"{"type":"new"}"#, "not JSON"] {
            XCTAssertEqual(TerminalIncoming.parse(frame), .other)
        }
        XCTAssertEqual(TerminalIncoming.parse(#"{"type":"output","data":"ok","other":[1,2]}"#), .output("ok"))
    }
}
