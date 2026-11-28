import Foundation
import SkalaCore

@MainActor
enum ShotState: String {
    case login
    case loginError = "login-error"
    case chatFirstrun = "chat-firstrun"
    case chatEmpty = "chat-empty"
    case chatMessages = "chat-messages"
    case chatReplies = "chat-replies"
    case chatSending = "chat-sending"
    case chatError = "chat-error"
    case drawer
    case listenMicOff = "listen-mic-off"
    case listenGpsOff = "listen-gps-off"
    case listenBothOff = "listen-both-off"
    case listenNomic = "listen-nomic"
    case listenNoloc = "listen-noloc"
    case listenRejected = "listen-rejected"
    case listenInterrupted = "listen-interrupted"
    case listenNone = "listen-none"
    case panelWorkspaceNotconfigured = "panel-workspace-notconfigured"
    case panelWorkspaceConnecting = "panel-workspace-connecting"
    case panelWorkspaceConnected = "panel-workspace-connected"
    case panelWorkspaceWaiting = "panel-workspace-waiting"
    case panelWorkspaceStopped = "panel-workspace-stopped"
    case panelWorkspaceCollapsed = "panel-workspace-collapsed"
    case panelTerminalNotconfigured = "panel-terminal-notconfigured"
    case panelTerminalConnected = "panel-terminal-connected"
    case panelTerminalScrolled = "panel-terminal-scrolled"
    case panelLocation = "panel-location"
    case panelLocationRoute = "panel-location-route"
    case settings
    case settingsProactive = "settings-proactive"
    case profile
    case profileFailed = "profile-failed"
    case vaultNotconfigured = "vault-notconfigured"
    case vaultLoading = "vault-loading"
    case vaultEmpty = "vault-empty"
    case vaultFailed = "vault-failed"
    case vaultList = "vault-list"
    case vaultDeleteConfirm = "vault-delete-confirm"
    case vaultAddLogin = "vault-add-login"
    case vaultAddCard = "vault-add-card"
    case vaultAddSaving = "vault-add-saving"
    case vaultAddFailed = "vault-add-failed"
    case vaultAddReplace = "vault-add-replace"
    case integrations
    case integrationsConnected = "integrations-connected"
    case schedules
    case schedulesEmpty = "schedules-empty"
    case schedulesLoading = "schedules-loading"
    case schedulesFailed = "schedules-failed"
    case account
    case liveIsland = "live-island"

    static let current: ShotState? = {
        let arguments = ProcessInfo.processInfo.arguments
        guard let index = arguments.firstIndex(of: "-state"), index + 1 < arguments.count else { return nil }
        return ShotState(rawValue: arguments[index + 1])
    }()

    var showsChat: Bool { self != .login && self != .loginError }

    var sidebarPath: [SidebarPage] {
        switch self {
        case .settings: return [.settings]
        case .settingsProactive: return [.settings, .proactive]
        case .profile, .profileFailed: return [.profile]
        case .vaultNotconfigured, .vaultLoading, .vaultEmpty, .vaultFailed, .vaultList, .vaultDeleteConfirm,
             .vaultAddLogin, .vaultAddCard, .vaultAddSaving, .vaultAddFailed, .vaultAddReplace:
            return [.profile, .vault]
        case .integrations, .integrationsConnected: return [.integrations]
        case .schedules, .schedulesEmpty, .schedulesLoading, .schedulesFailed: return [.schedules]
        case .account: return [.account]
        default: return []
        }
    }

    var showsVaultForm: Bool {
        switch self {
        case .vaultAddLogin, .vaultAddCard, .vaultAddSaving, .vaultAddFailed, .vaultAddReplace: return true
        default: return false
        }
    }

    var panel: ChatPanel? {
        switch self {
        case .panelWorkspaceNotconfigured, .panelWorkspaceConnecting, .panelWorkspaceConnected,
             .panelWorkspaceWaiting, .panelWorkspaceStopped, .panelWorkspaceCollapsed:
            return .monitor
        case .panelTerminalNotconfigured, .panelTerminalConnected, .panelTerminalScrolled:
            return .terminal
        case .panelLocation, .panelLocationRoute:
            return .location
        default:
            return nil
        }
    }

