import AuthenticationServices
import GoogleSignIn
import SkalaCore
import SwiftUI

@MainActor
struct IntegrationsView: View {
    let model: AppModel
    @State private var state: PageLoad<IntegrationsResponse> = .loading
    @State private var changing = false
    @State private var failure: String?
    @State private var confirmGoogleDisconnect = false
    @State private var confirmSlackDisconnect = false
    @State private var computers: ComputerStatus?
    @Environment(\.webAuthenticationSession) private var webAuthenticationSession

    var body: some View {
        Form {
            if let failure { Section { ErrorLine(text: failure) } }
            switch state {
            case .loading:
                Section { LoadingRow() }
            case .failed:
                Section { LoadFailedRow { Task { await load() } } }
            case let .loaded(response):
                Section {
                    googleToggle("구글 캘린더", service: "calendar", google: response.google)
                    googleToggle("지메일", service: "gmail", google: response.google)
                    slackRow(response.slack)
                } header: {
                    Text("서비스")
                } footer: {
                    Text(model.login.googleEnabled
                         ? "슬랙은 공개 채널만 읽어요. 구글은 구글로 로그인한 계정에서 켤 수 있어요."
                         : "슬랙은 공개 채널만 읽어요. 구글 연결은 아직 앱에서 켤 수 없어요.")
                }

                let connected = ShotState.current == .integrationsConnected
                Section {
                    ComputerRow(name: "내 컴퓨터", link: connected ? .connected : Self.link(computers?.local))
                    ComputerRow(name: "클라우드 컴퓨터", link: connected ? .connected : Self.link(computers?.workspace),
                                reconnect: reconnectCloud)
                } header: {
                    Text("컴퓨터")
                } footer: {
                    Text(connected ? "끊으면 mr.skala가 그 컴퓨터를 쓰지 않아요."
                         : "내 컴퓨터는 Mac 앱이 켜져 있으면 연결돼요. 클라우드 컴퓨터는 mr.skala가 브라우저와 명령을 쓰는 자리이고, 채팅의 화면·터미널 패널에서 볼 수 있어요.")
                }
            }
        }
        .navigationTitle("연동")
        .navigationBarTitleDisplayMode(.inline)
        .task { await load() }
        .alert("구글 연결을 끊을까요?", isPresented: $confirmGoogleDisconnect) {
            Button("끊기", role: .destructive) { Task { await disconnectGoogle() } }
            Button("취소", role: .cancel) {}
        } message: {
            Text("구글 캘린더와 지메일 연결이 함께 끊겨요.")
        }
        .alert("슬랙 연결을 끊을까요?", isPresented: $confirmSlackDisconnect) {
            Button("끊기", role: .destructive) { Task { await disconnectSlack() } }
            Button("취소", role: .cancel) {}
        } message: {
            Text("mr.skala가 슬랙 공개 채널을 더 읽지 않아요.")
        }
    }

    private func googleToggle(_ name: String, service: String, google: GoogleIntegration) -> some View {
        let on = google.connected && google.services.contains(service)
        return Toggle(name, isOn: Binding(get: { on }, set: { wanted in
            if wanted { Task { await connectGoogle(service) } } else { confirmGoogleDisconnect = true }
        }))
            .toggleStyle(.switch)
            .tint(Color("AccentColor"))
            .disabled(ShotState.current == nil && (changing || (!on && !model.login.googleEnabled)))
    }

    /// 그 서비스의 읽기·쓰기 권한을 더해 구글 창을 띄우고, 받은 serverAuthCode를 백엔드에 넘긴다.
    private func connectGoogle(_ service: String) async {
        guard ShotState.current == nil, !changing,
              let root = UIApplication.shared.connectedScenes
                .compactMap({ ($0 as? UIWindowScene)?.keyWindow?.rootViewController }).first else { return }
        changing = true
        defer { changing = false }
        do {
            let result = try await GIDSignIn.sharedInstance.signIn(
                withPresenting: root, hint: nil,
                additionalScopes: Self.googleScopes(for: service))
            guard let code = result.serverAuthCode else {
                failure = "바꾸지 못했어요. 다시 해 주세요"
                return
            }
            state = .loaded(try await model.backendAPI.connectGoogle(code: code, service: service))
            failure = nil
        } catch let error as GIDSignInError where error.code == .canceled {
            return
        } catch {
            failure = (error as? HTTPError)?.text(or: "바꾸지 못했어요. 다시 해 주세요") ?? "바꾸지 못했어요. 다시 해 주세요"
        }
    }

    private static func googleScopes(for service: String) -> [String] {
        switch service {
        case "calendar": ["https://www.googleapis.com/auth/calendar.events"]
        case "gmail": ["https://www.googleapis.com/auth/gmail.readonly", "https://www.googleapis.com/auth/gmail.compose"]
        default: []
        }
    }

