import XCTest
import SkalaCore

final class VaultRulesTests: XCTestCase {
    private func form(_ kind: VaultKind = .login) -> VaultForm {
        var form = VaultForm()
        form.kind = kind
        form.site = "https://example.com"
        form.label = "테스트"
        if kind == .login {
            form.username = "demo"
            form.password = "example"
        } else {
            form.cardNumber = "1234567890123456"
            form.cardExpiry = "12/28"
            form.cardCvc = "123"
        }
        return form
    }

    func testK35SiteAndHost() {
        var entry = form()
        for valid in ["https://portal.example.ac.kr", "  https://example.com:8443 "] {
            entry.site = valid
            let result = VaultRules.check(entry)
            XCTAssertNil(result.errors[.site])
            XCTAssertEqual(result.body?.site, valid.trimmingCharacters(in: .whitespaces))
        }
        for invalid in ["http://a.com", "https://", "https://a.com/", "https://a.com/path",
                        "https://a.com?x=1", "https://" + String(repeating: "a", count: 248)] {
            entry.site = invalid
            let result = VaultRules.check(entry)
            XCTAssertEqual(result.errors[.site], .site)
            XCTAssertNil(result.body)
        }
        XCTAssertEqual(VaultRules.host(of: "https://portal.example.ac.kr"), "portal.example.ac.kr")
        XCTAssertEqual(VaultRules.host(of: "portal"), "portal")
    }

    func testK36TextLengthsAndWhitespace() {
        var entry = form()
        entry.label = String(repeating: "가", count: 40)
        entry.username = String(repeating: "a", count: 256)
        entry.password = "  example  "
        XCTAssertEqual(VaultRules.check(entry).body?.values["password"], "  example  ")
        entry.label += "더"
        XCTAssertEqual(VaultRules.check(entry).errors[.label], .label)
        entry.label = "   "
        XCTAssertNil(VaultRules.check(entry).errors[.label])
        XCTAssertNil(VaultRules.check(entry).body)
        entry.username += "b"
        XCTAssertEqual(VaultRules.check(entry).errors[.username], .tooLong)
        var card = form(.card)
        card.cardHolder = String(repeating: "a", count: 257)
        XCTAssertEqual(VaultRules.check(card).errors[.cardHolder], .tooLong)
    }

    func testK37CardFields() {
        var card = form(.card)
        card.cardNumber = "1234 5678-9012 3456"
        XCTAssertEqual(VaultRules.check(card).body?.values["card_number"], "1234567890123456")
        for invalid in ["1234 56", String(repeating: "1", count: 20), "1234abcd5678"] {
            card.cardNumber = invalid
            XCTAssertEqual(VaultRules.check(card).errors[.cardNumber], .cardNumber)
        }

        card = form(.card)
        for valid in ["12/28", " 01/30 "] {
            card.cardExpiry = valid
            XCTAssertEqual(VaultRules.check(card).body?.values["card_expiry"],
                           valid.trimmingCharacters(in: .whitespaces))
        }
        for invalid in ["13/28", "1/28", "12/2028"] {
            card.cardExpiry = invalid
            XCTAssertEqual(VaultRules.check(card).errors[.cardExpiry], .cardExpiry)
        }

        card = form(.card)
        for valid in ["123", "1234"] {
            card.cardCvc = valid
            XCTAssertEqual(VaultRules.check(card).body?.values["card_cvc"], valid)
        }
        for invalid in ["12", "12a"] {
            card.cardCvc = invalid
            XCTAssertEqual(VaultRules.check(card).errors[.cardCvc], .cardCvc)
        }
    }

    func testK38OTPSeedNormalization() {
        XCTAssertEqual(VaultRules.otp("jbsw y3dp ehpk 3pxp"), .seed("JBSWY3DPEHPK3PXP"))
        XCTAssertEqual(VaultRules.otp("JBSWY3DP=="), .seed("JBSWY3DP=="))
        XCTAssertEqual(VaultRules.otp("JB=SW"), .invalid(.totpSeed))
        XCTAssertEqual(VaultRules.otp("JBSW1"), .invalid(.totpSeed))
        XCTAssertEqual(VaultRules.otp(""), .none)
        XCTAssertEqual(VaultRules.otp(String(repeating: "A", count: 257)), .invalid(.tooLong))
    }

    func testK39OTPAuthenticationURLs() {
        let uri = "otpauth://totp/Demo?secret=JBSWY3DPEHPK3PXP"
        XCTAssertEqual(VaultRules.otp(uri), .seed("JBSWY3DPEHPK3PXP"))
        XCTAssertEqual(VaultRules.otp(uri + "&algorithm=sha1&digits=6&period=30"), .seed("JBSWY3DPEHPK3PXP"))
        for options in ["&digits=8", "&period=60", "&algorithm=SHA256"] {
            XCTAssertEqual(VaultRules.otp(uri + options), .dropped)
        }
        XCTAssertEqual(VaultRules.otp("otpauth://totp/Demo"), .invalid(.otpauth))
        XCTAssertEqual(VaultRules.otp("otpauth://totp/Demo?secret=jbsw%20y3dp"), .seed("JBSWY3DP"))
        XCTAssertEqual(VaultRules.otp("otpauth://totp/Demo?secret=JBSW1"), .invalid(.otpauth))
        XCTAssertEqual(VaultRules.otp("otpauth://hotp/Demo?secret=JBSWY3DP"), .dropped)
        XCTAssertEqual(VaultRules.otp("OTPAUTH://totp/x?secret=JBSWY3DP"), .seed("JBSWY3DP"))
    }

    func testK40LoginBodyAndDroppedOTP() throws {
        var entry = form()
        let login = try XCTUnwrap(VaultRules.check(entry).body)
        XCTAssertEqual(login.kind, "login")
        XCTAssertEqual(Set(login.values.keys), ["username", "password"])
        entry.totp = "JBSWY3DP"
        XCTAssertEqual(VaultRules.check(entry).body?.values["totp_seed"], "JBSWY3DP")
        entry.totp = "otpauth://totp/Demo?secret=JBSWY3DP&digits=8"
        let dropped = VaultRules.check(entry)
        XCTAssertNotNil(dropped.body)
        XCTAssertNil(dropped.body?.values["totp_seed"])
        XCTAssertTrue(dropped.totpDropped)
        entry.paymentPassword = "123456"
        XCTAssertEqual(VaultRules.check(entry).body?.values["payment_password"], "123456")
        entry.paymentPassword = String(repeating: "1", count: VaultRules.maxValueLength + 1)
        XCTAssertEqual(VaultRules.check(entry).errors[.paymentPassword], .tooLong)
        entry.paymentPassword = ""
        entry.username = ""
        XCTAssertTrue(VaultRules.check(entry).errors.isEmpty)
        XCTAssertNil(VaultRules.check(entry).body)
    }

    func testK41CardBodyIgnoresInactiveFields() throws {
        var card = form(.card)
        let body = try XCTUnwrap(VaultRules.check(card).body)
        XCTAssertEqual(Set(body.values.keys), ["card_number", "card_expiry", "card_cvc"])
        card.cardHolder = "Demo Person"
        XCTAssertEqual(VaultRules.check(card).body?.values["card_holder"], "Demo Person")
        card.username = String(repeating: "a", count: 257)
        XCTAssertTrue(VaultRules.check(card).errors.isEmpty)
        XCTAssertNotNil(VaultRules.check(card).body)
        card.kind = .login
        XCTAssertEqual(VaultRules.check(card).errors, [.username: .tooLong])
        XCTAssertNil(VaultRules.check(card).body)
    }
}