    var panelCollapsed: Bool { self == .panelWorkspaceCollapsed }

    var panelState: PanelState? {
        switch self {
        case .panelWorkspaceNotconfigured, .panelTerminalNotconfigured: return .notConfigured
        case .panelWorkspaceConnecting: return .connecting
        case .panelWorkspaceConnected, .panelWorkspaceCollapsed, .panelTerminalConnected, .panelTerminalScrolled:
            return .connected
        case .panelWorkspaceWaiting: return .waiting
        case .panelWorkspaceStopped: return .stopped
        default: return nil
        }
    }

    var terminalText: String? {
        switch self {
        case .panelTerminalConnected: return ShotFixture.terminalText(lines: 3)
        case .panelTerminalScrolled: return ShotFixture.terminalText(lines: 80)
        default: return nil
        }
    }

    static func apply(to model: AppModel) {
        guard let shot = current, shot.showsChat else { return }
        shot.showListening(on: model.listening)
        let store = model.chatStore
        switch shot {
        case .chatEmpty, .chatFirstrun:
            break
        case .chatReplies:
            store.timeline.merge(ShotFixture.messages + [ShotFixture.question])
        case .chatSending:
            store.timeline.merge(ShotFixture.messages)
            store.isSending = true
        case .chatError:
            store.timeline.merge(ShotFixture.messages)
            store.pendingSend = PendingSend(text: "내일 일정 알려 줘", clientId: "shot", replyTo: nil)
        default:
            store.timeline.merge(ShotFixture.messages)
        }
        store.hasOlder = false
    }

    private func showListening(on listening: ListeningController) {
        var state = ListeningState.listening
        var isRecording = true
        var rejection: String?
        var micWanted = true
        var locationWanted = true
        var micPermission = PermissionState.granted
        var locationPermission = PermissionState.granted
        switch self {
        case .listenMicOff:
            state = .paused
            isRecording = false
            micWanted = false
        case .listenGpsOff:
            locationWanted = false
        case .listenBothOff:
            state = .paused
            isRecording = false
            micWanted = false
            locationWanted = false
        case .listenNomic:
            state = .paused
            isRecording = false
            micPermission = .denied
        case .listenNoloc:
            locationPermission = .denied
        case .listenRejected:
            state = .rejected
            isRecording = false
            rejection = "token이 맞지 않는다"
        case .listenInterrupted:
            isRecording = false
        case .listenNone:
            state = .off
            isRecording = false
            micWanted = false
            locationWanted = false
        default:
            break
        }
        listening.showForShot(state: state, summary: "강의를 듣는 중", isRecording: isRecording,
                              rejection: rejection, micWanted: micWanted, locationWanted: locationWanted,
                              micPermission: micPermission, locationPermission: locationPermission)
    }
}

@MainActor
enum ShotFixture {
    private static func decode<Value: Decodable>(_ type: Value.Type, _ json: String) -> Value {
        try! SkalaJSON.decoder().decode(type, from: Data(json.utf8))
    }

    static var user: User {
        decode(User.self, """
        {"user_id":"u_1","name":"민지","email":"minji@example.com","picture":null,"plan":"free",
         "profile":{"age":24,"phone":"010-1234-5678","income":null}}
        """)
    }

    static var integrations: IntegrationsResponse {
        decode(IntegrationsResponse.self, """
        {"google":{"connected":true,"email":"minji@example.com","services":["calendar","gmail"]},
         "slack":{"connected":true,"status":"connected","team_id":"T1","team_name":"우리 팀","slack_user_id":"U1"}}
        """)
    }