    @ViewBuilder
    private func slackRow(_ slack: SlackIntegration?) -> some View {
        HStack(spacing: Space.s) {
            Text("슬랙")
            Spacer(minLength: Space.s)
            switch slack?.status {
            case nil:
                Text("연결할 수 없어요").font(.subheadline).foregroundStyle(.secondary)
            case "connected":
                Text(slack?.teamName ?? "연결됨").font(.subheadline).foregroundStyle(.secondary)
                slackButton("끊기", identifier: "integrations.slack.disconnect") { confirmSlackDisconnect = true }
            case "reconnect_required":
                Text("다시 연결해야 해요").font(.subheadline).foregroundStyle(.secondary)
                slackButton("다시 연결", identifier: "integrations.slack.connect") { Task { await connectSlack() } }
                slackButton("끊기", identifier: "integrations.slack.disconnect") { confirmSlackDisconnect = true }
            case "disconnect_pending":
                Text("끊는 중").font(.subheadline).foregroundStyle(.secondary)
                slackButton("다시 끊기", identifier: "integrations.slack.disconnect") { Task { await disconnectSlack() } }
            default:
                slackButton("연결", identifier: "integrations.slack.connect") { Task { await connectSlack() } }
            }
        }
    }

    private func slackButton(_ title: String, identifier: String, action: @escaping () -> Void) -> some View {
        Button(title, action: action)
            .buttonStyle(.bordered)
            .controlSize(.small)
            .disabled(changing || ShotState.current != nil)
            .accessibilityIdentifier(identifier)
    }

    private static func link(_ target: ComputerStatus.Target?) -> ComputerLink {
        guard let target else { return .unavailable }
        return target.connected ? .connected : .disconnected
    }

    private func reconnectCloud() {
        Task {
            model.requestSeat()
            // shortcut: 자리 요청은 결과를 기다리지 않는다. 3초 뒤 상태를 다시 읽는다
            try? await Task.sleep(for: .seconds(3))
            computers = await model.workspaceAPI?.status()
        }
    }

    private func load() async {
        if ShotState.current != nil {
            state = .loaded(ShotFixture.integrations)
            return
        }
        state = .loading
        do {
            let result = try await model.backendAPI.integrations()
            if !Task.isCancelled { state = .loaded(result) }
            computers = await model.workspaceAPI?.status()
        } catch {
            if !Task.isCancelled { state = .failed }
        }
    }

    private func disconnectGoogle() async {
        guard ShotState.current == nil, !changing else { return }
        changing = true
        defer { changing = false }
        do {
            state = .loaded(try await model.backendAPI.disconnectGoogle())
            failure = nil
        } catch {
            failure = "바꾸지 못했어요. 다시 해 주세요"
        }
    }

    private func connectSlack() async {
        guard ShotState.current == nil, !changing else { return }
        changing = true
        defer { changing = false }
        do {
            let authorization = try await model.backendAPI.authorizeSlack()
            guard let url = URL(string: authorization.authorizationUrl) else {
                failure = "슬랙에 연결하지 못했어요. 다시 해 주세요"
                return
            }
            let callback = try await webAuthenticationSession.authenticate(
                using: url, callbackURLScheme: SlackCallback.scheme)
            switch SlackCallback.parse(callback) {
            case let .consent(consent):
                state = .loaded(try await model.backendAPI.connectSlack(consent))
                failure = nil
            case .denied, .invalid:
                failure = "슬랙에 연결하지 못했어요"
            }
        } catch ASWebAuthenticationSessionError.canceledLogin {
            return
        } catch is CancellationError {
            return
        } catch {
            failure = (error as? HTTPError)?.text(or: "슬랙에 연결하지 못했어요. 다시 해 주세요")
                ?? "슬랙에 연결하지 못했어요. 다시 해 주세요"
        }
    }

    private func disconnectSlack() async {
        guard ShotState.current == nil, !changing else { return }
        changing = true
        defer { changing = false }
        do {
            state = .loaded(try await model.backendAPI.disconnectSlack())
            failure = nil
        } catch {
            failure = "슬랙 연결을 끊지 못했어요. 다시 해 주세요"
            if let response = try? await model.backendAPI.integrations() { state = .loaded(response) }
        }
    }
}

@MainActor
enum ComputerLink {
    case connected, disconnected, unavailable

    var text: String {
        switch self {
        case .connected: return "연결됨"
        case .disconnected: return "끊김"
        case .unavailable: return "연결 안 됨"
        }
    }
}

@MainActor
struct ComputerRow: View {
    let name: String
    let link: ComputerLink
    var reconnect: (() -> Void)?

    var body: some View {
        HStack(spacing: Space.s) {
            Text(name)
            Spacer(minLength: Space.s)
            HStack(spacing: Space.xs) {
                ConnectionDot(state: link == .connected ? .connected : .notConnected)
                Text(link.text).font(.subheadline).foregroundStyle(.secondary)
            }
            .accessibilityElement(children: .combine)
            // 자리를 내려놓는 API가 없어 "끊기"는 막는다. 끊겼을 때만 "잇기"로 다시 요청한다(내 컴퓨터는 Mac에서 잇는다)
            Button(link == .disconnected ? "잇기" : "끊기") { reconnect?() }
                .buttonStyle(.bordered)
                .controlSize(.small)
                .disabled(link != .disconnected || reconnect == nil || ShotState.current != nil)
                .accessibilityIdentifier(link == .disconnected ? "integrations.connect" : "integrations.disconnect")
        }
    }
}
