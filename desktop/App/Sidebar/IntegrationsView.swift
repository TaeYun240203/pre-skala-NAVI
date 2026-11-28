import AuthenticationServices
import SkalaCore
import SwiftUI

struct IntegrationsView: View {
    let model: AppModel
    let preview: PageLoad<IntegrationsResponse>?
    @State private var page: PageLoad<IntegrationsResponse> = .loading
    @State private var reload = 0
    @State private var confirmDisconnect = false
    @State private var changing = false
    @State private var error: String?
    @State private var confirmSlackDisconnect = false
    @State private var google = GoogleAuth()
    @State private var computers: ComputerStatus?
    @Environment(\.webAuthenticationSession) private var webAuthenticationSession

    init(model: AppModel, preview: PageLoad<IntegrationsResponse>? = nil) {
        self.model = model
        self.preview = preview
        _page = State(initialValue: preview ?? .loading)
    }

    var body: some View {
        Form {
            if let error { Section { PageErrorRow(text: error) } }
            switch page {
            case .loading:
                Section { LoadingRow() }
            case .failed(let text):
                Section { LoadFailedRow(text: text) { reload += 1 } }
            case .loaded(let response):
                Section {
                    googleToggle("구글 캘린더", service: "calendar", google: response.google)
                    googleToggle("지메일", service: "gmail", google: response.google)
                    slackRow(response.slack)
                } header: {
                    Text("서비스")
                } footer: {
                    Text(Self.canConnectGoogle
                         ? "슬랙은 공개 채널만 읽어요. 구글은 구글로 로그인한 계정에서 켤 수 있어요."
                         : "슬랙은 공개 채널만 읽어요. 구글 연결은 iPhone 앱에서 해요.")
                }
                Section {
                    ComputerRow(name: "내 컴퓨터", link: model.executor.isConnected ? .connected : .disconnected,
                                enabled: model.executor.isConnected || model.executor.canLaunch) {
                        if model.executor.isConnected { model.executor.hold() } else { model.executor.resume() }
                    }
                    // 자리를 내려놓는 API가 없어 연결됨일 때 "끊기"는 막는다. 끊겼을 때만 "잇기"로 다시 요청한다
                    ComputerRow(name: "클라우드 컴퓨터", link: cloudLink, enabled: cloudLink == .disconnected) {
                        Task {
                            model.requestSeat()
                            // shortcut: 자리 요청은 결과를 기다리지 않는다. 3초 뒤 상태를 다시 읽는다
                            try? await Task.sleep(for: .seconds(3))
                            computers = await model.workspace.status()
                        }
                    }
                } header: {
                    Text("컴퓨터")
                } footer: {
                    Text("끊으면 mr.skala가 이 Mac에서 명령을 실행하지 않아요. 클라우드 컴퓨터는 mr.skala가 브라우저와 명령을 쓰는 자리이고, 화면·터미널 패널에서 볼 수 있어요.")
                }
            }
        }
        .formStyle(.grouped)
        .task(id: reload) { await load() }
        .alert("구글 연결을 끊을까요?", isPresented: $confirmDisconnect) {
            Button("끊기", role: .destructive) { Task { await disconnect() } }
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
            .disabled(changing || preview != nil)
            .accessibilityIdentifier(identifier)
    }

    private func connectSlack() async {
        guard preview == nil, !changing else { return }
        changing = true
        defer { changing = false }
        do {
            let authorization = try await model.backend.authorizeSlack()
            guard let url = URL(string: authorization.authorizationUrl) else {
                error = "슬랙에 연결하지 못했어요. 다시 해 주세요"
                return
            }
            let callback = try await webAuthenticationSession.authenticate(
                using: url, callbackURLScheme: SlackCallback.scheme)
            switch SlackCallback.parse(callback) {
            case .consent(let consent):
                page = .loaded(try await model.backend.connectSlack(consent))
                error = nil
            case .denied, .invalid:
                error = "슬랙에 연결하지 못했어요"
            }
        } catch ASWebAuthenticationSessionError.canceledLogin {
            return
        } catch is CancellationError {
            return
        } catch {
            self.error = (error as? HTTPError)?.errorDescription ?? "슬랙에 연결하지 못했어요. 다시 해 주세요"
        }
    }

    private func disconnectSlack() async {
        guard preview == nil, !changing else { return }
        changing = true
        defer { changing = false }
        do {
            page = .loaded(try await model.backend.disconnectSlack())
            error = nil
        } catch {
            self.error = "슬랙 연결을 끊지 못했어요. 다시 해 주세요"
            if let response = try? await model.backend.integrations() { page = .loaded(response) }
        }
    }

    private func googleToggle(_ title: String, service: String, google: GoogleIntegration) -> some View {
        let active = google.connected && google.services.contains(service)
        return Toggle(title, isOn: Binding(get: { active }, set: { wanted in
            if wanted { Task { await connectGoogle(service) } } else { confirmDisconnect = true }
        }))
            .toggleStyle(.switch)
            .tint(Palette.accent)
            .disabled(changing || (!active && !Self.canConnectGoogle))
    }

    private static let canConnectGoogle = !GoogleAuth.clientID.isEmpty && !GoogleAuth.serverClientID.isEmpty

    /// 구글 창에서 그 서비스의 읽기·쓰기 권한을 받고, 서버용 일회용 코드를 백엔드에 넘긴다.
    private func connectGoogle(_ service: String) async {
        guard preview == nil, !changing else { return }
        changing = true
        defer { changing = false }
        do {
            let code = try await google.serverCode(for: service)
            page = .loaded(try await model.backend.connectGoogle(code: code, service: service))
            error = nil
        } catch ASWebAuthenticationSessionError.canceledLogin {
            return
        } catch is CancellationError {
            return
        } catch {
            self.error = (error as? HTTPError)?.errorDescription ?? "바꾸지 못했어요. 다시 해 주세요"
        }
    }

    private var cloudLink: ComputerRow.Link {
        guard let computers else { return .unavailable }
        return computers.workspace.connected ? .connected : .disconnected
    }

    private func load() async {
        guard preview == nil else { return }
        page = .loading
        error = nil
        do {
            page = .loaded(try await model.backend.integrations())
            computers = await model.workspace.status()
        } catch is CancellationError {
            return
        } catch {
            page = .failed("불러오지 못했어요")
        }
    }

    private func disconnect() async {
        guard preview == nil else { return }
        guard !changing else { return }
        changing = true
        defer { changing = false }
        do {
            page = .loaded(try await model.backend.disconnectGoogle())
            error = nil
        } catch {
            self.error = "바꾸지 못했어요. 다시 해 주세요"
        }
    }
}

private struct ComputerRow: View {
    enum Link {
        case connected, disconnected, unavailable

        var status: String {
            switch self {
            case .connected: "연결됨"
            case .disconnected: "끊김"
            case .unavailable: "연결 안 됨"
            }
        }
    }

    let name: String
    let link: Link
    let enabled: Bool
    let action: () -> Void

    var body: some View {
        HStack(spacing: Space.s) {
            Text(name)
            Spacer(minLength: Space.s)
            HStack(spacing: Space.xs) {
                ConnectionDot(state: link == .connected ? .connected : .inactive)
                Text(link.status).font(.subheadline).foregroundStyle(.secondary)
            }
            .accessibilityElement(children: .combine)
            Button(link == .disconnected ? "잇기" : "끊기", action: action)
                .buttonStyle(.bordered)
                .controlSize(.small)
                .disabled(!enabled)
                .accessibilityIdentifier(link == .disconnected ? "integrations.connect" : "integrations.disconnect")
        }
    }
}
