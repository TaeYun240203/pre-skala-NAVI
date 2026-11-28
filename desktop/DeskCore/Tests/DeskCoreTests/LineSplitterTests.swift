import DeskCore
import Foundation
import XCTest

final class LineSplitterTests: XCTestCase {
    func testC15WholeAndPartialChunks() {
        var splitter = LineSplitter()
        XCTAssertEqual(splitter.feed(data("one\ntwo\n")), [data("one"), data("two")])
        splitter = LineSplitter()
        XCTAssertEqual(splitter.feed(data("he")), [])
        XCTAssertEqual(splitter.feed(data("ll")), [])
        XCTAssertEqual(splitter.feed(data("o\n")), [data("hello")])
    }

    func testC16CRLFAndBlankLines() {
        var splitter = LineSplitter()
        XCTAssertEqual(splitter.feed(data("text\r\n\n\r\n")), [data("text")])
    }

    func testC17DiscardOversizedAndResume() {
        let input = data(String(repeating: "x", count: 17) + "\nok\n")
        var full = LineSplitter(maxLineBytes: 16)
        let expected = full.feed(input)
        XCTAssertEqual(expected, [data("ok")])
        XCTAssertEqual(full.droppedCount, 1)
        var partial = LineSplitter(maxLineBytes: 16)
        let output = input.flatMap { partial.feed(Data([$0])) }
        XCTAssertEqual(output, expected)
        XCTAssertEqual(partial.droppedCount, 1)
    }

    func testC18MaxLengthIsAllowed() {
        let full = data(String(repeating: "x", count: 16))
        var splitter = LineSplitter(maxLineBytes: 16)
        XCTAssertEqual(splitter.feed(full + Data([10])), [full])
        XCTAssertEqual(splitter.droppedCount, 0)
    }

    private func data(_ string: String) -> Data { Data(string.utf8) }
}
