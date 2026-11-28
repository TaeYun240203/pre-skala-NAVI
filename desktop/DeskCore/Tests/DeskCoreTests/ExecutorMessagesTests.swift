import DeskCore
import Foundation
import XCTest

final class ExecutorMessagesTests: XCTestCase {
    func testC12ParseDirection() {
        XCTAssertEqual(parse(#"{"type":"state","connected":true}"#), .state(connected: true))
        XCTAssertEqual(parse(#"{"type":"approve_request","id":"a1","kind":"shell","summary":"pwd"}"#),
                       .approveRequest(id: "a1", kind: "shell", summary: "pwd"))
        XCTAssertEqual(parse(#"{"type":"approve_reply","id":"a1","allow":false}"#), .other)
    }

    func testC13MalformedAndExtendedFrames() {
        let invalid = [
            #"{"type":"future"}"#, "{}", "type:", "[]",
            #"{"type":"state","connected":1}"#,
            #"{"type":"state","connected":"true"}"#,
            #"{"type":"approve_request","id":"","kind":"shell","summary":"pwd"}"#,
            #"{"type":"approve_request","id":"a1","kind":"shell"}"#,
            #"{"type":"approve_request","id":"a1","kind":0,"summary":"pwd"}"#
        ]
        for json in invalid { XCTAssertEqual(parse(json), .other, json) }
        XCTAssertEqual(ExecutorIncoming.parse(Data([0xFF, 0xFE])), .other)
        XCTAssertEqual(parse(#"{"type":"state","connected":false,"extra":42}"#), .state(connected: false))
    }

    func testC14SingleReplyLine() throws {
        for (id, allow) in [("a1", true), ("quote\"\nbreak", false)] {
            let bytes = ApproveReply(id: id, allow: allow).line()
            XCTAssertEqual(bytes.last, 10)
            XCTAssertFalse(bytes.dropLast().contains(10))
            let object = try XCTUnwrap(JSONSerialization.jsonObject(with: bytes) as? [String: Any])
            XCTAssertEqual(object["type"] as? String, "approve_reply")
            XCTAssertEqual(object["id"] as? String, id)
            XCTAssertEqual(object["allow"] as? Bool, allow)
        }
    }

    func testC28CancelAndUnfamiliarKinds() {
        XCTAssertEqual(parse(#"{"type":"approve_cancel","id":"a1"}"#), .approveCancel(id: "a1"))
        for input in [#"{"type":"approve_cancel","id":""}"#, #"{"type":"approve_cancel"}"#,
                      #"{"type":"approve_cancel","id":1}"#] {
            XCTAssertEqual(parse(input), .other)
        }
        for kind in ["", "computer"] {
            XCTAssertEqual(parse(#"{"type":"approve_request","id":"a1","kind":"\#(kind)","summary":"step"}"#),
                           .approveRequest(id: "a1", kind: kind, summary: "step"))
        }
    }

    private func parse(_ string: String) -> ExecutorIncoming { ExecutorIncoming.parse(Data(string.utf8)) }
}
