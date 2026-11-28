import SwiftUI
import SkalaCore

@MainActor
struct MessageRow: View {
    let message: ChatMessage
    let showsReplies: Bool
    let isSending: Bool
    let onReply: (String) -> Void

    private var fromUser: Bool { message.role == "user" }

    var body: some View {
        VStack(alignment: fromUser ? .trailing : .leading, spacing: Space.s) {
            HStack(alignment: .top, spacing: Space.xs) {
                if fromUser { Spacer(minLength: Space.xxl) }
                if !fromUser { CharacterBadge(placement: .island) }
                MessageBubble(text: message.text, fromUser: fromUser)
                if !fromUser { Spacer(minLength: Space.xxl) }
            }
            if showsReplies {
                ReplyButtonRow(buttons: message.buttons, isSending: isSending, onReply: onReply)
                    .padding(.leading, fromUser ? 0 : CharacterBadge.Placement.island.diameter + Space.xs)
            }
        }
        .frame(maxWidth: .infinity, alignment: fromUser ? .trailing : .leading)
    }
}

@MainActor
struct MessageBubble: View {
    let text: String
    let fromUser: Bool

    var body: some View {
        Text(text)
            .font(.body)
            .foregroundStyle(.primary)
            .textSelection(.enabled)
            .padding(.horizontal, Space.m)
            .padding(.vertical, Space.s)
            .background(
                fromUser ? AnyShapeStyle(Color("AccentSoft")) : AnyShapeStyle(.fill.secondary),
                in: RoundedRectangle(cornerRadius: Radius.m)
            )
    }
}

@MainActor
struct ReplyButtonRow: View {
    let buttons: [String]
    let isSending: Bool
    let onReply: (String) -> Void

    var body: some View {
        ScrollView(.horizontal, showsIndicators: false) {
            GlassEffectContainer(spacing: Space.s) {
                HStack(spacing: Space.s) {
                    ForEach(buttons.indices, id: \.self) { index in
                        Button(buttons[index]) { onReply(buttons[index]) }
                            .buttonStyle(.glass)
                            .foregroundStyle(.primary)
                            .accessibilityIdentifier("chat.reply")
                    }
                }
            }
        }
        .scrollClipDisabled()
        .disabled(isSending)
    }
}
