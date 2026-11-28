import SkalaCore
import SwiftUI

@MainActor
struct NationalityPrompt: View {
    let store: ChatStore
    let onComplete: () -> Void
    @State private var answer = ""
    @State private var sending = false
    @State private var failed = false

    var body: some View {
        NavigationStack {
            Form {
                Section {
                    TextField("국적 (예: 대한민국)", text: $answer)
                        .submitLabel(.send)
                        .onSubmit(submit)
                        .disabled(sending)
                        .accessibilityIdentifier("onboarding.nationality")
                } footer: {
                    Text("답변은 채팅에 표시되고 나비에게 전달돼요.")
                }
                if failed {
                    Text("답변을 보내지 못했어요. 연결을 확인하고 다시 시도해 주세요.")
                        .foregroundStyle(.red)
                }
            }
            .navigationTitle("국적을 알려주세요")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("건너뛰기", action: onComplete)
                        .disabled(sending)
                }
                ToolbarItem(placement: .confirmationAction) {
                    if sending {
                        ProgressView().accessibilityLabel("보내는 중")
                    } else {
                        Button("보내기", action: submit)
                            .disabled(SendMessageBody.nationalityAnswer(answer) == nil)
                            .accessibilityIdentifier("onboarding.nationality.send")
                    }
                }
            }
        }
        .presentationDetents([.medium, .large])
        .interactiveDismissDisabled()
    }

    private func submit() {
        guard !sending, let body = SendMessageBody.nationalityAnswer(answer) else { return }
        sending = true
        failed = false
        Task {
            defer { sending = false }
            do {
                try await store.sendNationality(body)
                onComplete()
            } catch {
                failed = true
            }
        }
    }
}
