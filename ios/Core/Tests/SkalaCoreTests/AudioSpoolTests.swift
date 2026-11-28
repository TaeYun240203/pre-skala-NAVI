import XCTest
import SkalaCore

final class AudioSpoolTests: XCTestCase {
    private let start = Date(timeIntervalSince1970: 1_790_000_000)

    private func makeSpool(part: Int = 6_400) -> (AudioSpool, URL) {
        let directory = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        let spool = AudioSpool(directory: directory, maxPartBytes: part)
        spool.reset()
        addTeardownBlock { try FileManager.default.removeItem(at: directory) }
        return (spool, directory)
    }

    private func write(_ count: Int, into spool: AudioSpool) {
        spool.beginSegment(startedAt: start)
        XCTAssertTrue(spool.append(Data(repeating: 7, count: count)))
    }

    private func take(_ spool: AudioSpool, id: Int) -> Data {
        let data = spool.read(id, maxBytes: 3_200)
        spool.advance(id, bytes: data.count)
        return data
    }

    private func openTail(_ spool: AudioSpool) throws -> Int {
        write(10_000, into: spool)
        let id = try XCTUnwrap(spool.current()?.id)
        for _ in 0..<3 {
            XCTAssertEqual(take(spool, id: id).count, 3_200)
        }
        return id
    }

    func testK08OpenTailWaits() throws {
        let (spool, _) = makeSpool()
        let id = try openTail(spool)
        XCTAssertTrue(take(spool, id: id).isEmpty)
        XCTAssertEqual(spool.current()?.remainingBytes, 400)
    }

    func testK09ClosedTailIsDropped() throws {
        let (spool, directory) = makeSpool()
        let id = try openTail(spool)
        spool.endSegment()
        XCTAssertTrue(spool.read(id, maxBytes: 3_200).isEmpty)
        XCTAssertEqual(spool.current()?.remainingBytes, 0)
        XCTAssertEqual(spool.current()?.isClosed, true)
        spool.finish(id)
        XCTAssertNil(spool.current())
        XCTAssertTrue(try FileManager.default.contentsOfDirectory(atPath: directory.path).isEmpty)
    }

    func testK10SentSamplesAdvanceStartTime() throws {
        let (spool, _) = makeSpool()
        write(9_600, into: spool)
        spool.advance(try XCTUnwrap(spool.current()?.id), bytes: 6_400)
        let time = try XCTUnwrap(spool.current()?.nextStartedAt)
        XCTAssertEqual(time.timeIntervalSince(start), 0.2, accuracy: 0.001)
    }

    func testK11FinishedOldSegmentUnblocksNextSegment() throws {
        let (spool, _) = makeSpool()
        write(6_400, into: spool)
        let first = try XCTUnwrap(spool.current()?.id)
        spool.endSegment()
        write(6_400, into: spool)
        spool.endSegment()

        XCTAssertEqual(take(spool, id: first).count, 3_200)
        XCTAssertEqual(take(spool, id: first).count, 3_200)
        XCTAssertEqual(spool.current()?.id, first)
        spool.finish(first)
        XCTAssertEqual(spool.current()?.id, first + 1)
    }

    func testK12TrimUsesFrameBoundaries() throws {
        let (spool, _) = makeSpool()
        write(100_000, into: spool)
        spool.trim(32_000)
        let discarded = 100_000 - spool.backlogBytes
        XCTAssertLessThanOrEqual(spool.backlogBytes, 32_000)
        XCTAssertEqual(discarded % 3_200, 0)
        let time = try XCTUnwrap(spool.current()?.nextStartedAt)
        XCTAssertEqual(time.timeIntervalSince(start), Double(discarded) / 32_000, accuracy: 0.001)
    }

    func testK17MinimumClosedFrame() throws {
        for count in [640, 638] {
            let (spool, _) = makeSpool()
            write(count, into: spool)
            spool.endSegment()
            let id = try XCTUnwrap(spool.current()?.id)
            let frame = spool.read(id, maxBytes: 3_200)
            XCTAssertEqual(frame.count, count == 640 ? 640 : 0)
            XCTAssertEqual(spool.current()?.remainingBytes, frame.count)
        }
    }

