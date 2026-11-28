import SwiftUI

struct TerminalTabView: View {
    let model: TerminalModel
    @FocusState private var inputFocused: Bool

    var body: some View {
        WorkspacePanel(display: model.display, tab: .terminal, retry: model.retryNow, canInput: model.canInput) {
            VStack(spacing: Space.s) {
                TerminalLog(text: model.text, startsAtTop: model.scrolledUpForRender)
                if model.canInput {
                    TerminalInputBar(focused: $inputFocused, send: model.sendInput)
                        .padding(.horizontal, Space.s)
                        .padding(.bottom, Space.s)
                }
            }
            .id(model.attempt)
        }
    }
}

private struct TerminalLog: View {
    let text: String
    let startsAtTop: Bool
    @State private var atBottom: Bool
    @State private var position: ScrollPosition

    init(text: String, startsAtTop: Bool) {
        self.text = text
        self.startsAtTop = startsAtTop
        _atBottom = State(initialValue: !startsAtTop)
        _position = State(initialValue: ScrollPosition(edge: startsAtTop ? .top : .bottom))
    }

    var body: some View {
        ScrollView {
            Text(text)
                .font(.footnote.monospaced())
                .foregroundStyle(.primary)
                .textSelection(.enabled)
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(Space.m)
        }
        .defaultScrollAnchor(startsAtTop ? .top : .bottom, for: .initialOffset)
        .defaultScrollAnchor(atBottom ? .bottom : nil, for: .sizeChanges)
        .scrollPosition($position)
        .onScrollGeometryChange(for: Bool.self) { geometry in
            geometry.contentSize.height - geometry.visibleRect.maxY <= 1
        } action: { _, followsEnd in
            atBottom = followsEnd
        }
        .overlay(alignment: .bottomTrailing) {
            if !atBottom {
                Button {
                    position.scrollTo(edge: .bottom)
                } label: {
                    Label("맨 아래로", systemImage: Symbols.terminalJump)
                }
                .buttonStyle(.bordered)
                .buttonBorderShape(.capsule)
                .controlSize(.small)
                .padding(Space.s)
                .accessibilityIdentifier("panel.terminal.jump")
            }
        }
        .accessibilityIdentifier("panel.terminal.log")
    }
}
