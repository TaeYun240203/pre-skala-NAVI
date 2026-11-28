import SwiftUI

@MainActor
struct ChatMenuMeter: View {
    let listening: ListeningController
    let capture: AudioCapture
    let openMenu: () -> Void

    var body: some View {
        Button(action: openMenu) {
            Image(systemName: "line.3.horizontal")
                .font(.system(size: 17, weight: .semibold))
                .frame(width: Size.hit, height: Size.hit)
        }
        .buttonStyle(.plain)
        .glassEffect(.regular.interactive(), in: Circle())
        .accessibilityLabel("메뉴")
        .accessibilityIdentifier("chat.menu")
        .overlay(alignment: .bottom) {
            if listening.isRecording {
                MicWaveform(capture: capture)
                    .offset(y: MicWaveform.height + 4)
                    .allowsHitTesting(false)
            }
        }
    }
}

@MainActor
private struct MicWaveform: View {
    static let height: CGFloat = 16
    let capture: AudioCapture

    var body: some View {
        TimelineView(.animation(minimumInterval: 0.15, paused: ShotState.current != nil)) { _ in
            let bars = ShotState.current == nil ? capture.meterBars() : ShotFixture.liveBars
            HStack(spacing: 2) {
                ForEach(bars.indices, id: \.self) { index in
                    Capsule()
                        .fill(Color.accentColor)
                        .frame(width: 2, height: max(2, CGFloat(bars[index]) * 2))
                }
            }
        }
        .fixedSize()
        .frame(height: Self.height)
        .accessibilityElement(children: .ignore)
        .accessibilityLabel("마이크 듣는 중")
        .accessibilityIdentifier("listen.waveform")
    }
}
