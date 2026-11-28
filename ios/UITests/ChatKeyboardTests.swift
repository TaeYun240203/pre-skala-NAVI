import XCTest

@MainActor
final class ChatKeyboardTests: XCTestCase {
    func testChatBackgroundTapHidesKeyboard() {
        let app = XCUIApplication()
        app.launchArguments = ["-state", "chat-messages"]
        app.launch()
        let field = app.textFields["chat.field"]
        XCTAssertTrue(field.waitForExistence(timeout: 5))
        field.tap()
        XCTAssertTrue(app.keyboards.firstMatch.waitForExistence(timeout: 5), "keyboard after field tap")
        app.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.3)).tap()
        XCTAssertTrue(app.keyboards.firstMatch.waitForNonExistence(timeout: 5), "keyboard hidden by background tap")
    }
}
