import SkalaCore
import SwiftUI

@MainActor
struct AccountView: View {
    let model: AppModel
    @State private var state: PageLoad<User> = .loading

    var body: some View {
        Form {
            Section {
                switch state {
                case .loading:
                    LoadingRow()
                case .failed:
                    LoadFailedRow { Task { await load() } }
                case let .loaded(user):
                    HStack(spacing: Space.m) {
                        Image(systemName: "person.crop.circle.fill")
                            .font(.largeTitle)
                            .imageScale(.large)
                            .foregroundStyle(.secondary)
                            .accessibilityHidden(true)
                        VStack(alignment: .leading, spacing: Space.xs) {
                            Text(user.name).font(.headline)
                            Text(user.email ?? "").font(.subheadline).foregroundStyle(.secondary)
                        }
                    }
                    .padding(.vertical, Space.xs)
                }
            }
            Section {
                let plan = state.value?.plan
                LabeledContent("플랜", value: plan == "free" ? "무료" : plan ?? "—")
            }
            Section {
                Button("로그아웃") {
                    guard ShotState.current == nil else { return }
                    Task { await model.signOut() }
                }
                .accessibilityIdentifier("account.logout")
            }
            Section {
                Button("내 데이터 전부 지우기", role: .destructive) {}
                    .disabled(true)
                    .accessibilityIdentifier("account.deleteAll")
            } footer: {
                Text("아직 지울 수 없어요.")
            }
        }
        .navigationTitle("계정")
        .navigationBarTitleDisplayMode(.inline)
        .task { await load() }
    }

    private func load() async {
        if ShotState.current != nil {
            state = .loaded(ShotFixture.user)
            return
        }
        state = .loading
        do {
            let user = try await model.backendAPI.me()
            if !Task.isCancelled { state = .loaded(user) }
        } catch {
            if !Task.isCancelled { state = .failed }
        }
    }
}
