import SwiftUI

@MainActor
struct TerminalLog: View {
    let text: String
    let startsScrolledUp: Bool
    @State private var atBottom: Bool
    @State private var position = ScrollPosition()

    init(text: String, startsScrolledUp: Bool) {
        self.text = text
        self.startsScrolledUp = startsScrolledUp
        _atBottom = State(initialValue: !startsScrolledUp)
    }

    var body: some View {
        ScrollView {
            Text(text)
                .font(.footnote.monospaced())
                .foregroundStyle(.primary)
                .textSelection(.enabled)
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(Space.m)
                .accessibilityIdentifier("panel.terminal.log")
        }
        .defaultScrollAnchor(startsScrolledUp ? .top : .bottom, for: .initialOffset)
        .defaultScrollAnchor(atBottom ? .bottom : .top, for: .sizeChanges)
        .scrollPosition($position)
        .onScrollGeometryChange(for: Bool.self) { geometry in
            geometry.contentSize.height - (geometry.contentOffset.y + geometry.containerSize.height) <= 1
        } action: { _, reachedBottom in
            atBottom = reachedBottom
        }
        .overlay(alignment: .bottomTrailing) {
            if !atBottom {
                Button {
                    position.scrollTo(edge: .bottom)
                    atBottom = true
                } label: {
                    Label("맨 아래로", systemImage: "arrow.down.to.line")
                }
                .buttonStyle(.bordered)
                .buttonBorderShape(.capsule)
                .controlSize(.small)
                .padding(Space.s)
                .accessibilityIdentifier("panel.terminal.jump")
            }
        }
    }
}
