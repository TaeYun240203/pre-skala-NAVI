import CoreFoundation
import Foundation

func jsonBoolean(_ value: Any?) -> Bool? {
    guard let number = value as? NSNumber, CFGetTypeID(number) == CFBooleanGetTypeID() else { return nil }
    return number.boolValue
}

public enum ScreenEvent: Equatable {
    case connect, disconnect(clean: Bool), credentialsRequired, securityFailure, other

    public static func parse(_ text: String) -> Self {
        guard text.unicodeScalars.prefix(4097).count <= 4096,
              let object = try? JSONSerialization.jsonObject(with: Data(text.utf8)) as? [String: Any],
              let event = object["event"] as? String else { return .other }
        switch event {
        case "connect": return .connect
        case "disconnect": return .disconnect(clean: jsonBoolean(object["clean"]) ?? false)
        case "credentialsrequired": return .credentialsRequired
        case "securityfailure": return .securityFailure
        default: return .other
        }
    }
}

public enum ScreenCause: String, CaseIterable {
    case disconnect, timeout, credentials, security, load, ticket, unauthorized, notFound, starting, full
}

public enum ScreenState {
    case idle, connecting, connected, waiting, stopped
}

public enum ScreenAction: Equatable {
    case load(Int), open(Int), unload, scheduleRetry(seconds: Int, attempt: Int)
}

public struct ScreenMachine {
    private static let delays = [1, 2, 4, 8, 16, 30]
    public static let startingDelay = 2
    public static let startingLimit = 10
    private var delayIndex = 0
    public private(set) var startingRetries = 0
    public private(set) var state: ScreenState = .idle
    public private(set) var attempt = 0
    public private(set) var lastCause: ScreenCause?
    public private(set) var hasTicket = false

    public init() {}

    public mutating func activate() -> [ScreenAction] {
        guard state == .idle else { return [] }
        return begin()
    }

    public mutating func deactivate() -> [ScreenAction] {
        guard state != .idle else { return [] }
        state = .idle
        attempt += 1
        delayIndex = 0
        startingRetries = 0
        lastCause = nil
        hasTicket = false
        return [.unload]
    }

    public mutating func ticketReceived(_ attempt: Int) -> [ScreenAction] {
        guard attempt == self.attempt, state == .connecting, !hasTicket else { return [] }
        hasTicket = true
        return [.open(attempt)]
    }

    public mutating func ticketFailed(_ cause: ScreenCause, attempt: Int) -> [ScreenAction] {
        guard attempt == self.attempt, state == .connecting, !hasTicket else { return [] }
        switch cause {
        case .unauthorized, .notFound, .full:
            lastCause = cause
            state = .stopped
            return [.unload]
        case .ticket:
            return wait(cause)
        case .starting:
            guard startingRetries < Self.startingLimit else { return wait(.ticket) }
            startingRetries += 1
            state = .waiting
            lastCause = cause
            return [.unload, .scheduleRetry(seconds: Self.startingDelay, attempt: attempt)]
        default:
            return []
        }
    }

    public mutating func handle(_ event: ScreenEvent, attempt: Int) -> [ScreenAction] {
        guard attempt == self.attempt, state == .connecting || state == .connected else { return [] }
        switch event {
        case .connect:
            if state == .connecting, hasTicket {
                state = .connected
                delayIndex = 0
                startingRetries = 0
            }
            return []
        case .disconnect: return wait(.disconnect)
        case .credentialsRequired: return wait(.credentials)
        case .securityFailure: return wait(.security)
        case .other: return []
        }
    }

    public mutating func fail(_ cause: ScreenCause, attempt: Int) -> [ScreenAction] {
        guard attempt == self.attempt else { return [] }
        switch cause {
        case .timeout where state == .connecting: return wait(cause)
        case .load, .disconnect:
            return state == .connecting || state == .connected ? wait(cause) : []
        default: return []
        }
    }

    public mutating func retry(_ attempt: Int) -> [ScreenAction] {
        guard attempt == self.attempt, state == .waiting || state == .stopped else { return [] }
        if state == .stopped {
            delayIndex = 0
            startingRetries = 0
        }
        return begin()
    }

    private mutating func begin() -> [ScreenAction] {
        attempt += 1
        hasTicket = false
        lastCause = nil
        state = .connecting
        return [.load(attempt)]
    }

    private mutating func wait(_ cause: ScreenCause) -> [ScreenAction] {
        state = .waiting
        lastCause = cause
        let delay = Self.delays[delayIndex]
        delayIndex = min(delayIndex + 1, Self.delays.count - 1)
        return [.unload, .scheduleRetry(seconds: delay, attempt: attempt)]
    }
}
