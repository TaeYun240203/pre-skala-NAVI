import SkalaCore
import SwiftUI

@MainActor
struct SignupProfilePrompt: View {
    let model: AppModel
    let userId: String
    let field: SignupProfileField
    @State private var answer = ""
    @State private var sending = false
    @State private var failed = false

    private var keyboard: UIKeyboardType {
        switch field {
        case .age: .numberPad
        case .phone: .phonePad
        default: .default
        }
    }

    private var contentType: UITextContentType? {
        switch field {
        case .name: .name
        case .phone: .telephoneNumber
        default: nil
        }
    }

    var body: some View {
        NavigationStack {
            Form {
                Section {
                    TextField(field.label, text: $answer)
                        .keyboardType(keyboard)
                        .textContentType(contentType)
                        .submitLabel(.send)
                        .onSubmit(submit)
                        .disabled(sending)
                        .accessibilityIdentifier("onboarding.\(field.rawValue)")
                } footer: {
                    Text("답변은 개인정보 볼트에 저장되고 채팅을 통해 나비에게 전달돼요.")
                }
                if failed {
                    Text("저장과 전달을 완료하지 못했어요. 연결을 확인하고 다시 시도해 주세요.")
                        .foregroundStyle(.red)
                }
            }
            .navigationTitle("\(field.label) 입력")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button {
                        model.login.advanceSignupProfile(field, for: userId)
                    } label: {
                        Image(systemName: "xmark")
                    }
                    .disabled(sending)
                    .accessibilityLabel("\(field.label) 건너뛰기")
                    .accessibilityIdentifier("onboarding.skip")
                }
                ToolbarItem(placement: .confirmationAction) {
                    if sending {
                        ProgressView().accessibilityLabel("보내는 중")
                    } else {
                        Button("보내기", action: submit)
                            .disabled(field.normalized(answer) == nil)
                            .accessibilityIdentifier("onboarding.send")
                    }
                }
            }
        }
        .presentationDetents([.medium, .large])
        .interactiveDismissDisabled()
    }

    private func submit() {
        guard !sending, let value = field.normalized(answer) else { return }
        guard let vault = model.vaultAPI else {
            failed = true
            return
        }
        let chatStore = model.chatStore
        sending = true
        failed = false
        Task {
            defer { sending = false }
            do {
                guard model.login.userId == userId else { return }
                try await vault.saveProfile(field, value: value)
                guard model.login.userId == userId else { return }
                try await chatStore.sendSignupAnswer(field.message(for: value))
                model.login.advanceSignupProfile(field, for: userId)
            } catch {
                failed = true
            }
        }
    }
}
