import SwiftUI
import SkalaCore

@MainActor
struct MessageRow: View {
    let message: ChatMessage
    let showsTime: Bool
    let showsReplies: Bool
    let isSending: Bool
    let onReply: (String) -> Void
    let onIgnore: () -> Void

    private var fromUser: Bool { message.role == "user" }

    static func showsTime(in messages: [ChatMessage], at index: Int) -> Bool {
        guard messages.indices.contains(index + 1), messages[index + 1].role == messages[index].role,
              let sentAt = SkalaTime.parse(messages[index].at),
              let nextAt = SkalaTime.parse(messages[index + 1].at) else { return true }
        return !Calendar.current.isDate(sentAt, equalTo: nextAt, toGranularity: .minute)
    }

    var body: some View {
        VStack(alignment: fromUser ? .trailing : .leading, spacing: Space.s) {
            HStack(spacing: 0) {
                if fromUser { Spacer(minLength: Space.xxl) }
                VStack(alignment: fromUser ? .trailing : .leading, spacing: Space.xs) {
                    MessageBubble(text: message.text, fromUser: fromUser)
                    if showsTime, let sentAt = SkalaTime.parse(message.at) {
                        Text(sentAt, format: Self.timeFormat)
                            .font(.caption2)
                            .foregroundStyle(.secondary)
                            .padding(.horizontal, Space.xs)
                    }
                }
                if !fromUser { Spacer(minLength: Space.xxl) }
            }
            if showsReplies {
                ReplyButtonRow(buttons: message.buttons, isSending: isSending, onReply: onReply, onIgnore: onIgnore)
            }
        }
        .frame(maxWidth: .infinity, alignment: fromUser ? .trailing : .leading)
    }

    private static let timeFormat = Date.FormatStyle(date: .omitted, time: .shortened)
        .locale(Locale(identifier: "en_US"))
}

@MainActor
struct DayDivider: View {
    let date: Date

    static func startDay(of messages: [ChatMessage], at index: Int) -> Date? {
        guard let date = SkalaTime.parse(messages[index].at) else { return nil }
        guard index > 0, let previous = SkalaTime.parse(messages[index - 1].at) else { return date }
        return Calendar.current.isDate(previous, inSameDayAs: date) ? nil : date
    }

    var body: some View {
        HStack(spacing: Space.s) {
            line
            Text(date, format: .dateTime.month().day().weekday(.wide))
                .font(.caption2)
                .foregroundStyle(.secondary)
                .fixedSize()
            line
        }
        .padding(.vertical, Space.xs)
        .accessibilityElement(children: .combine)
        .accessibilityIdentifier("chat.dayDivider")
    }

    private var line: some View {
        Rectangle()
            .fill(Color.accentColor)
            .frame(height: 1)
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
    let onIgnore: () -> Void

    var body: some View {
        ScrollView(.horizontal, showsIndicators: false) {
            GlassEffectContainer(spacing: Space.s) {
                HStack(spacing: Space.s) {
                    ForEach(buttons.indices, id: \.self) { index in
                        Button(buttons[index]) { onReply(buttons[index]) }
                            .buttonStyle(.glass)
                            .foregroundStyle(.primary)
                            .disabled(isSending)
                            .accessibilityIdentifier("chat.reply")
                    }
                    if !buttons.contains("무시") {
                        Button("무시", action: onIgnore)
                            .buttonStyle(.glass)
                            .foregroundStyle(.secondary)
                            .accessibilityIdentifier("chat.reply.ignore")
                    }
                }
            }
        }
        .scrollClipDisabled()
    }
}
