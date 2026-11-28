import SkalaCore
import SwiftUI

@MainActor
struct IntegrationsView: View {
    let model: AppModel
    @State private var state: PageLoad<GoogleIntegration> = .loading

    var body: some View {
        Form {
            switch state {
            case .loading:
                Section { LoadingRow() }
            case .failed:
                Section { LoadFailedRow { Task { await load() } } }
            case let .loaded(google):
                Section {
                    service("구글 캘린더", on: google.connected && google.services.contains("calendar"),
                            disabled: ShotState.current == nil)
                    service("지메일", on: google.connected && google.services.contains("gmail"),
                            disabled: ShotState.current == nil)
                    service("슬랙", on: false, disabled: true)
                } header: {
                    Text("서비스")
                } footer: {
                    Text("슬랙은 아직 연결할 수 없어요.")
                }

                let connected = ShotState.current == .integrationsConnected
                Section {
                    ComputerRow(name: "내 컴퓨터", link: connected ? .connected : .unavailable)
                    ComputerRow(name: "클라우드 컴퓨터", link: connected ? .connected : .unavailable)
                } header: {
                    Text("컴퓨터")
                } footer: {
                    Text(connected ? "끊으면 mr.skala가 그 컴퓨터를 쓰지 않아요." : "컴퓨터 연결은 아직 준비 중이에요.")
                }
            }
        }
        .navigationTitle("연동")
        .navigationBarTitleDisplayMode(.inline)
        .task { await load() }
    }

    private func service(_ name: String, on: Bool, disabled: Bool) -> some View {
        Toggle(name, isOn: .constant(on))
            .toggleStyle(.switch)
            .tint(Color("AccentColor"))
            .disabled(disabled)
    }

    private func load() async {
        if ShotState.current != nil {
            state = .loaded(ShotFixture.integrations.google)
            return
        }
        state = .loading
        do {
            let result = try await model.backendAPI.integrations()
            if !Task.isCancelled { state = .loaded(result.google) }
        } catch {
            if !Task.isCancelled { state = .failed }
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

    var body: some View {
        HStack(spacing: Space.s) {
            Text(name)
            Spacer(minLength: Space.s)
            HStack(spacing: Space.xs) {
                ConnectionDot(state: link == .connected ? .connected : .notConnected)
                Text(link.text).font(.subheadline).foregroundStyle(.secondary)
            }
            .accessibilityElement(children: .combine)
            Button(link == .disconnected ? "잇기" : "끊기") {}
                .buttonStyle(.bordered)
                .controlSize(.small)
                .disabled(link == .unavailable)
                .accessibilityIdentifier(link == .disconnected ? "integrations.connect" : "integrations.disconnect")
        }
    }
}
