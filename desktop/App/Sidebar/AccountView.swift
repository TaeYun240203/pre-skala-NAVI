import SkalaCore
import SwiftUI

struct AccountView: View {
    let model: AppModel
    let preview: PageLoad<User>?
    @State private var page: PageLoad<User> = .loading
    @State private var reload = 0

    init(model: AppModel, preview: PageLoad<User>? = nil) {
        self.model = model
        self.preview = preview
        _page = State(initialValue: preview ?? .loading)
    }

    var body: some View {
        Form {
            switch page {
            case .loading:
                Section { LoadingRow() }
            case .failed(let text):
                Section { LoadFailedRow(text: text) { reload += 1 } }
            case .loaded(let user):
                Section {
                    HStack(spacing: Space.m) {
                        Image(systemName: Symbols.accountFace)
                            .font(.largeTitle)
                            .imageScale(.large)
                            .foregroundStyle(.secondary)
                            .accessibilityHidden(true)
                        VStack(alignment: .leading, spacing: Space.xs) {
                            Text(user.name.isEmpty ? "—" : user.name).font(.headline)
                            Text(user.email ?? "—").font(.subheadline).foregroundStyle(.secondary)
                        }
                    }
                    .padding(.vertical, Space.xs)
                }
            }
            Section {
                LabeledContent("플랜", value: plan)
            }
            Section {
                Button("로그아웃") {
                    model.sheet = nil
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
        .formStyle(.grouped)
        .task(id: reload) { await load() }
    }

    private var plan: String {
        guard case .loaded(let user) = page, let plan = user.plan else { return "—" }
        return plan == "free" ? "무료" : plan
    }

    private func load() async {
        guard preview == nil else { return }
        page = .loading
        do {
            page = .loaded(try await model.backend.me())
        } catch is CancellationError {
            return
        } catch {
            page = .failed("불러오지 못했어요")
        }
    }
}
