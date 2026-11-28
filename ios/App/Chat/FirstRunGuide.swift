import SwiftUI

@MainActor
struct FirstRunGuide: View {
    let onDismiss: () -> Void
    private static let title = "홈 화면으로 돌아가도 계속 듣고 있어요"

    var body: some View {
        VStack(spacing: Space.xs) {
            Text(Self.title)
                .font(.subheadline)
                .foregroundStyle(.secondary)
                .multilineTextAlignment(.center)
            Image(systemName: "arrow.down")
                .font(.title3)
                .foregroundStyle(.secondary)
        }
        .frame(maxWidth: .infinity)
        .padding(.horizontal, Space.l)
        .padding(.bottom, Space.s)
        .transition(.opacity)
        .accessibilityElement(children: .combine)
        .accessibilityLabel(Self.title)
        .accessibilityAddTraits(.isButton)
        .accessibilityHint("두 번 탭하면 안내를 닫아요")
        .accessibilityAction(.default, onDismiss)
        .accessibilityIdentifier("chat.firstRunGuide")
        .onAppear { AccessibilityNotification.Announcement(Self.title).post() }
    }
}
