import SkalaCore
import SwiftUI

struct ProfileView: View {
    let model: AppModel
    let preview: PageLoad<User>?
    @State private var page: PageLoad<User> = .loading
    @State private var error: String?
    @State private var reload = 0
    @State private var age = ""
    @State private var phone = ""
    @State private var occupation = ""
    @State private var saving = false

    private var canSave: Bool {
        if case .loaded = page { return !saving }
        return false
    }

    init(model: AppModel, preview: PageLoad<User>? = nil) {
        self.model = model
        self.preview = preview
        _page = State(initialValue: preview ?? .loading)
        if case .loaded(let user) = preview {
            _age = State(initialValue: user.profile?.age.map(String.init) ?? "")
            _phone = State(initialValue: user.profile?.phone ?? "")
            _occupation = State(initialValue: user.profile?.occupation ?? "")
        }
    }

    var body: some View {
        Form {
            if let error { Section { PageErrorRow(text: error) } }
            switch page {
            case .loading:
                Section { LoadingRow() }
            case .failed(let text):
                Section { LoadFailedRow(text: text) { reload += 1 } }
            case .loaded(let user):
                Section {
                    LabeledContent("이름", value: user.name)
                    input("나이", $age)
                    input("전화번호", $phone)
                    input("직업", $occupation)
                } header: {
                    Text("내 정보")
                } footer: {
                    Text("이름은 계정의 이름이라 여기서 바꿀 수 없어요.")
                }
            }
            Section {
                Button("저장") { Task { await save() } }
                    .disabled(!canSave)
                    .accessibilityIdentifier("profile.save")
                    .frame(maxWidth: .infinity)
            }
            Section("볼트") {
                Button {
                    model.profilePage = .vault
                } label: {
                    LabeledContent {
                        Image(systemName: Symbols.vaultChevron).foregroundStyle(.tertiary)
                    } label: {
                        Label("아이디 · 비밀번호 · 카드", systemImage: Symbols.vault)
                    }
                    .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .accessibilityIdentifier("profile.vault")
            }
        }
        .formStyle(.grouped)
        .task(id: reload) { await load() }
    }

    private func input(_ title: String, _ value: Binding<String>) -> some View {
        LabeledContent(title) {
            TextField(title, text: value, prompt: Text("입력"))
                .labelsHidden()
                .multilineTextAlignment(.trailing)
        }
    }

    private func load() async {
        guard preview == nil else { return }
        page = .loading
        error = nil
        do {
            let user = try await model.backend.me()
            apply(user)
        } catch is CancellationError {
            return
        } catch {
            page = .failed("불러오지 못했어요")
        }
    }

    private func apply(_ user: User) {
        page = .loaded(user)
        age = user.profile?.age.map(String.init) ?? ""
        phone = user.profile?.phone ?? ""
        occupation = user.profile?.occupation ?? ""
    }

    private func save() async {
        guard preview == nil else { return }
        guard canSave else { return }
        let trimmed = age.trimmingCharacters(in: .whitespacesAndNewlines)
        let years = Int(trimmed)
        guard trimmed.isEmpty || years != nil else {
            error = "나이를 정수로 입력해 주세요."
            return
        }
        saving = true
        defer { saving = false }
        let patch = ProfilePatch(age: years, phone: phone.isEmpty ? nil : phone,
                                 occupation: occupation.isEmpty ? nil : occupation)
        do {
            apply(try await model.backend.updateProfile(patch))
            error = nil
        } catch {
            self.error = "저장하지 못했어요. 다시 저장을 눌러 주세요"
        }
    }
}
