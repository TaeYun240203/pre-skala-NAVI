import XCTest
import SkalaCore

final class MessagesCodingTests: XCTestCase {
    private let time = "2026-11-28T12:41:05.480+09:00"

    private func decode<T: Decodable>(_ type: T.Type, _ json: String) throws -> T {
        try SkalaJSON.decoder().decode(type, from: Data(json.utf8))
    }

    private func encode<T: Encodable>(_ value: T) throws -> [String: Any] {
        let data = try SkalaJSON.encoder().encode(value)
        return try XCTUnwrap(JSONSerialization.jsonObject(with: data) as? [String: Any])
    }

    func testK13ChatMessageRequiredAndOptionalKeys() throws {
        let agent = try decode(ChatMessage.self, """
        {"id":129,"role":"agent","kind":"proactive","source":null,"reply_to":null,"text":"알림을 끌까요?","buttons":["네","아니요"],"notify":"alert","at":"\(time)"}
        """)
        XCTAssertEqual(agent, ChatMessage(id: 129, role: "agent", kind: "proactive", text: "알림을 끌까요?",
                                          buttons: ["네", "아니요"], notify: "alert", at: time))
        let user = try decode(ChatMessage.self, """
        {"id":128,"role":"user","kind":null,"source":"typed","reply_to":null,"text":"알림을 알려줘","buttons":[],"notify":null,"at":"\(time)"}
        """)
        let sparse = try decode(ChatMessage.self, """
        {"id":128,"role":"user","source":"typed","text":"알림을 알려줘","at":"\(time)","attachments":[1,2]}
        """)
        XCTAssertEqual(user, sparse)
        XCTAssertEqual(sparse, ChatMessage(id: 128, role: "user", source: "typed", text: "알림을 알려줘", at: time))
        XCTAssertThrowsError(try decode(MessagesResponse.self, #"{"messages":[{"id":1,"text":1}]}"#))
    }

    func testK14AOMStartUsesWireNames() throws {
        for name in ["사용자", nil] as [String?] {
            let start = AOMStart(token: "", userId: "u_1", userName: name, deviceId: "iphone-demo",
                                 sessionId: "test-session", startedAt: time)
            let json = try encode(start)
            XCTAssertEqual(json["type"] as? String, "start")
            XCTAssertEqual(json["v"] as? Int, 1)
            XCTAssertEqual(json["user_id"] as? String, "u_1")
            XCTAssertEqual(json["user_name"] as? String, name)
            if name == nil { XCTAssertNil(json["user_name"]) }
            XCTAssertEqual(json["device_id"] as? String, "iphone-demo")
            XCTAssertEqual(json["session_id"] as? String, "test-session")
            XCTAssertEqual(json["started_at"] as? String, time)
            let audio = try XCTUnwrap(json["audio"] as? [String: Any])
            XCTAssertEqual(audio["encoding"] as? String, "pcm_s16le")
            XCTAssertEqual(audio["sample_rate"] as? Int, 16_000)
            XCTAssertEqual(audio["channels"] as? Int, 1)
        }
    }

    func testK15UnknownAndInvalidSocketFrames() {
        for frame in [#"{"type":"transcript","text":"회의 일정"}"#, #"{"last_id":1}"#, "not JSON"] {
            XCTAssertEqual(AOMIncoming.parse(frame), .other)
            XCTAssertEqual(ChatSocketIncoming.parse(frame), .other)
        }
    }

    func testK24ChatReadyAndMessage() {
        XCTAssertEqual(ChatSocketIncoming.parse(#"{"type":"ready","last_id":131}"#), .ready(lastId: 131))
        let incoming = ChatSocketIncoming.parse("""
        {"type":"message","message":{"id":132,"role":"agent","kind":"reply","text":"알림을 껐어요.","buttons":[],"notify":"alert","at":"\(time)"}}
        """)
        XCTAssertEqual(incoming, .message(ChatMessage(id: 132, role: "agent", kind: "reply",
                                                     text: "알림을 껐어요.", notify: "alert", at: time)))
    }

    func testK25AOMReadyErrorAndState() {
        XCTAssertEqual(AOMIncoming.parse(#"{"type":"ready","session_id":"test-session"}"#), .ready)
        XCTAssertEqual(AOMIncoming.parse(#"{"type":"error","code":"unauthorized","message":"토큰 오류"}"#),
                       .error(code: "unauthorized", message: "토큰 오류"))
        XCTAssertEqual(AOMIncoming.parse(#"{"type":"state","summary":"이동 중"}"#), .state(summary: "이동 중"))
        XCTAssertEqual(AOMIncoming.parse(#"{"type":"error","code":42}"#), .error(code: "", message: ""))
    }

    func testK26SendOmitsReplyAndProfileWritesNulls() throws {
        let typed = try encode(SendMessageBody(text: "안녕하세요", clientId: "test"))
        let reply = try encode(SendMessageBody(text: "네", clientId: "test", replyTo: 129))
        let patch = try encode(ProfilePatch(age: 25, phone: nil, occupation: nil))
        XCTAssertEqual(Set(typed.keys), ["text", "client_id"])
        XCTAssertEqual(reply["reply_to"] as? Int, 129)
        XCTAssertEqual(Set(patch.keys), ["age", "phone", "occupation"])
        XCTAssertEqual(patch["age"] as? Int, 25)
        XCTAssertTrue(patch["phone"] is NSNull)
        XCTAssertTrue(patch["occupation"] is NSNull)
    }

    func testK27LocationOptionalKeys() throws {
        let full = try encode(AOMLocation(at: time, lat: 37.4, lng: 127.1, accuracyM: 12.5, speedMps: 0))
        let sparse = try encode(AOMLocation(at: time, lat: 37.4, lng: 127.1, accuracyM: nil, speedMps: nil))
        XCTAssertEqual(full["accuracy_m"] as? Double, 12.5)
        XCTAssertEqual(full["speed_mps"] as? Double, 0)
        XCTAssertEqual(Set(sparse.keys), ["type", "at", "lat", "lng"])
    }

    func testK28LoginIntegrationsAndSchedules() throws {
        let login = try decode(LoginResponse.self, """
        {"access_token":"demo","expires_at":"\(time)","user":{"user_id":"u_1","name":"시연 사용자","email":"demo@example.com","picture":null,"plan":"free","profile":{"age":null,"phone":null,"occupation":"디자이너"}}}
        """)
        XCTAssertEqual(login.accessToken, "demo")
        XCTAssertNil(login.isNewUser)
        XCTAssertEqual(login.expiresAt, time)
        XCTAssertEqual(login.user.userId, "u_1")
        XCTAssertEqual(login.user.name, "시연 사용자")
        let profile = try XCTUnwrap(login.user.profile)
        XCTAssertNil(profile.age)
        XCTAssertNil(profile.phone)
        XCTAssertEqual(profile.occupation, "디자이너")

        let integrations = try decode(IntegrationsResponse.self,
            #"{"google":{"connected":true,"email":"demo@example.com","services":["calendar","gmail"]}}"#)
        XCTAssertTrue(integrations.google.connected)
        XCTAssertEqual(integrations.google.services, ["calendar", "gmail"])

        let schedules = try decode(SchedulesResponse.self, """
        {"schedules":[
          {"schedule_id":"s_12","title":"기상 알림","repeat":"once","next_at":"\(time)","enabled":true,"created_at":"\(time)"},
          {"schedule_id":"s_7","title":"뉴스","repeat":"daily","next_at":null,"enabled":false,"created_at":"\(time)"}
        ]}
        """).schedules
        XCTAssertEqual(schedules.map(\.scheduleId), ["s_12", "s_7"])
        XCTAssertEqual(schedules[1].repeat, "daily")
        XCTAssertFalse(schedules[1].enabled)
        XCTAssertNil(schedules[1].nextAt)
    }

    func testNewAccountSignal() throws {
        for isNewUser in [true, false] {
            let login = try decode(LoginResponse.self, """
            {"access_token":"demo","expires_at":"\(time)","is_new_user":\(isNewUser),"user":{"user_id":"u_1","name":"민지"}}
            """)
            XCTAssertEqual(login.isNewUser, isNewUser)
        }
    }

    func testSignupProfileOrderValidationAndTriggerMessages() throws {
        let fields = SignupProfileField.allCases
        XCTAssertEqual(fields, [.nationality, .name, .age, .phone, .occupation])
        XCTAssertEqual(fields.compactMap(\.next), Array(fields.dropFirst()))
        let inputs = [" 대한민국 ", "김 나비", "027", "+82 10-0000-0000", "교사"]
        let definitions = [
            "유저는 대한민국 국적입니다.", "유저의 이름은 김 나비입니다.", "유저의 나이는 만 27세입니다.",
            "유저의 전화번호는 +82 10-0000-0000입니다.", "유저의 직업은 교사입니다."
        ]
        var clientIds = Set<String>()
        for (index, field) in fields.enumerated() {
            let normalized = try XCTUnwrap(field.normalized(inputs[index]))
            let answer = field.message(for: normalized)
            XCTAssertEqual(answer.text, definitions[index])
            XCTAssertLessThanOrEqual(answer.clientId.count, 64)
            XCTAssertTrue(clientIds.insert(answer.clientId).inserted)
            XCTAssertEqual(field.message(for: normalized).clientId, answer.clientId)
            XCTAssertNil(field.normalized(" \n "))
            XCTAssertNil(field.normalized("가\n나"))
        }
        XCTAssertNil(SignupProfileField.age.normalized("131"))
        XCTAssertNil(SignupProfileField.age.normalized("+1"))
        XCTAssertNil(SignupProfileField.nationality.normalized(String(repeating: "가", count: 81)))
    }

    func testSlackIntegrationAndCallback() throws {
        let integrations = try decode(IntegrationsResponse.self, """
        {"google":{"connected":false,"services":[],"email":null},
         "slack":{"connected":true,"status":"disconnect_pending","team_id":"T1","team_name":"팀","slack_user_id":"U1"}}
        """)
        let slack = try XCTUnwrap(integrations.slack)
        XCTAssertTrue(slack.connected)
        XCTAssertEqual(slack.status, "disconnect_pending")
        XCTAssertEqual(slack.teamName, "팀")

        let authorization = try decode(SlackAuthorization.self,
            #"{"authorization_url":"https://slack.com/oauth/v2/authorize?state=x"}"#)
        XCTAssertEqual(authorization.authorizationUrl, "https://slack.com/oauth/v2/authorize?state=x")

        let consent = SlackCallback.parse(URL(string: "mrskala://slack/callback?code=c1&state=s1")!)
        XCTAssertEqual(consent, .consent(SlackConsentBody(code: "c1", state: "s1")))
        XCTAssertEqual(SlackCallback.parse(URL(string: "mrskala://slack/callback?error=access_denied&state=s1")!), .denied)
        XCTAssertEqual(SlackCallback.parse(URL(string: "mrskala://slack/callback?code=c1")!), .invalid)
        XCTAssertEqual(SlackCallback.parse(URL(string: "mrskala://other/callback?code=c1&state=s1")!), .invalid)
        let body = String(decoding: try SkalaJSON.encoder().encode(SlackConsentBody(code: "c1", state: "s1")), as: UTF8.self)
        XCTAssertTrue(body.contains(#""code":"c1""#) && body.contains(#""state":"s1""#))
    }

    func testK42VaultAndTicketModels() throws {
        let cardJSON = """
        {"id":"v_7","site":"https://shop.example.com","kind":"card","label":"예시 상점","fields":["card_number","card_expiry","card_cvc"],"hint":"1234","updated_at":"\(time)"}
        """
        let loginJSON = #"{"id":"v_8","site":"https://example.com","kind":"login","label":"예시 포털","hint":null}"#
        let noHintJSON = #"{"id":"v_9","site":"https://example.com","kind":"card","label":"예시 카드"}"#
        let card = try decode(VaultItem.self, cardJSON)
        let login = try decode(VaultItem.self, loginJSON)
        let noHint = try decode(VaultItem.self, noHintJSON)
        let items = try decode(VaultItemsResponse.self, "{\"items\":[\(cardJSON),\(loginJSON)]}").items
        XCTAssertEqual(items, [card, login])
        XCTAssertEqual(card.id, "v_7")
        XCTAssertEqual(card.fields.count, 3)
        XCTAssertEqual(card.updatedAt, time)
        XCTAssertNil(login.hint)
        XCTAssertEqual(VaultRules.masked(card), "•••• 1234")
        XCTAssertEqual(VaultRules.masked(login), "••••••")
        XCTAssertEqual(VaultRules.masked(noHint), "••••")
        XCTAssertThrowsError(try decode(VaultItemsResponse.self, #"{"items":[{"id":"v_1"}]}"#))

        let body = VaultPutBody(site: "https://example.com", kind: "card", label: "Test",
                                values: ["card_number": "number", "totp_seed": "seed"])
        let encoded = try encode(body)
        XCTAssertEqual(encoded["values"] as? [String: String], body.values)
        let ticket = try decode(TicketResponse.self, "{\"ticket\":\"t_3f9a2c\",\"expires_at\":\"\(time)\"}")
        XCTAssertEqual(ticket.ticket, "t_3f9a2c")
        XCTAssertEqual(ticket.expiresAt, time)
        XCTAssertEqual(try encode(TicketRequest(for: "screen"))["for"] as? String, "screen")
    }
}
