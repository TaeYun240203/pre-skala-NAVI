import SwiftUI

@MainActor
struct ComposerBar: View {
    let store: ChatStore
    let focused: FocusState<Bool>.Binding
    @State private var draft = ""

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            errorLine
            HStack(alignment: .bottom, spacing: Space.s) {
                MessageField(text: $draft, focused: focused)
                SendButton(disabled: draft.isEmpty, sending: store.isSending) {
                    if store.send(draft) { draft = "" }
                }
            }
        }
        .padding(.leading, Space.l)
        .padding(.trailing, Space.xs)
        .glassEffect(.regular, in: RoundedRectangle(cornerRadius: Radius.l))
        .padding(.horizontal, Space.l)
        .padding(.bottom, Space.s)
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("chat.composer")
    }

    @ViewBuilder private var errorLine: some View {
        if store.errorText != nil || store.pendingSend != nil {
            let text = store.errorText ?? "보내지 못했어요. 연결을 확인해 주세요."
            Group {
                if store.pendingSend == nil {
                    ErrorLine(text: text)
                } else {
                    ErrorLine(text: text, retry: { store.retrySend() }, discard: { store.discardPending() },
                              retryDisabled: store.isSending)
                }
            }
            .padding(.top, Space.s)
        }
    }
}

@MainActor
struct MessageField: View {
    @Binding var text: String
    let focused: FocusState<Bool>.Binding

    var body: some View {
        TextField("메시지", text: $text, axis: .vertical)
            .focused(focused)
            .lineLimit(1...5)
            .textFieldStyle(.plain)
            .font(.body)
            .frame(minHeight: Size.hit)
            .accessibilityIdentifier("chat.field")
    }
}

@MainActor
struct SendButton: View {
    let disabled: Bool
    let sending: Bool
    let action: () -> Void

    var body: some View {
        Group {
            if sending {
                ProgressView().accessibilityLabel("보내는 중")
            } else {
                Button(action: action) {
                    Label("보내기", systemImage: "arrow.up.circle.fill")
                        .labelStyle(.iconOnly)
                        .font(.title)
                }
                .buttonStyle(.borderless)
                .disabled(disabled)
            }
        }
        .frame(minWidth: Size.hit, minHeight: Size.hit)
        .accessibilityIdentifier("chat.send")
    }
}

@MainActor
struct ErrorLine: View {
    let text: String
    var retry: (() -> Void)?
    var discard: (() -> Void)?
    var retryDisabled = false

    var body: some View {
        Group {
            if retry != nil && discard != nil {
                ViewThatFits(in: .horizontal) {
                    HStack(spacing: Space.s) {
                        label
                        Spacer(minLength: Space.s)
                        buttons
                    }
                    VStack(alignment: .leading, spacing: Space.xs) {
                        label
                        HStack(spacing: Space.l) { buttons }
                    }
                }
            } else {
                label
            }
        }
        .font(.footnote)
        .frame(maxWidth: .infinity, alignment: .leading)
    }

    private var label: some View {
        Label {
            Text(text).foregroundStyle(.secondary)
        } icon: {
            Image(systemName: "exclamationmark.circle.fill").foregroundStyle(.red)
        }
    }

    @ViewBuilder private var buttons: some View {
        if let retry, let discard {
            Button("다시 보내기", action: retry)
                .fontWeight(.semibold)
                .buttonStyle(.borderless)
                .disabled(retryDisabled)
                .accessibilityIdentifier("chat.retry")
            Button("지우기", role: .destructive, action: discard)
                .buttonStyle(.borderless)
                .accessibilityIdentifier("chat.discard")
        }
    }
}
