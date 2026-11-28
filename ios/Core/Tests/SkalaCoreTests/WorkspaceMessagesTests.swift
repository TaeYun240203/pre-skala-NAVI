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
