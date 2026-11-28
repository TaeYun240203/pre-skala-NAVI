import SwiftUI

@MainActor
struct FirstRunGuide: View {
    let onDismiss: () -> Void
    private static let title = "당신에 대해서 알려주세요"

    var body: some View {
        HStack(alignment: .center, spacing: Space.s) {
            VStack(alignment: .leading, spacing: Space.xs) {
                Text(Self.title).font(.subheadline.weight(.semibold))
                Text("하는 일이나 관심사를 채팅으로 알려주세요.")
                    .font(.footnote)
                    .foregroundStyle(.secondary)
            }
            Spacer(minLength: 0)
            Button("건너뛰기", action: onDismiss)
                .font(.footnote)
                .frame(minHeight: Size.hit)
        }
        .padding(.horizontal, Space.l)
        .padding(.vertical, Space.xs)
        .transition(.opacity)
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("chat.firstRunGuide")
        .onAppear { AccessibilityNotification.Announcement(Self.title).post() }
    }
}
