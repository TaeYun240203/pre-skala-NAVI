import SkalaCore
import SwiftUI

@MainActor
struct ProfileView: View {
    let model: AppModel
    @State private var state: PageLoad<User> = .loading
    @State private var age = ""
    @State private var phone = ""
    @State private var occupation = ""
    @State private var saving = false
    @State private var failedChange = false

    var body: some View {
        Form {
            if failedChange {
                Section { ChangeFailedRow(text: "저장하지 못했어요. 다시 저장을 눌러 주세요") }
            }
            infoSection
            Section {
                Button("저장") { Task { await save() } }
                    .frame(maxWidth: .infinity)
                    .disabled(saving || state.value == nil)
                    .accessibilityIdentifier("profile.save")
            }
            Section("볼트") {
                NavigationLink(value: SidebarPage.vault) {
                    Label("아이디 · 비밀번호 · 카드", systemImage: "key")
                }
                .accessibilityIdentifier("profile.vault")
            }
        }
        .navigationTitle("개인정보")
        .navigationBarTitleDisplayMode(.inline)
        .task { await load() }
    }

    @ViewBuilder private var infoSection: some View {
        switch state {
        case .loading:
            Section { LoadingRow() }
        case .failed:
            Section { LoadFailedRow { Task { await load() } } }
        case let .loaded(user):
            Section {
                LabeledContent("이름", value: user.name)
                field("나이", text: $age, keyboard: .numberPad)
                field("전화번호", text: $phone, keyboard: .phonePad)
                field("직업", text: $occupation, keyboard: .default)
            } header: {
                Text("내 정보")
            } footer: {
                Text("이름은 계정의 이름이라 여기서 바꿀 수 없어요.")
            }
        }
    }

    private func field(_ title: String, text: Binding<String>, keyboard: UIKeyboardType) -> some View {
        LabeledContent(title) {
            TextField(title, text: text, prompt: Text("입력"))
                .labelsHidden()
                .multilineTextAlignment(.trailing)
                .keyboardType(keyboard)
        }
    }

    private func load() async {
        if let shot = ShotState.current {
            fill(ShotFixture.user)
            failedChange = shot == .profileFailed
            return
        }
        state = .loading
        do {
            let user = try await model.backendAPI.me()
            guard !Task.isCancelled else { return }
            fill(user)
            failedChange = false
        } catch {
            if !Task.isCancelled { state = .failed }
        }
    }

    private func save() async {
        guard ShotState.current == nil, !saving, state.value != nil else { return }
        saving = true
        defer { saving = false }
        do {
            let patch = ProfilePatch(age: Int(age), phone: phone.isEmpty ? nil : phone,
                                     occupation: occupation.isEmpty ? nil : occupation)
            fill(try await model.backendAPI.updateProfile(patch))
            failedChange = false
        } catch {
            failedChange = true
        }
    }

    private func fill(_ user: User) {
        age = user.profile?.age.map(String.init) ?? ""
        phone = user.profile?.phone ?? ""
        occupation = user.profile?.occupation ?? ""
        state = .loaded(user)
    }
}
