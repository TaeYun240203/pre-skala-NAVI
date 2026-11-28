import XCTest
@testable import SkalaCore

final class SignupProfileFieldTests: XCTestCase {
    func testEachStepAdvancesIndependently() {
        XCTAssertEqual(SignupProfileField.allCases, [.nationality, .name, .age, .phone, .occupation])
        XCTAssertEqual(SignupProfileField.allCases.compactMap(\.next), [.name, .age, .phone, .occupation])
        XCTAssertNil(SignupProfileField.occupation.next)
    }

    func testAgeValidationAndStableMessageID() {
        XCTAssertNil(SignupProfileField.age.normalized("131"))
        XCTAssertNil(SignupProfileField.age.normalized("3\n1"))
        let age = SignupProfileField.age.normalized(" 031 ")
        XCTAssertEqual(age, "31")
        XCTAssertEqual(
            SignupProfileField.age.message(for: age ?? "").clientId,
            SignupProfileField.age.message(for: "31").clientId
        )
    }
}
