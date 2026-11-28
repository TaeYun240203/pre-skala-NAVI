import XCTest
import SkalaCore

final class TerminalBufferTests: XCTestCase {
    private let newlineCases: [(String, [String])] = [
        ("a\r\nb\r\n", ["a", "b", ""]),
        ("abcdef\rXY", ["XYcdef"]),
        ("line1\nline2", ["line1", "line2"]),
    ]

    private let editCases: [(String, [String])] = [
        ("abc\u{8}d", ["abd"]),
        ("ab\u{8}\u{8}\u{8}c", ["c"]),
        ("abc\u{8}\u{8}X", ["aX"]),
        ("a\tb", ["a       b"]),
        ("12345678\tx", ["12345678        x"]),
    ]

    private let escapeCases: [(String, [String])] = [
        ("\u{1B}[1;32mdemo\u{1B}[0m ~ > ls", ["demo ~ > ls"]),
        ("\u{1B}]0;title\u{7}hi", ["hi"]),
        ("\u{1B}]0;t\u{1B}\\hi", ["hi"]),
        ("\u{1B}(Bx", ["x"]),
        ("\u{0}a\u{7}b\u{7F}c\u{85}d", ["abcd"]),
        ("\u{1B}[12\nz", ["", "z"]),
    ]

    private func check(_ cases: [(String, [String])]) {
        for (input, expected) in cases {
            var log = TerminalBuffer()
            log.append(input)
            XCTAssertEqual(log.lines, expected)
            XCTAssertEqual(log.text, expected.joined(separator: "\n"))
        }
    }

    func testK45LineEndingsAndCarriageReturn() {
        check(newlineCases)
    }

    func testK46BackspaceAndTabs() {
        check(editCases)
    }

    func testK47EscapeSequencesAndControlCharacters() {
        check(escapeCases)
    }

    func testK48FramesMaySplitAnySequence() {
        let inputs = (newlineCases + editCases + escapeCases).map(\.0) + ["\u{1B}[31mred\r\nok"]
        for input in inputs {
            var whole = TerminalBuffer()
            whole.append(input)
            let scalars = input.unicodeScalars
            var split = TerminalBuffer()
            for scalar in scalars { split.append(String(scalar)) }
            XCTAssertEqual(split.lines, whole.lines)
            for index in scalars.indices {
                split.reset()
                split.append(String(scalars[..<index]))
                split.append(String(scalars[index...]))
                XCTAssertEqual(split.lines, whole.lines)
            }
        }
    }

    func testK49LineCapAndReset() {
        var log = TerminalBuffer()
        log.append(String(repeating: "x\n", count: 2_100))
        XCTAssertEqual(log.lines, Array(repeating: "x", count: 1_999) + [""])
        log.reset()
        XCTAssertEqual(log.lines, [""])
        log.append("\u{1B}[3")
        log.reset()
        log.append("1m")
        XCTAssertEqual(log.lines, ["1m"])
    }

    func testK50UnterminatedOSCStopsAtCap() {
        var log = TerminalBuffer()
        log.append("\u{1B}]" + String(repeating: "x", count: 5_000) + "y")
        XCTAssertEqual(log.lines, [String(repeating: "x", count: 904) + "y"])
    }
}
