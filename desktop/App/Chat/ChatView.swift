import DeskCore
import SkalaCore
import SwiftUI

struct ChatView: View {
    let store: ChatStore
    let executor: ExecutorController
    @Environment(\.renderMode) private var renderMode

    var body: some View {
        Group {
            if store.timeline.messages.isEmpty && executor.ledger.cards.isEmpty {
                ContentUnavailableView {
                    Text("아직 나눈 대화가 없어요")
                } description: {
                    Text("궁금한 걸 물어보세요. 필요할 때는 NAVI가 먼저 말을 걸어요.")
                }
            } else {
                messages
            }
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .safeAreaInset(edge: .top, spacing: 0) {
            NaviAvatar(state: store.navi.state.rawValue)
                .frame(width: 100, height: 84)
                .frame(maxWidth: .infinity)
        }
        .safeAreaBar(edge: .bottom) { ComposerBar(store: store) }
    }

    @ViewBuilder
    private var messages: some View {
        let chat = store.timeline.messages
        let cards = executor.ledger.cards
        let byID = Dictionary(uniqueKeysWithValues: chat.map { ($0.id, $0) })
        let bySequence = Dictionary(uniqueKeysWithValues: cards.map { ($0.seq, $0) })
        let feed = ApprovalLedger.feed(chat.map(\.id), cards)
        if renderMode {
            VStack(spacing: Space.m) {
                Spacer(minLength: 0)
                messageRows(feed, messages: byID, cards: bySequence)
            }
            .padding(.horizontal, Space.l)
            .padding(.vertical, Space.m)
        } else {
            ScrollViewReader { proxy in
                ScrollView {
                    LazyVStack(spacing: Space.m) {
                        messageRows(feed, messages: byID, cards: bySequence)
                    }
                    .padding(.horizontal, Space.l)
                    .padding(.vertical, Space.m)
                }
                .defaultScrollAnchor(.bottom, for: .initialOffset)
                .defaultScrollAnchor(.bottom, for: .alignment)
                .scrollEdgeEffectStyle(.soft, for: .all)
                .frame(maxWidth: .infinity, maxHeight: .infinity)
                .onChange(of: feed.last) { _, item in
                    if let item { DispatchQueue.main.async { proxy.scrollTo(item, anchor: .bottom) } }
                }
            }
        }
    }

    @ViewBuilder
    private func messageRows(_ feed: [FeedItem], messages: [Int: ChatMessage], cards: [Int: ApprovalCard]) -> some View {
        if store.hasOlder {
            Button("이전 대화 더 보기") { Task { await store.loadOlder() } }
                .font(.footnote)
                .buttonStyle(.borderless)
                .accessibilityIdentifier("chat.older")
        }
        ForEach(feed, id: \.self) { item in
            switch item {
            case .message(let id):
                if let message = messages[id] {
                    MessageRow(message: message, showsButtons: store.timeline.openButtonsMessageIDs.contains(id),
                               isSending: store.isSending, press: { store.press($0, replyTo: id) })
                }
            case .card(let seq):
                if let card = cards[seq] {
                    ApprovalCardView(card: card, executor: executor)
                }
            }
        }
    }
}

private struct ComposerBar: View {
    let store: ChatStore
    @Environment(\.renderMode) private var renderMode
    @State private var draft = ""

    var body: some View {
        let shape = RoundedRectangle(cornerRadius: Radius.l)
        Group {
            if renderMode {
                fields.background(.fill.tertiary, in: shape)
            } else {
                fields.glassEffect(.regular, in: shape)
            }
        }
        .padding(.horizontal, Space.l)
        .padding(.bottom, Space.s)
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("chat.composer")
    }

    private var fields: some View {
        VStack(alignment: .leading, spacing: 0) {
            errorLine
            HStack(alignment: .bottom, spacing: Space.s) {
                TextField("메시지", text: $draft, axis: .vertical)
                    .lineLimit(1...5)
                    .textFieldStyle(.plain)
                    .font(.body)
                    .frame(minHeight: Size.hit)
                    .accessibilityIdentifier("chat.field")
                    .onSubmit(send)
                sendControl
                    .frame(minWidth: Size.hit, minHeight: Size.hit)
                    .accessibilityIdentifier("chat.send")
            }
        }
        .padding(.leading, Space.l)
        .padding(.trailing, Space.xs)
    }

    @ViewBuilder
    private var errorLine: some View {
        if store.pendingSend != nil {
            ErrorLine(text: store.errorText ?? "보내지 못했어요. 연결을 확인해 주세요.",
                      retry: { store.retrySend() }, discard: { store.discardPending() },
                      retryDisabled: store.isSending)
                .padding(.top, Space.s)
        } else if let error = store.errorText {
            ErrorLine(text: error).padding(.top, Space.s)
        }
    }

    @ViewBuilder
    private var sendControl: some View {
        if store.isSending {
            ProgressView().accessibilityLabel("보내는 중")
        } else {
            Button(action: send) { Label("보내기", systemImage: Symbols.send) }
                .labelStyle(.iconOnly)
                .font(.title)
                .buttonStyle(.borderless)
                .tint(Palette.accent)
                .disabled(draft.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
        }
    }

    private func send() {
        if store.send(draft) { draft = "" }
    }
}
