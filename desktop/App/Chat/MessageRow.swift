import SkalaCore
import SwiftUI

struct MessageRow: View {
    let message: ChatMessage
    let showsButtons: Bool
    let isSending: Bool
    let press: (String) -> Void
    let ignore: () -> Void
    @Environment(\.renderMode) private var renderMode

    private var isUser: Bool { message.role == "user" }

    var body: some View {
        VStack(alignment: isUser ? .trailing : .leading, spacing: Space.s) {
            HStack(spacing: 0) {
                if isUser { Spacer(minLength: Space.xxl) }
                Text(message.text)
                    .font(.body)
                    .foregroundStyle(.primary)
                    .textSelection(.enabled)
                    .padding(.horizontal, Space.m)
                    .padding(.vertical, Space.s)
                    .background(
                        isUser ? AnyShapeStyle(Palette.accentSoft) : AnyShapeStyle(.fill.secondary),
                        in: RoundedRectangle(cornerRadius: Radius.m)
                    )
                if !isUser { Spacer(minLength: Space.xxl) }
            }
            if showsButtons {
                ScrollView(.horizontal, showsIndicators: false) {
                    if renderMode {
                        replies.buttonStyle(.bordered).buttonBorderShape(.capsule)
                    } else {
                        GlassEffectContainer(spacing: Space.s) { replies.buttonStyle(.glass) }
                    }
                }
                .scrollClipDisabled()
            }
        }
        .frame(maxWidth: .infinity, alignment: isUser ? .trailing : .leading)
    }

    private var replies: some View {
        HStack(spacing: Space.s) {
            ForEach(Array(message.buttons.enumerated()), id: \.offset) { _, button in
                Button(button) { press(button) }
                    .foregroundStyle(.primary)
                    .disabled(isSending)
                    .accessibilityIdentifier("chat.reply")
            }
            if !message.buttons.contains("무시") {
                Button("무시", action: ignore)
                    .foregroundStyle(.secondary)
                    .accessibilityIdentifier("chat.reply.ignore")
            }
        }
    }
}
