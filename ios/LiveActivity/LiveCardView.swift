import SwiftUI

struct LiveCardView: View {
    let state: MrSkalaActivityAttributes.ContentState

    var body: some View {
        VStack(alignment: .leading, spacing: Space.m) {
            HStack(spacing: Space.m) {
                CharacterBadge(placement: .card)
                VStack(alignment: .leading, spacing: Space.xs) {
                    Text((state.mode ?? .idle).headline).font(.headline)
                    if !state.situation.isEmpty {
                        Text(state.situation)
                            .font(.subheadline)
                            .foregroundStyle(.secondary)
                            .lineLimit(1)
                    }
                }
                Spacer(minLength: 0)
            }
            if state.mode == .microphone { LiveBars(bars: state.bars) }
        }
    }
}

struct LiveBars: View {
    let bars: [Int]

    var body: some View {
        HStack(spacing: 0) {
            ForEach(0..<Size.barCount, id: \.self) { index in
                let value = bars.indices.contains(index) ? bars[index] : 0
                let level = min(max(value, 0), Size.barMaxLevel)
                Capsule()
                    .fill(.secondary)
                    .frame(width: Space.xs, height: CGFloat(level + 1) * Size.barUnit)
                    .frame(maxWidth: .infinity)
            }
        }
        .frame(height: CGFloat(Size.barMaxLevel + 1) * Size.barUnit)
        .animation(.easeInOut(duration: 2), value: bars)
        .accessibilityHidden(true)
    }
}
