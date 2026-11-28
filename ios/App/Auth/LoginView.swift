import SwiftUI

@MainActor
struct LoginView: View {
    let store: LoginStore
    @State private var name = ""
    @State private var submitting = false
    @State private var failure: String?

    private static let fallback = "들어가지 못했어요. 연결을 확인하고 다시 해 주세요"

    var body: some View {
        VStack(spacing: Space.xl) {
            Spacer()
            VStack(spacing: Space.m) {
                CharacterBadge(placement: .hero)
                Text("mr.skala").font(.largeTitle.bold())
                Text("곁에서 듣다가, 필요할 때 먼저 말을 걸어요")
                    .font(.subheadline)
                    .foregroundStyle(.secondary)
                    .multilineTextAlignment(.center)
            }
            Spacer()
            VStack(spacing: Space.m) {
                TextField("이름", text: $name)
                    .textFieldStyle(.plain)
                    .padding(.horizontal, Space.l)
                    .frame(minHeight: Size.hit)
                    .background(.fill.tertiary, in: RoundedRectangle(cornerRadius: Radius.m))
                    .textContentType(.name)
                    .submitLabel(.go)
                    .accessibilityIdentifier("login.name")
                    .onSubmit(enter)
                Button(action: enter) {
                    Text("이름으로 들어가기").frame(maxWidth: .infinity)
                }
                .buttonStyle(.glassProminent)
                .controlSize(.large)
                .disabled(name.isEmpty || submitting)
                .accessibilityIdentifier("login.enter")
                if let error = failure ?? (ShotState.current == .loginError ? Self.fallback : nil) {
                    ErrorLine(text: error)
                        .accessibilityIdentifier("login.error")
                }
            }
        }
        .padding(.horizontal, Space.xl)
        .padding(.bottom, Space.l)
    }

    private func enter() {
        let enteredName = name
        guard !enteredName.isEmpty, !submitting, ShotState.current == nil else { return }
        submitting = true
        Task {
            defer { submitting = false }
            do {
                try await store.signInDev(enteredName)
            } catch {
                failure = (error as? HTTPError)?.text(or: Self.fallback) ?? Self.fallback
            }
        }
    }
}
