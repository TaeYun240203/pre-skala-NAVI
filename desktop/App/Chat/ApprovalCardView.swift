import DeskCore
import SwiftUI

struct ApprovalCardView: View {
    let card: ApprovalCard
    let executor: ExecutorController

    var body: some View {
        HStack(spacing: 0) {
            Group {
                if card.state == .pending { waiting } else { answered }
            }
            .frame(maxWidth: Size.macColumn, alignment: .leading)
            Spacer(minLength: Space.xxl)
        }
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("approval.card")
    }

    private var kind: String {
        switch card.kind {
        case "shell": "셸"
        case "computer": "화면 조작"
        default: "일반 요청"
        }
    }

    private var kindLabel: some View {
        Label(kind, systemImage: card.kind == "shell" ? Symbols.terminal : Symbols.unknownKind)
            .font(.caption)
            .fontWeight(.semibold)
            .padding(.horizontal, Space.s)
            .padding(.vertical, Space.xs)
            .background(.fill.tertiary, in: Capsule())
    }

    private var waiting: some View {
        VStack(alignment: .leading, spacing: Space.s) {
            HStack(spacing: Space.s) {
                kindLabel
                Text("이 명령을 실행할까요?").font(.headline)
            }
            Text(card.summary)
                .font(.body.monospaced())
                .textSelection(.enabled)
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(Space.s)
                .background(.background, in: RoundedRectangle(cornerRadius: Radius.s))
            Text("내 컴퓨터에서 실행돼요").font(.footnote).foregroundStyle(.secondary)
            HStack(spacing: Space.s) {
                Spacer(minLength: 0)
                Button("거절") { answer(false) }
                    .buttonStyle(.bordered)
                    .accessibilityIdentifier("approval.deny")
                Button("허용") { answer(true) }
                    .buttonStyle(.borderedProminent)
                    .accessibilityIdentifier("approval.allow")
            }
        }
        .padding(Space.m)
        .background(.fill.secondary, in: RoundedRectangle(cornerRadius: Radius.m))
    }

    private var answered: some View {
        let (title, symbol, color) = result
        return HStack(spacing: Space.s) {
            kindLabel
            Text(card.summary)
                .font(.body.monospaced())
                .lineLimit(1)
                .truncationMode(.tail)
            Spacer(minLength: Space.s)
            Label(title, systemImage: symbol)
                .font(.subheadline)
                .foregroundStyle(color)
        }
        .padding(.horizontal, Space.m)
        .padding(.vertical, Space.s)
        .background(.fill.secondary, in: RoundedRectangle(cornerRadius: Radius.m))
    }

    private var result: (String, String, Color) {
        switch card.state {
        case .allowed: ("허용됨", Symbols.allowed, .green)
        case .denied: ("거절됨", Symbols.denied, .secondary)
        case .pending, .expired: ("답하지 못함", Symbols.unanswered, .orange)
        }
    }

    private func answer(_ allowed: Bool) {
        guard card.run == executor.ledger.run else { return }
        executor.answer(card.id, allow: allowed)
    }
}