    static var schedules: SchedulesResponse {
        decode(SchedulesResponse.self, """
        {"schedules":[
          {"schedule_id":"s_12","title":"모닝콜","repeat":"once","next_at":"2026-11-29T07:00:00.000+09:00",
           "enabled":true,"created_at":"2026-11-28T12:41:40.000+09:00"},
          {"schedule_id":"s_7","title":"아침 뉴스 요약","repeat":"daily","next_at":"2026-11-29T09:00:00.000+09:00",
           "enabled":false,"created_at":"2026-11-27T22:10:00.000+09:00"}
        ]}
        """)
    }

    static var route: RouteSnapshot {
        decode(RouteSnapshot.self, """
        {"at":"2026-11-29T18:30:00.000+09:00",
         "origin":{"name":"현재 위치(GPS)","lat":37.4979,"lng":127.0276},
         "destination":{"name":"삼성역(수도권 2호선)","lat":37.5088,"lng":127.0631},
         "recommended":"o2","options":[
           {"id":"o1","label":"지하철","arrive_at":"2026-11-29T18:43:00.000+09:00",
            "minutes":13,"cost_won":1400,"excluded":[],
            "path":[[37.4979,127.0276],[37.5006,127.0364],[37.5088,127.0631]]},
           {"id":"o2","label":"택시","arrive_at":"2026-11-29T18:45:00.000+09:00",
            "minutes":15,"cost_won":7800,"excluded":[],
            "path":[[37.4979,127.0276],[37.4994,127.0321],[37.5006,127.0364],
                    [37.5015,127.0395],[37.5025,127.0436],[37.5035,127.0474],
                    [37.5046,127.0510],[37.5058,127.0549],[37.5072,127.0591],[37.5088,127.0631]]}
         ]}
        """)
    }

    static var vaultItems: VaultItemsResponse {
        decode(VaultItemsResponse.self, """
        {"items":[
          {"id":"v_8","site":"https://portal.example.ac.kr","kind":"login","label":"학교 포털",
           "fields":["username","password"],"hint":null,"updated_at":"2026-11-28T12:41:33.900+09:00"},
          {"id":"v_7","site":"https://shop.example.com","kind":"card","label":"쇼핑몰",
           "fields":["card_number","card_expiry","card_cvc"],"hint":"1234","updated_at":"2026-11-28T12:40:00.000+09:00"}
        ]}
        """)
    }

    static let liveBars = [1, 2, 4, 6, 3, 5, 8, 6, 4, 2, 3, 1]

    static var messages: [ChatMessage] {
        [
            ChatMessage(id: 1, role: "user", text: "내일 아침에 깨워 줘", at: "2026-11-28T12:40:00.000+09:00"),
            ChatMessage(id: 2, role: "agent", kind: "reply", replyTo: 1,
                        text: "내일 7시에 모닝콜을 걸어 둘게요.", at: "2026-11-28T12:40:05.000+09:00"),
            ChatMessage(id: 3, role: "agent", kind: "proactive", text: "다음 주 목요일은 휴강이래요. 일정에서 뺄까요?",
                        notify: "alert", at: "2026-11-28T12:45:00.000+09:00"),
        ]
    }

    static var question: ChatMessage {
        ChatMessage(id: 4, role: "agent", kind: "proactive", text: "작업을 계속할까요?",
                    buttons: ["네", "아니요"], notify: "alert", at: "2026-11-28T12:46:00.000+09:00")
    }

    static func terminalText(lines: Int) -> String {
        (1...lines).map { "mrskala ~ > echo \($0)\n\($0)" }.joined(separator: "\n")
    }

    static func vaultForm(_ shot: ShotState) -> VaultForm {
        var form = VaultForm()
        switch shot {
        case .vaultAddCard:
            form.kind = .card
            form.site = "https://shop.example.com"
            form.label = "쇼핑몰"
            form.cardNumber = "4111 1111 1111 1234"
            form.cardExpiry = "12/29"
        case .vaultAddLogin, .vaultAddSaving, .vaultAddFailed, .vaultAddReplace:
            form.site = "https://portal.example.ac.kr"
            form.label = "학교 포털"
            form.username = "minji"
        default:
            break
        }
        return form
    }
}
