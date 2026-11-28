import SkalaCore
import XCTest

final class LiveCardRulesTests: XCTestCase {
    func testHeadlineUsesRecordingBeforeLocation() {
        typealias Mode = LiveCardRules.Mode
        XCTAssertEqual(Mode(recording: true, locationEnabled: true).headline, "함께 듣고 있어요")
        XCTAssertEqual(Mode(recording: true, locationEnabled: false).headline, "함께 듣고 있어요")
        XCTAssertEqual(Mode(recording: false, locationEnabled: true).headline, "지금 곁에 있어요")
        XCTAssertEqual(Mode(recording: false, locationEnabled: false).headline, "함께하고 싶어요")
    }

    private func pcm(_ samples: [Int16]) -> Data {
        Data(samples.flatMap { sample -> [UInt8] in
            let bits = UInt16(bitPattern: sample)
            return [UInt8(truncatingIfNeeded: bits), UInt8(bits >> 8)]
        })
    }

    func testK31PeakFromLittleEndianSamples() {
        XCTAssertEqual(LiveCardRules.peak(of: pcm([0, 100, -300, 50])), 300)
        XCTAssertEqual(LiveCardRules.peak(of: pcm([.min])), 32_767)
        XCTAssertEqual(LiveCardRules.peak(of: Data()), 0)
        XCTAssertEqual(LiveCardRules.peak(of: pcm([5, -7]) + Data([255])), 7)
    }

    func testK32BinsAndThresholds() {
        let peaks = [0, 0, 129, 0, 130, 0, 259, 260, 519, 0, 1_036, 0,
                     2_068, 0, 4_125, 0, 8_231, 0, 16_422, 0, 16_423, 0, 40_000, -5]
        XCTAssertEqual(LiveCardRules.bars(from: peaks), [0, 0, 1, 2, 3, 4, 5, 6, 7, 7, 8, 8])
    }

    func testK33PaddingAndEmptyInput() {
        XCTAssertEqual(LiveCardRules.bars(from: [130, 260, 519, 1_036, 2_068]),
                       Array(repeating: 0, count: 7) + [1, 2, 3, 4, 5])
        XCTAssertEqual(LiveCardRules.bars(from: []), Array(repeating: 0, count: 12))
        XCTAssertEqual(LiveCardRules.bars(from: Array(repeating: 32_767, count: 13)),
                       Array(repeating: 8, count: 12))
    }

    func testK34SituationLengthAndNewlines() {
        XCTAssertEqual(LiveCardRules.situation(nil), "")
        XCTAssertEqual(LiveCardRules.situation(""), "")
        XCTAssertEqual(LiveCardRules.situation(" \t상황\n한 줄  "), "상황 한 줄")
        let forty = String(repeating: "가", count: 40)
        XCTAssertEqual(LiveCardRules.situation(forty), forty)
        XCTAssertEqual(LiveCardRules.situation(forty + "끝"), String(forty.prefix(39)) + "…")
        let emoji = "🧑‍🔬" + forty
        XCTAssertEqual(LiveCardRules.situation(emoji), String(emoji.prefix(39)) + "…")
    }
}
