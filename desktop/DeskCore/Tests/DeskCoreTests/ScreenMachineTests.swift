import DeskCore
import XCTest

final class ScreenMachineTests: XCTestCase {
    func testC5ScreenEvents() {
        let cases: [(String, ScreenEvent)] = [
            (#"{"event":"connect"}"#, .connect),
            (#"{"event":"disconnect","clean":false}"#, .disconnect(clean: false)),
            (#"{"event":"disconnect","clean":true}"#, .disconnect(clean: true)),
            (#"{"event":"disconnect"}"#, .disconnect(clean: false)),
            (#"{"event":"disconnect","clean":1}"#, .disconnect(clean: false)),
            (#"{"event":"credentialsrequired"}"#, .credentialsRequired),
            (#"{"event":"securityfailure"}"#, .securityFailure),
            (#"{"event":"newEvent"}"#, .other),
            (#"{"unrelated":true}"#, .other),
            ("event:", .other),
            (#"{"event":"connect","extra":""# + String(repeating: "x", count: 5000) + #""}"#, .other)
        ]
        for (input, expected) in cases { XCTAssertEqual(ScreenEvent.parse(input), expected) }
    }

    func testC6ActivateOnce() {
        var machine = ScreenMachine()
        XCTAssertEqual(machine.activate(), [.load(1)])
        XCTAssertEqual(machine.state, .connecting)
        XCTAssertEqual(machine.activate(), [])
    }

    func testC7OnlyCurrentConnectIsAccepted() {
        XCTAssertEqual(connected().state, .connected)
        var machine = connecting()
        _ = machine.ticketReceived(1)
        XCTAssertEqual(machine.handle(.connect, attempt: 0), [])
        XCTAssertEqual(machine.state, .connecting)
    }

    func testC8BackoffAndReset() {
        var machine = connected()
        for (index, expected) in [1, 2, 4, 8, 16, 30, 30].enumerated() {
            let attempt = index + 1
            XCTAssertEqual(machine.handle(.disconnect(clean: false), attempt: attempt),
                           [.unload, .scheduleRetry(seconds: expected, attempt: attempt)])
            XCTAssertEqual(machine.retry(attempt), [.load(attempt + 1)])
        }
        _ = machine.ticketReceived(8)
        _ = machine.handle(.connect, attempt: 8)
        XCTAssertEqual(machine.handle(.disconnect(clean: true), attempt: 8), [.unload, .scheduleRetry(seconds: 1, attempt: 8)])
    }

    func testC9TimeoutStopsOnlyConnectionAttempt() {
        var machine = connecting()
        _ = machine.fail(.timeout, attempt: 1)
        XCTAssertEqual(machine.state, .waiting)
        XCTAssertEqual(machine.lastCause, .timeout)
        machine = connected()
        XCTAssertEqual(machine.fail(.timeout, attempt: 1), [])
        XCTAssertEqual(machine.state, .connected)
    }

    func testC10DeactivateInvalidatesOldAttempt() {
        var machine = connected()
        XCTAssertEqual(machine.deactivate(), [.unload])
        XCTAssertEqual(machine.state, .idle)
        XCTAssertEqual(machine.handle(.disconnect(clean: false), attempt: 1), [])
        XCTAssertEqual(machine.retry(1), [])
        XCTAssertEqual(machine.activate(), [.load(3)])
        XCTAssertEqual(machine.handle(.disconnect(clean: false), attempt: 3), [.unload, .scheduleRetry(seconds: 1, attempt: 3)])
    }

    func testC11WebViewFailures() {
        let failures: [(ScreenEvent, ScreenCause)] = [(.credentialsRequired, .credentials), (.securityFailure, .security)]
        for (event, cause) in failures {
            var machine = connecting()
            _ = machine.handle(event, attempt: 1)
            XCTAssertEqual(machine.state, .waiting)
            XCTAssertEqual(machine.lastCause, cause)
        }
        var machine = connecting()
        _ = machine.fail(.load, attempt: 1)
        XCTAssertEqual(machine.state, .waiting)
        XCTAssertEqual(machine.lastCause, .load)
    }

    func testC30TicketOpensOnceAndIsRequired() {
        var machine = connecting()
        XCTAssertEqual(machine.ticketReceived(1), [.open(1)])
        XCTAssertTrue(machine.hasTicket)
        XCTAssertEqual(machine.ticketReceived(1), [])
        machine = connecting()
        XCTAssertEqual(machine.handle(.connect, attempt: 1), [])
        XCTAssertEqual(machine.state, .connecting)
        machine = connecting()
        XCTAssertEqual(machine.ticketReceived(0), [])
        XCTAssertFalse(machine.hasTicket)
    }

    func testC31TicketFailureActions() {
        for reason in [ScreenCause.unauthorized, .notFound] {
            var machine = connecting()
            XCTAssertEqual(machine.ticketFailed(reason, attempt: 1), [.unload])
            XCTAssertEqual(machine.state, .stopped)
            XCTAssertEqual(machine.lastCause, reason)
        }
        var machine = connecting()
        XCTAssertEqual(machine.ticketFailed(.ticket, attempt: 1), [.unload, .scheduleRetry(seconds: 1, attempt: 1)])
        XCTAssertEqual(machine.state, .waiting)
        machine = connecting()
        _ = machine.ticketReceived(1)
        XCTAssertEqual(machine.ticketFailed(.notFound, attempt: 1), [])
        XCTAssertEqual(machine.state, .connecting)
    }

    func testStartingRetriesEveryTwoSecondsTenTimes() {
        var machine = connecting()
        for attempt in 1...10 {
            XCTAssertEqual(machine.ticketFailed(.starting, attempt: attempt), [.unload, .scheduleRetry(seconds: 2, attempt: attempt)])
            XCTAssertEqual(machine.lastCause, .starting)
            _ = machine.retry(attempt)
        }
        XCTAssertEqual(machine.ticketFailed(.starting, attempt: 11), [.unload, .scheduleRetry(seconds: 1, attempt: 11)])
        XCTAssertEqual(machine.lastCause, .ticket)
        machine = connecting()
        XCTAssertEqual(machine.ticketFailed(.full, attempt: 1), [.unload])
        XCTAssertEqual(machine.state, .stopped)
        XCTAssertEqual(machine.lastCause, .full)
    }

    func testC32StoppedRetryResetsDelay() {
        var machine = connecting()
        for (attempt, delay) in [(1, 1), (2, 2), (3, 4)] {
            XCTAssertEqual(machine.ticketFailed(.ticket, attempt: attempt), [.unload, .scheduleRetry(seconds: delay, attempt: attempt)])
            _ = machine.retry(attempt)
        }
        _ = machine.ticketFailed(.notFound, attempt: 4)
        XCTAssertEqual(machine.state, .stopped)
        XCTAssertEqual(machine.retry(3), [])
        XCTAssertEqual(machine.retry(4), [.load(5)])
        XCTAssertEqual(machine.state, .connecting)
        XCTAssertEqual(machine.ticketFailed(.ticket, attempt: 5), [.unload, .scheduleRetry(seconds: 1, attempt: 5)])
        machine = connecting()
        _ = machine.ticketFailed(.notFound, attempt: 1)
        XCTAssertEqual(machine.deactivate(), [.unload])
        XCTAssertEqual(machine.state, .idle)
    }

    private func connecting() -> ScreenMachine {
        var machine = ScreenMachine()
        _ = machine.activate()
        return machine
    }

    private func connected() -> ScreenMachine {
        var machine = connecting()
        _ = machine.ticketReceived(1)
        _ = machine.handle(.connect, attempt: 1)
        return machine
    }
}
