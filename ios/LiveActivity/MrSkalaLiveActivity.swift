import ActivityKit
import SwiftUI
import WidgetKit

@main
struct MrSkalaLiveActivity: Widget {
    var body: some WidgetConfiguration {
        ActivityConfiguration(for: MrSkalaActivityAttributes.self) { context in
            LiveCardView(state: context.state)
                .padding(Space.l)
        } dynamicIsland: { context in
            DynamicIsland {
                DynamicIslandExpandedRegion(.bottom) {
                    LiveCardView(state: context.state)
                }
            } compactLeading: {
                CharacterBadge(placement: .island)
            } compactTrailing: {
                CompactLiveBars(bars: context.state.bars)
            } minimal: {
                CharacterBadge(placement: .island)
            }
        }
    }
}

private struct CompactLiveBars: View {
    private static let barCount = 5
    let bars: [Int]

    var body: some View {
        let levels = Array(bars.suffix(Self.barCount))
        HStack(spacing: 2) {
            ForEach(0..<Self.barCount, id: \.self) { index in
                let value = levels.indices.contains(index) ? levels[index] : 0
                let level = min(max(value, 0), Size.barMaxLevel)
                Capsule()
                    .fill(Color("AccentColor"))
                    .frame(width: 3, height: 4 + CGFloat(level) * 1.5)
            }
        }
        .frame(width: 23, height: 16)
        .animation(.easeInOut(duration: 2), value: levels)
        .accessibilityHidden(true)
    }
}
