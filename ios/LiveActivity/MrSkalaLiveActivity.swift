import ActivityKit
import SwiftUI
import WidgetKit

@main
struct MrSkalaLiveActivity: Widget {
    var body: some WidgetConfiguration {
        ActivityConfiguration(for: MrSkalaActivityAttributes.self) { context in
            Group {
                if !context.isStale { LiveCardView(state: context.state).padding(Space.l) }
            }
            .activityBackgroundTint(context.isStale ? .clear : nil)
        } dynamicIsland: { context in
            DynamicIsland {
                DynamicIslandExpandedRegion(.bottom) {
                    if !context.isStale { LiveCardView(state: context.state) }
                }
            } compactLeading: {
                if !context.isStale { CharacterBadge(placement: .island) }
            } compactTrailing: {
                if !context.isStale && context.state.mode == .microphone {
                    CompactLiveBars(bars: context.state.bars)
                }
            } minimal: {
                if !context.isStale { CharacterBadge(placement: .island) }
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
