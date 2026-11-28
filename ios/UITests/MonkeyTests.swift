import XCTest

@MainActor
final class MonkeyTests: XCTestCase {
    private static let monkeyDuration: Duration = .seconds(180)
    private static let monkeyName = "monkey"
    private static let skippedIdentifiers: Set<String> = [
        "vault.form.save", "vault.delete", "vault.delete.confirm", "vault.replace.confirm",
        "schedules.delete", "account.logout", "listen.openSettings",
    ]
    private static let avoidedTapIdentifier = "listen.mic"

    func testMonkey() throws {
        continueAfterFailure = false
        let environment = ProcessInfo.processInfo.environment
        let seed = environment["FUZZ_SEED"].flatMap(UInt64.init) ?? 1
        let token = try XCTUnwrap(environment["FAKE_BACKEND_TOKEN"], "Missing test backend token")
        var random = SeededGenerator(seed: seed)
        let app = XCUIApplication()
        app.launchArguments = ["-userId", "u_1", "-accessToken", token, "-name", Self.monkeyName]
        app.launch()
        let field = app.textFields["chat.field"]
        XCTAssertTrue(field.waitForExistence(timeout: 10), "Seed \(seed): chat field did not appear")

        let deadline = ContinuousClock.now + Self.monkeyDuration
        var step = 0
        while ContinuousClock.now < deadline {
            step += 1
            let roll = Int.random(in: 0..<100, using: &random)
            var action: String
            switch roll {
            case 0..<80:
                let snapshot = try app.snapshot()
                let nodes = descendants(snapshot)
                let frame = snapshot.frame
                let blocked = nodes.filter {
                    Self.skippedIdentifiers.contains($0.identifier) || $0.identifier == Self.avoidedTapIdentifier
                }.map(\.frame)
                if roll < 40 {
                    let keyboards = nodes.filter { $0.elementType == .keyboard }.map(\.frame)
                    let buttons = nodes.filter { node in
                        node.elementType == .button && node.isEnabled && valid(node.frame, within: frame)
                            && !Self.skippedIdentifiers.contains(node.identifier)
                            && !keyboards.contains { $0.contains(center(of: node.frame)) }
                    }
                    if let button = buttons.randomElement(using: &random) {
                        action = "button \(button.identifier)"
                        print("\(step) \(action)")
                        coordinate(center(of: button.frame), in: frame, app: app).tap()
                    } else {
                        action = randomTap(app, frame: frame, blocked: blocked, step: step, random: &random)
                    }
                } else if roll < 60 {
                    action = randomTap(app, frame: frame, blocked: blocked, step: step, random: &random)
                } else if let input = nodes.first(where: {
                    $0.elementType == .textField && $0.identifier == "chat.field" && valid($0.frame, within: frame)
                }) {
                    let drafts = ["", " \n  ", "🙂", #"quoted "text""#,
                                  String(repeating: "a", count: 2_000), String(repeating: "b", count: 2_001)]
                    let draft = drafts.randomElement(using: &random)!
                    action = "type \(draft.unicodeScalars.count) scalars"
                    print("\(step) \(action)")
                    coordinate(center(of: input.frame), in: frame, app: app).tap()
                    if app.keyboards.firstMatch.waitForExistence(timeout: 2), field.exists {
                        if !draft.isEmpty { field.typeText(draft) }
                    } else {
                        action = randomTap(app, frame: frame, blocked: blocked, step: step, random: &random)
                    }
                } else {
                    action = randomTap(app, frame: frame, blocked: blocked, step: step, random: &random)
                }
            case 80..<90:
                let up = Bool.random(using: &random)
                action = up ? "swipe up" : "swipe down"
                print("\(step) \(action)")
                if up { app.swipeUp() } else { app.swipeDown() }
            case 90..<95:
                action = "home and activate"
                print("\(step) \(action)")
                XCUIDevice.shared.press(.home)
                app.activate()
            default:
                action = "wait"
                print("\(step) \(action)")
                Thread.sleep(forTimeInterval: 1)
            }
            guard app.state == .runningForeground || app.wait(for: .runningForeground, timeout: 5) else {
                XCTFail("Seed \(seed), step \(step), \(action): app did not stay in the foreground")
                return
            }
        }
    }

    private func descendants(_ root: any XCUIElementSnapshot) -> [any XCUIElementSnapshot] {
        var pending = [root]
        var result: [any XCUIElementSnapshot] = []
        while let current = pending.popLast() {
            result.append(current)
            pending.append(contentsOf: current.children.reversed())
        }
        return result
    }

    private func randomTap(_ app: XCUIApplication, frame: CGRect, blocked: [CGRect],
                           step: Int, random: inout SeededGenerator) -> String {
        for _ in 0...3 {
            let point = CGPoint(x: Double.random(in: 0...1, using: &random),
                                y: Double.random(in: 0...1, using: &random))
            let absolute = CGPoint(x: frame.minX + point.x * frame.width,
                                   y: frame.minY + point.y * frame.height)
            if !blocked.contains(where: { $0.contains(absolute) }) {
                print("\(step) tap \(point.x),\(point.y)")
                app.coordinate(withNormalizedOffset: CGVector(dx: point.x, dy: point.y)).tap()
                return "tap \(point.x),\(point.y)"
            }
        }
        print("\(step) wait after blocked taps")
        Thread.sleep(forTimeInterval: 1)
        return "wait after blocked taps"
    }

    private func valid(_ candidate: CGRect, within frame: CGRect) -> Bool {
        !candidate.isNull && !candidate.isEmpty && !candidate.isInfinite && frame.contains(candidate)
    }

    private func center(of rect: CGRect) -> CGPoint {
        CGPoint(x: rect.midX, y: rect.midY)
    }

    private func coordinate(_ point: CGPoint, in frame: CGRect, app: XCUIApplication) -> XCUICoordinate {
        app.coordinate(withNormalizedOffset: .zero)
            .withOffset(CGVector(dx: point.x - frame.minX, dy: point.y - frame.minY))
    }
}