    func testK18ClosedFinalFrameSizes() throws {
        for (total, expected) in [(3_198, [3_198]), (3_840, [3_200, 640])] {
            let (spool, _) = makeSpool()
            write(total, into: spool)
            spool.endSegment()
            let id = try XCTUnwrap(spool.current()?.id)
            XCTAssertEqual(expected.map { _ in take(spool, id: id).count }, expected)
            XCTAssertTrue(take(spool, id: id).isEmpty)
        }
    }

    func testK19ClosingFullySentSegmentRemovesParts() throws {
        let (spool, directory) = makeSpool()
        write(6_400, into: spool)
        let id = try XCTUnwrap(spool.current()?.id)
        XCTAssertEqual(take(spool, id: id).count, 3_200)
        XCTAssertEqual(take(spool, id: id).count, 3_200)
        spool.endSegment()
        XCTAssertEqual(spool.current()?.remainingBytes, 0)
        XCTAssertEqual(spool.current()?.isClosed, true)
        XCTAssertTrue(spool.read(id, maxBytes: 3_200).isEmpty)
        XCTAssertTrue(try FileManager.default.contentsOfDirectory(atPath: directory.path).isEmpty)
        spool.finish(id)
        XCTAssertNil(spool.current())
    }

    func testK20FinishRequiresClosedAndDrained() throws {
        let (spool, _) = makeSpool()
        write(3_200, into: spool)
        let open = try XCTUnwrap(spool.current())
        spool.finish(open.id)
        XCTAssertEqual(spool.current(), open)
        spool.endSegment()
        let closed = try XCTUnwrap(spool.current())
        spool.finish(closed.id)
        XCTAssertEqual(spool.current(), closed)
    }

    func testK21PartsAreSplitAndRemovedInOrder() throws {
        let (spool, directory) = makeSpool()
        let data = Data((0..<16_000).map { UInt8(truncatingIfNeeded: $0 / 97) })
        spool.beginSegment(startedAt: start)
        XCTAssertTrue(spool.append(data))
        let id = try XCTUnwrap(spool.current()?.id)
        XCTAssertEqual(try FileManager.default.contentsOfDirectory(atPath: directory.path).count, 3)
        _ = take(spool, id: id)
        _ = take(spool, id: id)
        XCTAssertEqual(try FileManager.default.contentsOfDirectory(atPath: directory.path).count, 2)
        XCTAssertEqual(spool.read(id, maxBytes: 3_200), Data(data[6_400..<9_600]))
    }

    func testK22OpeningNewSegmentClosesOldOne() throws {
        let (spool, _) = makeSpool()
        XCTAssertFalse(spool.append(Data(repeating: 0, count: 3_200)))
        XCTAssertEqual(spool.backlogBytes, 0)
        write(6_400, into: spool)
        let first = try XCTUnwrap(spool.current()?.id)
        spool.beginSegment(startedAt: start)
        XCTAssertEqual(spool.current()?.id, first)
        XCTAssertEqual(spool.current()?.isClosed, true)
        _ = take(spool, id: first)
        _ = take(spool, id: first)
        spool.finish(first)
        XCTAssertEqual(spool.current()?.id, first + 1)
        XCTAssertEqual(spool.current()?.isClosed, false)
    }

    func testK29TrimDropsOldestClosedSegmentFirst() throws {
        let (spool, directory) = makeSpool()
        write(6_400, into: spool)
        let first = try XCTUnwrap(spool.current()?.id)
        spool.endSegment()
        write(6_400, into: spool)
        spool.trim(6_400)
        XCTAssertEqual(spool.current()?.id, first)
        XCTAssertEqual(spool.current()?.remainingBytes, 0)
        XCTAssertEqual(try FileManager.default.contentsOfDirectory(atPath: directory.path),
                       ["seg-\(first + 1)-part-0.pcm"])
        spool.finish(first)
        XCTAssertEqual(spool.current()?.id, first + 1)
        XCTAssertEqual(spool.current()?.isClosed, false)
    }
}
