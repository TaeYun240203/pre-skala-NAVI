import SwiftUI

struct LoginView: View {
    let login: LoginStore
    @State private var name = ""

    var body: some View {
        VStack(spacing: Space.xl) {
            VStack(spacing: Space.m) {
                CharacterBadge(placement: .hero)
                Text("mr.skala").font(.largeTitle.bold())
                Text("iPhone과 같은 대화를 Mac에서 이어 가요")
                    .font(.subheadline)
                    .foregroundStyle(.secondary)
                    .multilineTextAlignment(.center)
            }
            VStack(spacing: Space.m) {
                if !GoogleAuth.clientID.isEmpty {
                    Button {
                        Task { await login.signInGoogle() }
                    } label: {
                        Text("Google로 계속하기").frame(maxWidth: .infinity)
                    }
                    .buttonStyle(.bordered)
                    .controlSize(.large)
                    .disabled(login.isSigningIn)
                    .accessibilityIdentifier("login.google")
                    Text("또는").font(.footnote).foregroundStyle(.secondary)
                }
                TextField("이름", text: $name)
                    .textFieldStyle(.roundedBorder)
                    .accessibilityIdentifier("login.name")
                Button {
                    Task { await login.signInDev(name) }
                } label: {
                    Text("이름으로 들어가기").frame(maxWidth: .infinity)
                }
                .buttonStyle(.borderedProminent)
                .controlSize(.large)
                .disabled(name.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty || login.isSigningIn)
                .accessibilityIdentifier("login.enter")
                if let error = login.errorText {
                    ErrorLine(text: error).accessibilityIdentifier("login.error")
                }
            }
        }
        .frame(width: Size.macColumn)
        .frame(maxWidth: .infinity, maxHeight: .infinity)
    }
}
